"""
PC-5.3, one evaluation-gate run: the base and the tuned model answer the same held-out prompts (and the cases of the
benchmark chosen), a judge model compares each pair in both orders, and the verdict of gate_rule.py is written to
<run>/eval_gate.json. Started by the owner from the Training page (or by the page when mlresearch.training_gate_auto is
on); never by itself otherwise.

Sharing the GPU like the Model Arena (engine/llm/model_arena), whose parts it reuses:
  - every answer takes a ticket of the engine's model queue (duel.ticket, the gate's own party) and streams through
    turns.answer, so a chat turn that starts stops the answer at once; the answer is asked again after the chat ends
    (the gate waits while any chat turn runs: it never fights a chat for the GPU)
  - the residency policy counts the gate as a turn (background jobs such as a training run wait), ArenaMemory makes
    room for each model and puts the loaded models back as they were at the end, whatever happens
  - refused before anything loads while a chat turn runs, a training run holds the GPU, or another gate runs
The phases go model by model (base, tuned, then the judge) so each model loads once. Models served by Ollama or by the
PyTorch worker ("Chat with it" of a run's adapter, source "steered": the tuned model needs no export to be measured).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.domains.science.mlresearch.training import gate_rule as rule
from engine.domains.science.mlresearch.training import gate_samples as samples
from engine.domains.science.mlresearch.training import run_report
from engine.llm.model_arena import duel, turns
from engine.llm.model_arena.memory import EMBEDDING_HINTS, ArenaMemory

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

QUEUE_PARTY = "training-gate"
SOURCES = ("ollama", "steered")             # the model sources the gate can compare
CONTEXT = 8192
ANSWER_OPTIONS = {"temperature": 0.0, "seed": 7, "num_predict": 768}
BENCH_OPTIONS = {"temperature": 0.0, "seed": 7, "num_predict": 1536}
POLL_S = 2.0
_JOB: dict[str, Any] = {}                   # the gate in progress, or the last one: {"task", "stop", "state"}


class Refused(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


class Stopped(Exception):
    """The owner stopped the gate."""


@dataclass
class GateRequest:
    base: str
    tuned: str
    judge: str
    source: str = "holdout"
    benchmark: str = "smoke"
    prompts: int = 24


def estimate_seconds(prompts: int, cases: int) -> int:
    """A rough duration on an 8 GB GPU with ~2-4B models: 6 s an answer, 8 s a case, 4 s a vote, 20 s a load."""
    return int(2 * 6 * prompts + 2 * 8 * cases + 2 * 4 * prompts + 3 * 20)


def gate_models(models: list[Any]) -> list[Any]:
    """The chat models a gate can compare: Ollama's local ones and the PyTorch worker's, no embedding model."""
    return [m for m in models if getattr(m, "source", "") in SOURCES and "embedding" not in (m.capabilities or [])
            and not any(hint in m.name.lower() for hint in EMBEDDING_HINTS)]


def state() -> dict | None:
    """The gate in progress (running true) or the last one since the engine started; None before any."""
    return dict(_JOB["state"]) if _JOB else None


def running() -> bool:
    task = _JOB.get("task")
    return task is not None and not task.done()


def stop() -> bool:
    if not running():
        return False
    _JOB["stop"].set()
    return True


async def check(services: "ModelAccess", run_dir: Path, request: GateRequest, chat_running: Callable[[], bool]) -> dict:
    """What the gate will ask ({"prompts", "cases", "infos"}), or Refused before anything loads."""
    if running():
        raise Refused(409, "an evaluation gate is already running")
    if chat_running():
        raise Refused(409, "a chat turn is running: the gate waits until it ends")
    if getattr(getattr(services.ollama, "gpu", None), "background_holders", None):
        raise Refused(409, "a training run holds the GPU: stop or finish it first")
    names = (request.base, request.tuned, request.judge)
    if not all(names) or len(set(names)) < 3:
        raise Refused(400, "choose three different models: the base, the tuned model and a judge that is neither")
    offered = {m.name: m for m in gate_models(await services.models.list_models())}
    missing = [name for name in names if name not in offered]
    if missing:
        raise Refused(400, f"not in the model list: {', '.join(missing)}")
    try:
        prompts = await asyncio.to_thread(samples.load_prompts, services.settings, run_dir, request.source,
                                          request.prompts)
        cases = await asyncio.to_thread(samples.benchmark_cases, request.benchmark)
    except ValueError as exc:
        raise Refused(400, str(exc)) from None
    if not prompts:
        raise Refused(400, f"no held-out prompts in the {request.source} set of this run")
    if any(offered[name].source == "ollama" for name in names) and not await services.ollama.is_available():
        raise Refused(503, "Ollama is not running")
    return {"prompts": prompts, "cases": cases, "infos": {name: offered[name] for name in names}}


def start(services: "ModelAccess", run_dir: Path, request: GateRequest, prepared: dict,
          chat_running: Callable[[], bool],
          user_id: str | None = None, poll_s: float = POLL_S) -> dict:
    """Starts the gate in the background; its first state."""
    if running():
        raise Refused(409, "an evaluation gate is already running")
    total = 4 * len(prepared["prompts"]) + 2 * len(prepared["cases"])
    progress = {"run": Path(run_dir).name, "running": True, "phase": "starting", "done": 0, "total": total,
                "waiting_chat": False, "yielded": 0, "started": time.time(), "models": {
                    "base": request.base, "tuned": request.tuned, "judge": request.judge},
                "source": request.source, "benchmark": request.benchmark, "verdict": None, "error": ""}
    stopping = asyncio.Event()

    async def work() -> None:
        try:
            record = await run(services, Path(run_dir), request, prepared, chat_running, stopping, progress,
                               user_id=user_id, poll_s=poll_s)
            progress.update(verdict=record.get("verdict"), phase=record.get("status", "finished"))
        except Exception as exc:                   # a bug or Ollama gone: the run's state says so, nothing written
            logger.warning("Evaluation gate failed: %s", exc, exc_info=True)
            progress.update(phase="failed", error=str(exc) or type(exc).__name__)
        finally:
            progress.update(running=False, waiting_chat=False, ended=time.time())

    _JOB.clear()
    _JOB.update(stop=stopping, state=progress)
    _JOB["task"] = asyncio.get_running_loop().create_task(work())
    return dict(progress)


async def wait_finished() -> None:
    """Waits for the gate in progress (tests)."""
    task = _JOB.get("task")
    if task is not None:
        await asyncio.shield(task)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

async def _wait_chat(chat_running: Callable[[], bool], stopping: asyncio.Event, progress: dict, poll_s: float) -> None:
    while chat_running():
        progress["waiting_chat"] = True
        if stopping.is_set():
            raise Stopped()
        await asyncio.sleep(poll_s)
    progress["waiting_chat"] = False
    if stopping.is_set():
        raise Stopped()


async def _ask(services: "ModelAccess", name: str, info: Any, messages: list[dict], options: dict,
               chat_running: Callable[[], bool], stopping: asyncio.Event, progress: dict, user_id: str | None,
               poll_s: float) -> dict:
    """One answer, asked again when a chat turn stopped it; {"text", "truncated"}. Stopped when the owner stops."""
    while True:
        await _wait_chat(chat_running, stopping, progress, poll_s)
        queue, held = await duel.ticket(services, name, user_id, QUEUE_PARTY)
        pieces: list[str] = []

        def collect(event: dict) -> None:
            if event.get("type") == "delta":
                pieces.append(event.get("text") or "")

        def should_stop() -> str:
            return "owner" if stopping.is_set() else "chat" if chat_running() else ""

        try:
            result = await turns.answer(services.ollama, name, messages, {**options, "num_ctx": CONTEXT},
                                        duel.think_flag(info, False), collect, "gate", should_stop, None,
                                        throttle_s=0.05)
        finally:
            if queue is not None:
                await queue.release(held)
        if result.get("stopped") == "owner":
            raise Stopped()
        if result.get("stopped") == "chat":
            progress["yielded"] += 1
            continue
        return {"text": "".join(pieces).strip(), "truncated": result.get("done_reason") == "length"}


async def _answers(ask: Callable, model: str, prompts: list[dict], cases: list[dict], progress: dict) -> dict:
    """One model's answers: {"prompts": {id: text or None}, "cases": [{"id", "status"}]}; a failed answer is None."""
    answers: dict[str, str | None] = {}
    graded: list[dict] = []
    for sample in prompts:
        try:
            answers[sample["id"]] = (await ask(model, sample["messages"], ANSWER_OPTIONS))["text"]
        except Stopped:
            raise
        except Exception as exc:                   # this answer failed: the pair is left out, the gate goes on
            logger.warning("Evaluation gate: %s failed on %s: %s", model, sample["id"], exc)
            answers[sample["id"]] = None
        progress["done"] += 1
    for case in cases:
        try:
            reply = await ask(model, [{"role": "user", "content": samples.case_prompt(case)}], BENCH_OPTIONS)
            graded.append(samples.grade(case, reply["text"], reply["truncated"]))
        except Stopped:
            raise
        except Exception as exc:
            logger.warning("Evaluation gate: %s failed on case %s: %s", model, case.get("id"), exc)
            graded.append({"id": case.get("id"), "status": "ERROR", "got": ""})
        progress["done"] += 1
    return {"prompts": answers, "cases": graded}


async def _judge(ask: Callable, judge: str, sample: dict, base: str, tuned: str) -> dict:
    votes = []
    for order, first, second in (("base_first", base, tuned), ("tuned_first", tuned, base)):
        try:
            reply = await ask(judge, samples.judge_messages(sample, first, second), samples.JUDGE_OPTIONS)
            vote, reason = samples.parse_vote(reply["text"])
        except Stopped:
            raise
        except Exception as exc:
            logger.warning("Evaluation gate: the judge failed on %s: %s", sample["id"], exc)
            vote, reason = None, ""
        votes.append({"order": order, "vote": vote, "reason": reason})
    return {"votes": votes, "winner": samples.winner(votes[0]["vote"], votes[1]["vote"])}


async def _make_room(memory: ArenaMemory, info: Any) -> None:
    if getattr(info, "source", "") == "ollama":    # the PyTorch worker frees Ollama's VRAM by itself before it answers
        await memory.make_room(info.name)


async def run(services: "ModelAccess", run_dir: Path, request: GateRequest, prepared: dict,
              chat_running: Callable[[], bool],
              stopping: asyncio.Event, progress: dict, *, user_id: str | None = None, poll_s: float = POLL_S) -> dict:
    """The whole gate; its record (written unless the owner stopped it: then a "stopped" record without a verdict)."""
    infos, prompts, cases = prepared["infos"], prepared["prompts"], prepared["cases"]
    started = time.time()

    async def ask(model: str, messages: list[dict], options: dict) -> dict:
        return await _ask(services, model, infos[model], messages, options, chat_running, stopping, progress,
                          user_id, poll_s)

    memory = ArenaMemory(services)
    residency = getattr(services, "residency", None)
    if residency is not None:
        residency.turn_started()                   # background jobs wait for the gate, as for a chat turn
    answers: dict[str, dict] = {}
    judged: dict[str, dict] = {}
    try:
        await memory.snapshot(tuple(name for name, info in infos.items() if info.source == "ollama"))
        for role, model in (("base", request.base), ("tuned", request.tuned)):
            progress["phase"] = role
            await _make_room(memory, infos[model])
            answers[role] = await _answers(ask, model, prompts, cases, progress)
        progress["phase"] = "judge"
        await _make_room(memory, infos[request.judge])
        for sample in prompts:
            base, tuned = answers["base"]["prompts"][sample["id"]], answers["tuned"]["prompts"][sample["id"]]
            if base is not None and tuned is not None:
                judged[sample["id"]] = await _judge(ask, request.judge, sample, base, tuned)
            progress["done"] += 2
    except Stopped:
        return rule.write_record(run_dir, {"status": "stopped", "verdict": None, "models": progress["models"],
                                           "started": started, "finished": time.time()})
    finally:
        try:
            await memory.restore(chat_running())
        finally:
            if residency is not None:
                residency.turn_finished()
    progress["phase"] = "writing"
    return await asyncio.to_thread(_write, run_dir, request, prompts, answers, judged, started, progress)


def _write(run_dir: Path, request: GateRequest, prompts: list[dict], answers: dict, judged: dict, started: float,
           progress: dict) -> dict:
    arena = rule.arena_leg([judged[s["id"]]["winner"] for s in prompts if s["id"] in judged])
    bench = rule.benchmark_leg(request.benchmark, answers["base"]["cases"], answers["tuned"]["cases"])
    tuned_cases = {row["id"]: row for row in answers["tuned"]["cases"]}
    shown = [{"id": s["id"], "prompt": samples.shown(samples.prompt_text(s["messages"])),
              "reference": samples.shown(s.get("reference") or ""),
              "base": samples.shown(answers["base"]["prompts"][s["id"]] or ""),
              "tuned": samples.shown(answers["tuned"]["prompts"][s["id"]] or ""),
              **judged.get(s["id"], {"votes": [], "winner": None})} for s in prompts]
    cases = [{"id": row["id"], "base": row["status"], "tuned": tuned_cases.get(row["id"], {}).get("status")}
             for row in answers["base"]["cases"]]
    record = {"status": "finished", **rule.decide(arena, bench), "run": Path(run_dir).name,
              "models": progress["models"], "request": asdict(request), "arena": arena, "benchmark": bench,
              "samples": shown, "cases": cases, "rule": rule.rule(), "yielded": progress["yielded"],
              "started": started, "finished": time.time(), "seconds": round(time.time() - started, 1)}
    written = rule.write_record(run_dir, record)
    run_report.write_comparison(run_dir, written)          # I213 M4: comparison.json / .md beside the record
    return written
