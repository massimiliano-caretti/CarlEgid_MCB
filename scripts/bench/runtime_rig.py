"""
RT-10's real rig (the Rig protocol of scripts/bench/runtime_campaign.py): the engines this computer has, driven
through a staging copy of CarlEgid (scripts/trials/trial_staging.py: ports 8783-8785, an EMPTY data folder) with the
engine selector on and engines.runtime_coordinator off or on, one copy per mode. Nothing here runs by itself:
runtime_campaign.py --run builds it (GPU, the owner's go).

The models (only what is on this computer; nothing is downloaded):
  ollama     qwen3.5:4b in Ollama
  llamacpp   ~/00_MODELLI_LLM/qwen3.5-4b/qwen3.5-4b.llamacpp.gguf as a local model (the same weights as Ollama's)
  strata     the run config of Inkling-2-Mini Q4_K_M on ~/00_MODELLI_LLM/Inkling-2-Mini/Inkling-2-Mini.gguf
  colibri    the colibrì import of Inkling-2-Mini UD-IQ2_XXS (~/colibri-models)
  vllm       a Hugging Face folder given with --vllm-model (none in ~/00_MODELLI_LLM fits vLLM on 8 GB: the trials'
             Qwen3-1.7B folder, --base-model, is outside it: the owner's choice)
Their own loopback ports: the first free ones from 8810 at the start of the run (engine_ports; never 8770-8799, where
CarlEgid, the trials, TabbyAPI and the OpenHands API live). Fixed ports 8800-8802 met another application's server on
2026-12-23 and vLLM / Strata could not start.

A switch is one short chat turn on the engine's model: its seconds to the first token, the engine that answered
checked in the copy's inference records (its canonical name: engine/llm/engines canonical, so CarlEgid's llama-server
recorded as "llama-server" is llamacpp). A turn that fails carries the copy's own status lines of the turn (the
selector says why an engine was not used: a start refused, another program's model on the GPU...). Before a mode's
pairs, ensure_ready starts each engine through CarlEgid's own lifecycle (POST /api/engines/<name>/start for colibrì,
vLLM and Strata: lifecycle.ensure, its readiness proof, engines.start_timeout_s) and proves it with one answer served
by it. The concurrent check streams a longer answer on A and asks B meanwhile.
VRAM per engine: nvidia-smi per process, the processes found by this run's marker in their environment
(owner_pause.RUN_ENV, inherited by the copy and every server it starts); Ollama's from its /api/ps. A hang is SIGSTOP
on the engine's processes (never on the shared Ollama: can_hang says so and the check is left out for it). The third
party is nomic-embed-text loaded straight into Ollama in RAM only (num_gpu 0; unloaded at the end when it was not
loaded before): CarlEgid by design never starts a server beside another program's model ON THE GPU (ollama_owners),
so a third party in VRAM refused every vLLM / Strata start of the 2026-12-23 run; in RAM it still tests that CarlEgid
never unloads it.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TRIALS = ROOT / "scripts" / "trials"
for folder in (str(HERE), str(TRIALS)):
    if folder not in sys.path:
        sys.path.insert(0, folder)
from runtime_campaign import Call  # noqa: E402

from engine.llm.engines import canonical  # noqa: E402  (a constants module: nothing heavy)

HOME = Path.home()
MODELS = HOME / "00_MODELLI_LLM"
OLLAMA = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen3.5:4b"
LLAMACPP_GGUF = MODELS / "qwen3.5-4b" / "qwen3.5-4b.llamacpp.gguf"
LLAMACPP_NAME = "rt10-qwen3.5-4b-gguf"
STRATA = HOME / "strata" / "bin" / "strata"
STRATA_CONFIG = (HOME / ".local" / "share" / "strata" / "install"
                 / "strata-inkling-2-mini-custom-inkling-2-mini-q4-k-m.json")
COLI = HOME / "colibri" / "c" / "coli"
COLIBRI_IMPORT = HOME / "colibri-models" / "Inkling-2-Mini-UD-IQ2_XXS.colibri"
COLIBRI_NAME = "rt10-inkling-iq2"
VLLM = HOME / "miniforge3" / "envs" / "carlegid_vllm" / "bin" / "vllm"
VLLM_ID = "rt10-vllm-model"
PORT_FROM = 8810                 # the engines' ports: the first free ones from here (engine_ports)
_PORTS: dict[str, int] = {}
THIRD_PARTY = "nomic-embed-text:latest"
ONE_LINE = "Rispondi solo con la parola: pronto."
LONG_ANSWER = "Scrivi i numeri da 1 a 40 in lettere, uno per riga, senza altro testo."
START_TIMEOUT_S = 600            # the copy's engines.start_timeout_s: a vLLM or Strata start may take minutes
READY_TIMEOUT_S = START_TIMEOUT_S + 60.0      # ... and one answer after it (the campaign's readiness check)
BASE_SETS = ("features.disabled=[channels, automations, desktop, cameras, home, browser]", "engines.selector=true",
             "engines.calibration=false", f"engines.start_timeout_s={START_TIMEOUT_S}",
             f"ollama.default_model={OLLAMA_MODEL}")
SERVERS = ("colibri", "vllm", "strata")          # the servers the selector starts and stops itself
# the engine's processes among this run's: (command name or command line holds one of these)
PATTERNS = {"llamacpp": ("llama-server",), "vllm": ("vllm",), "strata": ("strata",), "colibri": ("coli",)}


# --------------------------------------------------------------------------- #
# What this computer has
# --------------------------------------------------------------------------- #

def _ollama(path: str, body: dict | None = None, timeout: float = 60) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read() or b"{}")


def _ollama_tags() -> set[str] | None:
    try:
        return {str(m.get("name") or "") for m in _ollama("/api/tags", timeout=5).get("models") or []}
    except (OSError, ValueError):
        return None


def _llama_server() -> str:
    from speculation_kind_live import find_binary
    return find_binary()


def _colibri_gguf() -> str:
    try:
        return str(json.loads((COLIBRI_IMPORT / "gguf.json").read_text(encoding="utf-8")).get("gguf") or "")
    except (OSError, ValueError):
        return ""


def _strata_model() -> tuple[str, str]:
    """(model name, the GGUF it reads) of the Strata run config, ('', '') when it cannot be read."""
    try:
        found = json.loads(STRATA_CONFIG.read_text(encoding="utf-8"))
        return str(found.get("model_name") or ""), str(found.get("custom_source") or "")
    except (OSError, ValueError):
        return "", ""


def discover(vllm_model: str = "") -> dict[str, dict]:
    """{engine: {"model", "detail", "why_not"}} for the plan's engines: why_not '' = it can run here."""
    tags = _ollama_tags()
    strata_name, strata_gguf = _strata_model()
    vllm_dir = Path(vllm_model).expanduser() if vllm_model else None
    rows = {
        "ollama": (OLLAMA_MODEL, f"{OLLAMA_MODEL} in Ollama",
                   "" if tags and OLLAMA_MODEL in tags else
                   f"{OLLAMA_MODEL} is not in Ollama" if tags is not None else "Ollama does not answer"),
        "llamacpp": (LLAMACPP_NAME, f"{LLAMACPP_GGUF} with {_llama_server() or 'no llama-server'}",
                     "" if LLAMACPP_GGUF.is_file() and _llama_server() else "llama-server or the GGUF is missing"),
        "colibri": (COLIBRI_NAME, f"{COLIBRI_IMPORT} ({_colibri_gguf() or 'no gguf.json'})",
                    "" if COLI.is_file() and _colibri_gguf() and Path(_colibri_gguf()).is_file() else
                    f"colibrì ({COLI}) or its import is missing"),
        "vllm": (f"{VLLM_ID}@vllm", f"{vllm_dir or 'no folder'} with {VLLM}",
                 "" if VLLM.is_file() and vllm_dir and (vllm_dir / "config.json").is_file() else
                 "no vLLM model: none in ~/00_MODELLI_LLM fits vLLM on 8 GB; --vllm-model DIR (e.g. the trials' "
                 "--base-model Qwen3-1.7B folder) adds it"),
        "strata": (f"{strata_name}@strata" if strata_name else "", f"{STRATA_CONFIG.name} on {strata_gguf or '?'}",
                   "" if STRATA.is_file() and strata_name and Path(strata_gguf).is_file() else
                   f"Strata ({STRATA}) or its run config is missing"),
    }
    return {engine: {"model": model, "detail": detail, "why_not": why} for engine, (model, detail, why) in rows.items()}


def _free(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def engine_ports(free: Callable[[int], bool] = _free) -> dict[str, int]:
    """colibrì, vLLM and Strata's loopback ports: the first free ones from PORT_FROM, chosen once per run (both modes
    use the same)."""
    if not _PORTS:
        port = PORT_FROM
        for name in ("colibri", "vllm", "strata"):
            while not free(port):
                port += 1
            _PORTS[name] = port
            port += 1
    return dict(_PORTS)


def settings_for(engines: list[str], on: bool, vllm_model: str = "") -> list[str]:
    """The staging copy's --set lines: the selector, the coordinator off or on, every engine of the campaign."""
    sets = [*BASE_SETS, f"engines.runtime_coordinator={'true' if on else 'false'}"]
    ports = engine_ports()
    local = {}
    if "llamacpp" in engines:
        local[LLAMACPP_NAME] = str(LLAMACPP_GGUF)
    if "colibri" in engines:
        local[COLIBRI_NAME] = _colibri_gguf()
        sets += ["remote_models.colibri.enabled=true",
                 f"remote_models.colibri.url=http://127.0.0.1:{ports['colibri']}/v1",
                 f"remote_models.colibri.model_path={COLIBRI_IMPORT}"]
    if local:
        sets.append("llamacpp.local_models={" + ", ".join(f"{name}: {{gguf: '{gguf}'}}" for name, gguf in
                                                          local.items()) + "}")
    if "vllm" in engines:
        sets += ["remote_models.vllm.enabled=true", f"remote_models.vllm.url=http://127.0.0.1:{ports['vllm']}/v1",
                 f"remote_models.vllm.model_path={Path(vllm_model).expanduser()}",
                 f"remote_models.vllm.model_id={VLLM_ID}"]
    if "strata" in engines:
        sets += ["remote_models.strata.enabled=true", f"remote_models.strata.url=http://127.0.0.1:{ports['strata']}/v1",
                 f"remote_models.strata.model_path={STRATA_CONFIG}"]
    return sets


# --------------------------------------------------------------------------- #
# Processes and VRAM
# --------------------------------------------------------------------------- #

def run_processes(out: Path) -> list[int]:
    """The processes that carry this run's marker (the staging copy and every server it started)."""
    import owner_pause as op
    return op.trial_processes(out, os.environ.get(op.LANE_ENV, "gpu"))


def _cmdline(pid: int) -> str:
    try:
        return (Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace") + " "
                + Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip())
    except OSError:
        return ""


def engine_pids(out: Path, engine: str) -> list[int]:
    patterns = PATTERNS.get(engine, ())
    return [pid for pid in run_processes(out) if any(p in _cmdline(pid).lower() for p in patterns)
            and "/ollama/" not in _cmdline(pid)]


def gpu_memory_by_pid() -> dict[int, float]:
    try:
        out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in out.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 2 and parts[0].isdigit():
            try:
                found[int(parts[0])] = float(parts[1])
            except ValueError:
                pass
    return found


def gpu_used_mb() -> float:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return float(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0.0


# --------------------------------------------------------------------------- #
# The rig
# --------------------------------------------------------------------------- #

class StagingRig:
    """The Rig protocol on one staging copy per mode (runtime_campaign.Rig)."""

    ready_timeout_s = READY_TIMEOUT_S

    def __init__(self, out: Path, engines: list[str], models: dict[str, str], vllm_model: str = "",
                 date: str = "", log=print):
        self.out, self.engines, self.models, self.vllm_model, self.log = Path(out), engines, models, vllm_model, log
        self.date = date or time.strftime("%Y-%m-%d")
        self.copy = None
        self.client = None
        self.stopped: dict[str, list[int]] = {}
        self.third_loaded_before: bool | None = None

    # ---- the copy
    def set_coordinator(self, on: bool) -> None:
        from trial_staging import StagingCopy

        import trial_common as common

        self.stop_all()
        mode = "on" if on else "off"
        self.copy = StagingCopy(f"rt10-{self.date}-{mode}", settings_for(self.engines, on, self.vllm_model),
                                self.out / "staging.log")
        problem = self.copy.start()
        if problem:
            raise RuntimeError(f"the {mode} staging copy did not start: {problem}")
        self.client = common.client(self.copy.url)
        for engine in self.engines:
            try:
                self.client.request("PUT", f"/api/models/{self.models[engine]}/engine", {"engine": engine})
            except Exception as exc:                            # noqa: BLE001 - the switch then shows it
                self.log(f"[{mode}] {engine}: the choice for {self.models[engine]} was refused: {str(exc)[:200]}")

    def model_of(self, engine: str) -> str:
        return self.models[engine]

    def ensure_ready(self, engine: str) -> Call:
        """`engine` started (or found running) by CarlEgid's own lifecycle and one answer served by it, within
        ready_timeout_s; not ok with why (the lifecycle's reason, or the answer's)."""
        started = time.monotonic()
        if engine in SERVERS:
            try:
                outcome = self.client.request("POST", f"/api/engines/{engine}/start",
                                              timeout=self.ready_timeout_s) or {}
            except Exception as exc:                            # noqa: BLE001 - refused, or no answer in time
                return Call(False, time.monotonic() - started, f"start refused: {str(exc)[:240]}")
            if not outcome.get("ok"):
                return Call(False, time.monotonic() - started,
                            f"not started by CarlEgid: {str(outcome.get('reason') or outcome)[:240]}")
        left = max(30.0, self.ready_timeout_s - (time.monotonic() - started))
        answered = self.switch(engine, self.models[engine], left)
        return Call(answered.ok, time.monotonic() - started, answered.error, answered.complete)

    # ---- turns
    def _turn(self, model: str, message: str, timeout: float, first: threading.Event | None = None) -> Call:
        conversation = str((self.client.create_conversation(model) or {}).get("id") or "")
        started = time.monotonic()
        first_s, error, done, said = None, "", False, []
        for event in self.client.stream_chat({"conversation_id": conversation, "message": message, "model": model,
                                              "effort": "fast", "freeze_memory": True}):
            kind = str(event.get("type") or "")
            if kind == "status" and event.get("text"):
                said.append(str(event["text"])[:200])        # the selector's own words: why an engine was not used
            if kind == "token" and first_s is None:
                first_s = time.monotonic() - started
                if first is not None:
                    first.set()
            elif kind == "error":
                error = str(event.get("text") or event.get("message") or event)[:300]
            elif kind == "done":
                done = True
                break
            if time.monotonic() - started > timeout:
                self.client.stop(conversation)
                error = error or f"no answer within {timeout:.0f} s"
                break
        if first is not None:
            first.set()
        if error and said:
            error = f"{error} (the copy said: {' / '.join(said[-2:])})"[:600]
        return Call(first_s is not None and not error, first_s if first_s is not None else time.monotonic() - started,
                    error, complete=done and not error)

    def _served_by(self, model: str) -> str:
        """The engine of the newest inference record of `model` ('' when none is recorded)."""
        try:
            records = ((self.client.get("/api/system/metrics-live?requests=20") or {}).get("inference") or {}) \
                .get("records") or []
        except Exception:                                       # noqa: BLE001 - not known then
            return ""
        mine = [row for row in records if model in (str(row.get("model") or ""), str(row.get("requested_model") or ""))]
        return canonical(mine[-1].get("engine")) if mine else ""

    def switch(self, engine: str, model: str, timeout: float) -> Call:
        found = self._turn(model, ONE_LINE, timeout)
        if found.ok and model == self.models.get(engine):
            served = self._served_by(model)
            if served and served != canonical(engine):
                return Call(False, found.seconds, f"served by {served}, not {engine}")
        return found

    def answer_during_switch(self, a: str, b: str, timeout: float) -> tuple[Call, Call]:
        first, result = threading.Event(), {}
        thread = threading.Thread(target=lambda: result.update(answer=self._turn(self.models[a], LONG_ANSWER, timeout,
                                                                                 first)), daemon=True)
        thread.start()
        first.wait(timeout)
        switched = self.switch(b, self.models[b], timeout)
        thread.join(timeout + 5)
        return result.get("answer") or Call(False, timeout, "the answer on A never ended"), switched

    # ---- memory
    def engine_vram_mb(self, engine: str) -> float:
        if engine == "ollama":
            try:
                rows = _ollama("/api/ps", timeout=10).get("models") or []
            except (OSError, ValueError):
                return 0.0
            return sum(float(row.get("size_vram") or 0) for row in rows
                       if str(row.get("name") or "") == OLLAMA_MODEL) / 2**20
        used = gpu_memory_by_pid()
        return sum(used.get(pid, 0.0) for pid in engine_pids(self.out, engine))

    def total_vram_mb(self) -> float:
        return gpu_used_mb()

    def unload_all(self) -> None:
        for engine in self.engines:
            if engine in SERVERS and self.client is not None:
                try:
                    self.client.post(f"/api/engines/{engine}/stop")
                except Exception:                               # noqa: BLE001 - not running
                    pass
            elif engine == "llamacpp":
                for pid in engine_pids(self.out, engine):        # the copy starts it again at the next request
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            elif engine == "ollama":
                try:
                    _ollama("/api/generate", {"model": OLLAMA_MODEL, "keep_alive": 0})
                except (OSError, ValueError):
                    pass
        time.sleep(3)

    # ---- faults
    def can_hang(self, engine: str) -> bool:
        return engine != "ollama"                               # the shared Ollama is never stopped

    def inject_hang(self, engine: str) -> None:
        self.stopped[engine] = engine_pids(self.out, engine)
        for pid in self.stopped[engine]:
            try:
                os.kill(pid, signal.SIGSTOP)
            except ProcessLookupError:
                pass

    def resume(self, engine: str) -> None:
        for pid in self.stopped.pop(engine, []):
            try:
                os.kill(pid, signal.SIGCONT)
            except ProcessLookupError:
                pass

    # ---- the campaign's own checks
    def third_party_load(self) -> str:
        try:
            loaded = {str(m.get("name") or "") for m in _ollama("/api/ps", timeout=10).get("models") or []}
            if self.third_loaded_before is None:
                self.third_loaded_before = THIRD_PARTY in loaded
            _ollama("/api/embed", {"model": THIRD_PARTY, "input": "rt10", "keep_alive": "3h",
                                   "options": {"num_gpu": 0}}, timeout=120)       # in RAM: never blocks a start
            held = sum(int(m.get("size_vram") or 0) for m in _ollama("/api/ps", timeout=10).get("models") or []
                       if str(m.get("name") or "") == THIRD_PARTY)
            if held:
                self.log(f"the third party's model holds {held / 2**20:.0f} MB of VRAM (loaded before this run?): "
                         "CarlEgid will rightly refuse to start vLLM / Strata beside it")
        except (OSError, ValueError) as exc:
            self.log(f"the third party's model could not be loaded: {exc}")
        return THIRD_PARTY

    def free_foreign_vram(self) -> list[str]:
        """The models another program left in Ollama's VRAM, unloaded (keep_alive 0; its next request loads them
        again), as the run's start does (supervise.free_ollama_gpu): never the campaign's own (its Ollama engine's
        model, the third party kept in RAM). Live 2026-12-23 13:09: another app's qwen3.5:9b stayed in the card after
        it stopped asking, and Strata could not start. The names unloaded."""
        own = {THIRD_PARTY, *([OLLAMA_MODEL] if "ollama" in self.engines else [])}
        try:
            held = [str(m.get("name") or "") for m in _ollama("/api/ps", timeout=10).get("models") or []
                    if int(m.get("size_vram") or 0) > 0]
        except (OSError, ValueError):
            return []
        done = []
        for name in [n for n in held if n and n not in own]:
            try:
                _ollama("/api/generate", {"model": name, "keep_alive": 0}, timeout=60)
                done.append(name)
            except (OSError, ValueError):
                pass
        if done:
            self.log(f"another program's model unloaded from the card: {', '.join(done)}")
        return done

    def third_party_loaded(self, model: str) -> bool:
        try:
            return model in {str(m.get("name") or "") for m in _ollama("/api/ps", timeout=10).get("models") or []}
        except (OSError, ValueError):
            return False

    def stop_all(self) -> None:
        for engine in list(self.stopped):
            self.resume(engine)
        if self.copy is not None:
            self.copy.stop()
            self.copy, self.client = None, None

    def orphans(self) -> list[str]:
        time.sleep(5)
        return [f"{pid} {_cmdline(pid)[:80]}" for pid in run_processes(self.out)]

    def close(self) -> None:
        """At the end and on any stop: the copy stopped, the third party's model unloaded if it was not loaded."""
        self.stop_all()
        if self.third_loaded_before is False:
            try:
                _ollama("/api/embed", {"model": THIRD_PARTY, "input": "", "keep_alive": 0})
            except (OSError, ValueError):
                pass


def pause_while_busy(rig: Any, log: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep,
                     busy: Callable[[], str] | None = None) -> Callable[[], bool]:
    """Before a repetition (and an engine's start): while the owner pauses the trials or chats on CarlEgid, or another
    program asks Ollama, the engines are unloaded and the campaign waits (no time limit); then the models another
    program left in the card are unloaded (rig.free_foreign_vram, when the rig has it). True when it waited."""
    if busy is None:
        from supervise import gpu_busy_reason as busy

    def check() -> bool:
        reason, waited = busy(), False
        while reason:
            if not waited:
                log(f"paused: {reason} (the campaign's engines unloaded meanwhile)")
                rig.unload_all()
                waited = True
            sleep(15)
            reason = busy()
        if waited:
            log("going on")
        free = getattr(rig, "free_foreign_vram", None)
        if free is not None:
            free()
        return waited
    return check
