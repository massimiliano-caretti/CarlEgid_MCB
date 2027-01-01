"""
The NLI stage of the per-claim check of document answers (TODO RAG-NLI, knowledge.claim_nli, OFF by default).

The lexical and number checks (grounding.py, claim_support.py) see a number out of place or a negation reversed, not
a name swapped for another one of the same documents ("approved by Nordic Paper" for "by Giulia Martini"). A
multilingual NLI cross-encoder (mDeBERTa-v3-base-xnli-multilingual, MIT; never downloaded by CarlEgid) reads each
claim against its excerpts (claim_support.closest_sentences) and says entailment, neutral or contradiction. Two
pairs per claim, three or four when sentences tie: its closest excerpt sentence alone (does it contradict it?), each
one alone when several are equally close (at most READ_ALONE), and its two closest sentences with their neighbouring
sentences joined (does the passage entail it? a claim that puts two sentences together, or a table row under its
heading, is entailed only by the passage). It only ADDS evidence: a claim the earlier checks flagged stays flagged and
is not read, a claim they passed may be flagged now:
  contradicted   a closest sentence's contradiction reaches CONTRADICTION_MIN and beats the passage's entailment
                 by CONTRADICTION_MARGIN (only the closest ones: a less close sentence is often a neighbouring fact,
                 e.g. a sentence about October read as contradicting a true launch date; but of sentences tied as
                 closest each one counts, since which one ranks first is only the excerpts' order: an old rent and
                 the new one, or a heading and the sentence that names the owner, share the claim's words alike);
  unsupported    the passage's entailment under ENTAILMENT_MIN with no contradiction (frozen at 0, i.e. never: on
                 the development split every positive value flagged true sentences and caught nothing more).
Premises and thresholds were frozen on the development split of scripts/eval/grounding_perturbations.py (the odd
questions; chosen by false flags, then swapped-name recall, then recall, ties to the fewest pairs and the middle of the
plateau) and are reported on its held-out split (the even questions), never tuned there.

The model runs in the "carlegid_media" environment (torch + transformers) through engine/sandbox/helpers/claim_nli.py,
on the CPU only (the GPUs hidden and the threads capped as for the reranker's server, reranker_server.py): one worker
started at the first checked answer, never with the engine, kept loaded while answers arrive and stopped after IDLE_S
without one; one batched request per answer (at most MAX_PAIRS pairs, claims and premises cut to CLAIM_CHARS /
PREMISE_CHARS), bounded by request_timeout(). Any missing piece (the environment, torch or transformers in it, the
model folder) or failure skips the stage with its reason, never an error.

  worker_for(settings)                  (the shared worker, "") or (None, why it cannot run here)
  judge(sentences, passage)             CONTRADICTED | UNSUPPORTED | None from one claim's scores
  await check_claims(claims, views, w)  ({claim index: verdict}, status): the stage on one answer
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from engine.core.platform.python_modules import missing_modules
from engine.knowledge import claim_support
from engine.knowledge.reranker_server import CPU_ENV, default_threads

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[1] / "sandbox" / "helpers" / "claim_nli.py"
DEFAULT_PYTHON = Path.home() / "miniforge3" / "envs" / "carlegid_media" / "bin" / "python"
MODEL_FOLDER = "mDeBERTa-v3-base-xnli-multilingual"
MODEL_FILES = ("config.json",)
WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin")
TOKENIZER_FILES = ("tokenizer.json", "spm.model")
RESULT_PREFIX = "@@RESULT "
CONTRADICTED, UNSUPPORTED = "contradicted", "unsupported"

# --------------------------------------------------------------------------- #
# Frozen on the development split (scripts/eval/grounding_perturbations.py --nli --split dev)
# --------------------------------------------------------------------------- #
READ_ALONE = 3                 # excerpt sentences per claim read alone (contradiction): the closest, or those tied
                               # with it (2026-12-22: dev +1 caught, 0 new false flags; 2 and 3 measure the same)
SENTENCES = 2                  # closest excerpt sentences per claim in the passage (entailment)...
CONTEXT = 1                    # ...with this many neighbouring sentences each, joined
CLAIM_CHARS = 400
PREMISE_CHARS = 900
MAX_PAIRS = 20                 # per answer (2 a claim, 3-4 with ties; 10 claims): the claims past it are not read
MAX_TOKENS = 400               # a pair's tokens (the premise is cut first)
CONTRADICTION_MIN = 0.6        # the plateau on the development split was 0.5-0.7
CONTRADICTION_MARGIN = 0.2
ENTAILMENT_MIN = 0.0           # 0 = no "unsupported" verdict (see above)

# --------------------------------------------------------------------------- #
# The worker's limits
# --------------------------------------------------------------------------- #
START_TIMEOUT_S = 120.0        # interpreter + torch import + model load (seconds on an idle CPU, more on a busy one)
START_RETRY_S = 600.0          # a worker that could not start is not started again for this long
IDLE_S = 300.0
REQUEST_BASE_S = 10.0          # a request's limit: this, plus REQUEST_PER_PAIR_S a pair, at most REQUEST_MAX_S
REQUEST_PER_PAIR_S = 1.0       # 5x the 0.2 s a pair measured 2026-12-19 (float32, 8 threads, a busy CPU)
REQUEST_MAX_S = 45.0


class NliUnavailable(RuntimeError):
    """The NLI stage cannot run now (environment or model missing, worker failure, timeout)."""


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def _knowledge(settings: Any) -> Any:
    return getattr(settings, "knowledge", settings)


def python_path(settings: Any) -> Path:
    """knowledge.claim_nli_python, else the carlegid_media environment (a bare name is looked up on the PATH)."""
    configured = str(getattr(_knowledge(settings), "claim_nli_python", "") or "").strip()
    if not configured:
        return DEFAULT_PYTHON
    from engine.core.settings import resolve_executable

    return resolve_executable(configured)


def model_path(settings: Any) -> Path:
    """knowledge.claim_nli_model, else <paths.models_dir>/mDeBERTa-v3-base-xnli-multilingual."""
    configured = str(getattr(_knowledge(settings), "claim_nli_model", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    models = getattr(getattr(settings, "paths", None), "models_dir", None) or Path.home() / "models"
    return Path(models).expanduser() / MODEL_FOLDER


def request_timeout(pairs: int) -> float:
    return min(REQUEST_MAX_S, REQUEST_BASE_S + REQUEST_PER_PAIR_S * pairs)


# --------------------------------------------------------------------------- #
# The verdict of one claim
# --------------------------------------------------------------------------- #

def judge(sentences: list[list[float]], passage: list[float]) -> str | None:
    """
    sentences: [entailment, neutral, contradiction] of the claim against its closest sentence alone, or each of the
    sentences tied as closest (the strongest contradiction decides); passage: against the closest sentences with
    their neighbours, joined. CONTRADICTED, UNSUPPORTED or None.
    """
    if not sentences or not passage:
        return None
    entailment = passage[0]
    contradiction = max(scores[2] for scores in sentences)
    if contradiction >= CONTRADICTION_MIN and contradiction - entailment >= CONTRADICTION_MARGIN:
        return CONTRADICTED
    if entailment < ENTAILMENT_MIN and contradiction < CONTRADICTION_MIN:
        return UNSUPPORTED
    return None


def pairs_of(claims: list[tuple[int, str]], views: list) -> tuple[list[tuple[str, str]], list[tuple[int, bool]]]:
    """
    (premise, claim) pairs of the claims (index, text), at most MAX_PAIRS, and for each pair (its claim's index, True
    for the passage, False for a sentence alone).
    """
    pairs: list[tuple[str, str]] = []
    owners: list[tuple[int, bool]] = []
    for index, claim in claims:
        sentences = claim_support.closest_sentences(claim, views, READ_ALONE, ties_only=True)
        if not sentences or len(pairs) + len(sentences) + 1 > MAX_PAIRS:
            continue
        windows = claim_support.closest_sentences(claim, views, SENTENCES, CONTEXT)
        passage = " ".join(dict.fromkeys(windows))
        hypothesis = claim[:CLAIM_CHARS]
        pairs += [(premise[:PREMISE_CHARS], hypothesis) for premise in (*sentences, passage)]
        owners += [(index, False)] * len(sentences) + [(index, True)]
    return pairs, owners


async def check_claims(claims: list[tuple[int, str]], views: list, worker: Any) -> tuple[dict[int, str], str]:
    """
    The stage on one answer: claims (index, text) not flagged yet, views the excerpts (claim_support.views_of).
    Returns ({index: CONTRADICTED | UNSUPPORTED}, status: "on: ..." or "skipped: why"). Never raises.
    """
    pairs, owners = pairs_of(claims, views)
    if not pairs:
        return {}, "on: no claim to read"
    started = time.monotonic()
    try:
        probs = await asyncio.to_thread(worker.score, pairs)
    except Exception as exc:                                 # NliUnavailable, or anything unexpected: no verdict
        log_once(str(exc))
        return {}, f"skipped: {exc}"
    sentences: dict[int, list[list[float]]] = {}
    passages: dict[int, list[float]] = {}
    for (index, whole), row in zip(owners, probs):
        if whole:
            passages[index] = row
        else:
            sentences.setdefault(index, []).append(row)
    found = {index: verdict for index in passages if (verdict := judge(sentences.get(index, []), passages[index]))}
    return found, f"on: {len(passages)} claims, {len(pairs)} pairs, {time.monotonic() - started:.2f} s"


_LOGGED: set[str] = set()


def log_once(reason: str) -> None:
    if reason not in _LOGGED:
        _LOGGED.add(reason)
        logger.warning("Claim NLI stage skipped (the other checks stay): %s", reason)


# --------------------------------------------------------------------------- #
# The worker (one process in the carlegid_media environment, CPU only)
# --------------------------------------------------------------------------- #

class NliWorker:
    def __init__(self, python: Path, model: Path, helper: Path = HELPER, idle_s: float = IDLE_S,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen):
        self._python, self._model, self._helper = Path(python), Path(model), Path(helper)
        self._idle_s = idle_s
        self._popen = popen
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._state = threading.Lock()                       # _process swaps (release takes no _lock)
        self._timer: threading.Timer | None = None
        self._missing: str | None = None
        self._start_failed: tuple[float, str] | None = None
        self._in_use = False
        self.started_s = 0.0                                 # seconds the last start took

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def missing(self) -> str:
        """"" when the worker can start here, else why not (looked up once, nothing imported)."""
        if self._missing is None:
            model = self._model
            if not self._python.exists():
                self._missing = f"the carlegid_media environment is missing ({self._python})"
            elif not self._helper.is_file():
                self._missing = f"the helper is missing ({self._helper})"
            elif not (all((model / name).is_file() for name in MODEL_FILES)
                      and any((model / name).is_file() for name in WEIGHT_FILES)
                      and any((model / name).is_file() for name in TOKENIZER_FILES)):
                self._missing = f"the NLI model is not on this computer ({model})"
            else:
                try:
                    absent = missing_modules(self._python, "torch", "transformers")
                    self._missing = f"torch or transformers is not installed in {self._python}" if absent else ""
                except subprocess.TimeoutExpired as exc:
                    return f"the NLI environment does not answer now ({exc})"         # asked again next time
                except OSError as exc:
                    self._missing = f"the NLI environment does not run ({exc})"
        return self._missing

    def score(self, pairs: list[tuple[str, str]]) -> list[list[float]]:
        """[entailment, neutral, contradiction] of each (premise, hypothesis) pair (blocking; raises NliUnavailable)."""
        reason = self.missing()
        if reason:
            raise NliUnavailable(reason)
        with self._lock:
            self._cancel_timer()
            with self._state:
                self._in_use = True
            try:
                self._ensure_started()
                self._process.stdin.write(json.dumps({"pairs": [list(pair) for pair in pairs],
                                                      "max_tokens": MAX_TOKENS}) + "\n")
                self._process.stdin.flush()
                result = self._read_result(request_timeout(len(pairs)))
            except (OSError, ValueError) as exc:
                self._stop()
                raise NliUnavailable(f"the NLI worker is not responding: {exc!r}") from exc
            finally:
                with self._state:
                    self._in_use = False
                self._schedule_stop()
        probs = result.get("probs") if result.get("ok") else None
        if not isinstance(probs, list) or len(probs) != len(pairs):
            raise NliUnavailable(str(result.get("error") or "the NLI worker gave no scores"))
        return probs

    def _ensure_started(self) -> None:
        if self.running:
            return
        if self._start_failed and time.monotonic() - self._start_failed[0] < START_RETRY_S:
            raise NliUnavailable(self._start_failed[1])          # it could not start a moment ago
        logger.info("Starting the claim NLI worker (CPU, %d threads)", default_threads())
        started = time.monotonic()
        from engine.core.temporary_scope import outside
        with outside():                                      # it serves every chat: never a temporary chat's folders
            self._process = self._popen(
                [str(self._python), str(self._helper), "--serve", str(self._model), str(default_threads())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", bufsize=1, env={**os.environ, **CPU_ENV})
        try:
            ready = self._read_result(START_TIMEOUT_S)
            if not ready.get("ready"):
                self._stop()
                raise NliUnavailable(str(ready.get("error") or "the NLI worker did not start"))
        except NliUnavailable as exc:
            self._start_failed = (time.monotonic(), str(exc))
            raise
        self._start_failed = None
        self.started_s = time.monotonic() - started

    def _read_result(self, timeout: float) -> dict:
        found: dict = {}
        process = self._process

        def read() -> None:
            for line in process.stdout:
                if line.startswith(RESULT_PREFIX):
                    found.update(json.loads(line[len(RESULT_PREFIX):]))
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(timeout)
        late = reader.is_alive()
        if late or not found:
            self._stop(now=late)                             # a late answer would desynchronise the next request
            raise NliUnavailable(f"the NLI worker did not answer within {timeout:.0f} s" if late
                                 else "the NLI worker has exited")
        return found

    def _schedule_stop(self) -> None:
        if self._idle_s > 0 and self._process is not None:
            self._timer = threading.Timer(self._idle_s, self.release)
            self._timer.daemon = True
            self._timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def release(self) -> int:
        """Stops the worker unless an answer is being read (idle timer, Settings > release). 1 when it stopped."""
        with self._state:
            if self._in_use or not self.running:
                return 0
            process, self._process = self._process, None
        _end(process)
        return 1

    def kill(self) -> int:
        """Ends the worker now, a request in progress included (the engine is stopping). 1 when it was running."""
        process = self._process
        if process is None or process.poll() is not None:
            return 0
        process.kill()
        return 1

    def _stop(self, now: bool = False) -> None:
        with self._state:
            process, self._process = self._process, None
        _end(process, now)


def _end(process: subprocess.Popen | None, now: bool = False) -> None:
    """Closes the worker's input (it exits after its request); now: killed (busy with a request nobody waits for)."""
    if process and process.poll() is None and now:
        process.kill()
        process.wait(timeout=5)
    elif process and process.poll() is None:
        try:
            process.stdin.close()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()


_WORKERS: dict[tuple[str, str], NliWorker] = {}
_WORKERS_LOCK = threading.Lock()


def worker_for(settings: Any) -> tuple[NliWorker | None, str]:
    """The shared worker of these settings (one per interpreter and model), or (None, why it cannot run here)."""
    key = (str(python_path(settings)), str(model_path(settings)))
    with _WORKERS_LOCK:
        worker = _WORKERS.get(key)
        if worker is None:
            worker = _WORKERS[key] = NliWorker(Path(key[0]), Path(key[1]))
    reason = worker.missing()
    if reason:
        log_once(reason)
        return None, reason
    return worker, ""


def workers() -> list[NliWorker]:
    with _WORKERS_LOCK:
        return list(_WORKERS.values())


def stop_workers() -> int:
    """Ends every worker with the engine (engine/app/main.py); how many were running."""
    return sum(worker.kill() for worker in workers())


__all__ = ["CONTRADICTED", "NliUnavailable", "NliWorker", "UNSUPPORTED", "check_claims", "judge",
           "model_path", "pairs_of", "python_path", "stop_workers", "worker_for", "workers"]
