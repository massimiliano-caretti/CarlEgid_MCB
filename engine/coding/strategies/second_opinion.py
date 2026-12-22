"""
A second opinion only where it is needed (agent.second_opinion, TODO CODE-SECOND).

When the turn's small model is stuck on a coding turn, CarlEgid asks a LARGER local model for ONE localized step, never
the turn: what is failing, the localized code, the turn's diff and the small model's hypotheses and failed attempts.
It answers with a diagnosis and, when it can, a concrete edit. The answer comes back to the loop as a note; with
agent.candidate_fixes on for the turn, its edit is first checked like a candidate fix (candidate_fixes.check_one: its
own isolated copy, the failing test and the related tests) and applied through the loop's edit_file only when it passes.

WHEN (the existing signals; no new detector), at a step boundary, while something fails now (the last test run failed,
the reproduction still fails) and the tests are not green:
  - a strategy reset is due (attempts.py: the same error after the fix attempts, edits back and forth, results that
    alternate, or the stuck counter's steps without progress): the FIX stage of the debugging protocol stalled;
  - the probe counter reached its cap (probe_scripts.py: debugging scripts in a row with no edit): the INSTRUMENT
    stage stalled;
  - the verification failed twice (fix rounds), the escalation's own threshold.
At most agent.second_opinion_per_turn (1) per turn, each on a new signal; never from the larger model itself (after an
escalation) and only on the main coding turn with a project and computer access.

WHICH MODEL: agent.second_opinion_model, or "" = the escalation's ranking (escalation.auto_candidates: clearly more
capable, coder-tuned first). Only an installed model: never pulled. With agent.second_opinion_placement "cpu" (the
default) it runs with num_gpu 0, held on the CPU (cpu_lane.hold), so the chat's model stays loaded on the GPU and keeps
its prompt cache (residency/backend_yield.py never stops a server for a CPU-only call). "gpu" lets the backend place it,
which on an 8 GB GPU swaps the chat's model out: the budget then counts its reload and the re-read of its prompt.

HOW LONG: second_opinion_plan.plan_budget with the caller's deadline (step_output_cap.deadline_left, else the turn's
budget) and the second model's measured speeds; when it does not fit, nothing is called and the turn is exactly as
without the setting. The slice is also the call's wall time: cut there, the turn goes on (a diagnosis line already
written is kept). Every call is traced (kind "second_opinion", the real token counts, the model "<name>~cpu" so the
CPU speeds are learned apart from the GPU ones), plus the trace event and the task part "second_opinion".
Glue: engine/coding/assist/loop_hooks.after_step.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.coding.strategies.second_opinion_plan import (
    DEFAULT_MAX_S, DEFAULT_PER_TURN, DEFAULT_SHARE, DEFAULT_TOKENS, MODE_OFF, PLACEMENT_CPU, PLACEMENT_GPU,
    SECOND_NUM_CTX, Answer, Budget, Facts, applied_note, build_prompt, parse_answer, plan_budget, rejected_note,
    suggested_note,
)

logger = logging.getLogger(__name__)

STATE_ATTRIBUTE = "_second_opinion"
VERIFICATION_ROUNDS = 2            # = escalation.ESCALATE_AFTER_VERIFICATION
MAX_FILES = 4
OFFLOAD_RAM_SHARE = 0.7            # = loop_hooks.OFFLOAD_RAM_SHARE: the CPU placement's weights in at most this share
TEMPERATURE, SEED = 0.2, 2900
VALIDATION_MARGIN_S = 20.0         # time the turn keeps after checking the edit in a copy
COMMAND_TOOLS = ("run_tests", "run_python", "run_shell", "shell_session", "python_session", "trace_execution")


@dataclass
class _TurnState:
    count: int = 0
    last: tuple = ()
    blocked: str = ""               # the model is missing or does not fit: not looked for again in this turn


@dataclass
class Outcome:
    reason: str
    model: str = ""
    placement: str = PLACEMENT_CPU
    budget: Budget | None = None
    slim: bool = False
    answer: Answer | None = None
    edit_files: list[str] = field(default_factory=list)
    checked: bool = False
    passed: bool = False
    applied: bool = False
    result: str = ""                # what happened, one line (the record)
    seconds: float = 0.0


# --------------------------------------------------------------------------- #
# When
# --------------------------------------------------------------------------- #

def _agent(loop) -> Any:
    return getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)


def _setting(loop, name: str, default: Any) -> Any:
    value = getattr(_agent(loop), name, default)
    try:
        return type(default)(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def enabled(loop) -> bool:
    """agent.second_opinion for the turn's model (auto = the small size class); never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        return on_for_size(_agent(loop), "second_opinion", getattr(getattr(loop, "_config", None), "model", None),
                           MODE_OFF)
    except Exception:
        return False


def failing_now(loop) -> bool:
    """Something fails now: the last test run, the reproduction (still failing after a fix) or the latest command."""
    from engine.agents.loop.finish_rules import done_when_green
    if getattr(loop, "last_test_ok", None) is True or done_when_green(loop):
        return False
    if getattr(loop, "last_test_ok", None) is False:
        return True
    session = getattr(loop, "debug", None)
    test = getattr(getattr(session, "protocol", None), "repro", None) if session is not None else None
    if test is not None and getattr(test, "status", "") == "still_failing":
        return True
    attempts = getattr(loop, "attempts", None)
    commands = [a for a in getattr(attempts, "attempts", None) or [] if a.kind == "command"]
    return bool(commands) and not commands[-1].ok


def stuck_signal(loop) -> str:
    """Why the small model is stuck now, from the existing signals ("" = it is not)."""
    attempts = getattr(loop, "attempts", None)
    if attempts is not None and attempts.triggered:
        return f"a strategy reset is due ({attempts.pending_reason})"
    probes = getattr(loop, "probes", None)
    if probes is not None and probes.cap and probes.run >= probes.cap:
        return f"{probes.run} debugging scripts in a row without an edit (the probe cap)"
    verification = getattr(loop, "verification", None)
    rounds = int(getattr(verification, "fix_rounds", 0) or 0) if verification is not None else 0
    if rounds >= VERIFICATION_ROUNDS:
        return f"the verification failed {rounds} times"
    return ""


def trigger(loop) -> str:
    """The stuck reason when a second opinion is due on this turn now ("" = not now)."""
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if config is None or not (config.coding and config.stream_to_user) or getattr(config, "lean", False):
        return ""
    if (getattr(context, "project_root", None) is None or getattr(context, "restricted", False)
            or not getattr(context, "computer_access", True) or getattr(context, "plan_mode", False)):
        return ""
    reason = stuck_signal(loop)
    return reason if reason and failing_now(loop) else ""


def _state(loop) -> _TurnState:
    state = loop.__dict__.get(STATE_ATTRIBUTE)
    if state is None:
        state = loop.__dict__[STATE_ATTRIBUTE] = _TurnState()
    return state


def _signature(loop, reason: str) -> tuple:
    attempts, verification = getattr(loop, "attempts", None), getattr(loop, "verification", None)
    return (reason.split(" (")[0], int(getattr(attempts, "resets", 0) or 0),
            int(getattr(verification, "fix_rounds", 0) or 0), int(getattr(getattr(loop, "probes", None), "refusals", 0)
                                                                   or 0))


async def after_step(loop, turn: Any = None, options: dict | None = None) -> None:
    """Step boundary of a coding turn: the second opinion when the model is stuck (never raises)."""
    if not enabled(loop):
        return
    state = _state(loop)
    if state.blocked or state.count >= max(0, _setting(loop, "second_opinion_per_turn", DEFAULT_PER_TURN)):
        return
    try:
        reason = trigger(loop)
        if not reason or _signature(loop, reason) == state.last:
            return
        state.last, state.count = _signature(loop, reason), state.count + 1      # one decision per signal
        outcome = await run(loop, reason, turn)
        if outcome is not None and outcome.result.startswith("not run: no model"):
            state.blocked = outcome.result
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: the normal loop always remains
        logger.warning("Second opinion skipped: %s", exc, exc_info=True)


# --------------------------------------------------------------------------- #
# The model, its placement and its speeds
# --------------------------------------------------------------------------- #

def placement_of(loop) -> str:
    value = str(_setting(loop, "second_opinion_placement", PLACEMENT_CPU) or PLACEMENT_CPU).strip().lower()
    return PLACEMENT_GPU if value == PLACEMENT_GPU else PLACEMENT_CPU


async def pick_model(loop, placement: str) -> tuple[Any | None, str]:
    """(the installed larger model, "") or (None, why). Never pulls a model."""
    from engine.coding.assist.escalation import EMBEDDING_HINTS, auto_candidates

    current = loop._config.model
    try:
        installed = await loop._services.models.list_models()
    except Exception as exc:
        return None, f"no model: the installed models were not listed ({type(exc).__name__})"
    name = str(_setting(loop, "second_opinion_model", "") or "").strip()
    if name:
        found = [m for m in installed if getattr(m, "name", None) == name and getattr(m, "source", "ollama") == "ollama"
                 and not any(hint in name.lower() for hint in EMBEDDING_HINTS)
                 and ("completion" in (getattr(m, "capabilities", None) or ["completion"]))]   # no tools needed
        if not found:
            return None, f"no model: {name} is not installed (never pulled)"
        candidates = found if name != getattr(current, "name", None) else []
    else:
        candidates = auto_candidates(current, installed, _agent(loop))
    if not candidates:
        return None, "no model: no larger language model is installed"
    if placement == PLACEMENT_CPU:
        from engine.sandbox.core import total_memory_mb
        room = total_memory_mb() * 2 ** 20 * OFFLOAD_RAM_SHARE
        fitting = [m for m in candidates if 0 < int(getattr(m, "size_bytes", 0) or 0) <= room]
        if not fitting:
            return None, f"no model: {candidates[0].name} does not fit {OFFLOAD_RAM_SHARE:.0%} of the RAM"
        return fitting[0], ""
    return candidates[0], ""


def speed_label(name: str, placement: str) -> str:
    """The speed-store identity of the second model's calls: its CPU speeds apart from its GPU / split ones."""
    return f"{name}~cpu" if placement == PLACEMENT_CPU else name


def measured_speeds(loop, label: str) -> tuple[float | None, float | None, float | None]:
    """(writing, reading, load seconds) of the second model on this machine, from the speed store (None = unknown)."""
    budget = getattr(loop, "strategy_budget", None)
    store, machine = getattr(budget, "store", None), getattr(budget, "machine", "")
    try:
        entry = store.entry(label, machine) if store is not None and machine else None
    except Exception:
        entry = None
    if not entry:
        return None, None, None

    def number(*names: str) -> float | None:
        value = next((entry.get(n) for n in names if isinstance(entry.get(n), (int, float)) and entry.get(n) > 0), None)
        return float(value) if value is not None else None
    return number("gen_tps"), number("cold_prefill_tps", "prefill_tps"), number("load_s")


async def _loaded(loop, name: str, placement: str) -> bool:
    """Loaded already, where this call wants it (a CPU-only call reloads a copy that sits on the GPU)."""
    try:
        rows = await loop._services.ollama.loaded_models()
    except Exception:
        return False
    for row in rows or []:
        if name in (row.get("name"), row.get("model")):
            return placement != PLACEMENT_CPU or not int(row.get("size_vram") or 0)
    return False


def _chat_rewarm(loop, turn: Any) -> tuple[int, float | None, float]:
    tokens = int(getattr(turn, "prompt_eval_count", 0) or getattr(turn, "estimated_tokens", 0) or 0)
    budget = getattr(loop, "strategy_budget", None)
    try:
        speeds = budget.speeds() if budget is not None else None
    except Exception:
        speeds = None
    return tokens, getattr(speeds, "prefill_tps", None), float(getattr(speeds, "load_s", 0) or 0)


# --------------------------------------------------------------------------- #
# What the larger model is told
# --------------------------------------------------------------------------- #

def _relative(path: str, root: Path) -> str | None:
    from engine.coding.strategies.candidate_fixes import _relative as relative
    return relative(path, root)


def latest_failure(loop) -> tuple[str, str]:
    """(the target, the output) of the latest failing command of the turn."""
    from engine.agents.modes.debug_mode.detection import RUN_FAILURE

    recent = list(zip(getattr(loop, "tool_log", None) or [], getattr(loop, "tool_outputs", None) or []))[-8:]
    for (name, ok), output in reversed(recent):
        if name in COMMAND_TOOLS and (not ok or RUN_FAILURE.search(output or "")):
            attempts = getattr(loop, "attempts", None)
            key = str(getattr(attempts, "last_failing_key", "") or "")
            return (key.split(":", 1)[1] if ":" in key else name), str(output or "")
    session = getattr(loop, "debug", None)
    failure = str(getattr(getattr(session, "protocol", None), "failure", "") or "") if session is not None else ""
    return "the reproduction", failure


def facts_of(loop, reason: str, turn: Any = None) -> Facts:
    from engine.coding.strategies.candidate_fixes import _editable, _request_text
    from engine.coding.strategies.code_verifier import turn_diff

    root = Path(loop._ctx.project_root)
    target, failure = latest_failure(loop)
    shown_target = _relative(target, root) or target
    try:
        diff = turn_diff(loop._ctx, max_chars=6000)
    except Exception:
        diff = ""
    thoughts: list[str] = []
    session = getattr(loop, "debug", None)
    if session is not None:
        thoughts += [f"hypothesis: {h}" for h in session.protocol.hypotheses]
    attempts = getattr(loop, "attempts", None)
    if attempts is not None:
        thoughts += [f"failed: {line}" for line in attempts.tried_lines(4)]
    words = " ".join(str(getattr(turn, "content", "") or "").split())
    if words:
        thoughts.append(f"its latest words: {words[:300]}")
    paths: list[str] = []
    from engine.coding.strategies.second_opinion_plan import TRACE_LINE
    for match in TRACE_LINE.finditer(failure):
        relative = _relative(match.group(1) or match.group(3), root)
        if relative and relative not in paths:
            paths.append(relative)
    for path in getattr(loop, "modified_files", None) or []:
        relative = _relative(str(path), root)
        if relative and relative not in paths:
            paths.append(relative)
    localization = getattr(loop, "localization", None)
    ranges: dict[str, list[tuple[int, int]]] = {}
    for location in getattr(localization, "ranges", None) or []:
        ranges.setdefault(location.path, []).append((int(location.start), int(location.end or location.start)))
        if location.path not in paths:
            paths.append(location.path)
    for candidate in getattr(localization, "files", None) or []:
        if candidate.path not in paths:
            paths.append(candidate.path)
    contents = {}
    for path in paths:
        try:
            contents[path] = (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    editable = _editable(loop, contents)
    return Facts(_request_text(loop), reason, shown_target, failure, diff, thoughts,
                 dict(list(editable.items())[:MAX_FILES]), ranges)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def _left(loop) -> float | None:
    from engine.coding.strategies.candidate_fixes import time_left
    return time_left(loop)


async def run(loop, reason: str, turn: Any = None, copies_factory=None) -> Outcome:
    """Asks the larger model once (module docstring); the note and the record. Never edits without a passing check."""
    from engine.llm.context.context_builder import estimate_text_tokens

    started = time.monotonic()
    placement = placement_of(loop)
    outcome = Outcome(reason, placement=placement)
    model, why = await pick_model(loop, placement)
    if model is None:
        outcome.result = f"not run: {why}"
        return _finish(loop, outcome, started)
    outcome.model = model.name
    facts = facts_of(loop, reason, turn)
    gen_tps, prefill_tps, load_s = measured_speeds(loop, speed_label(model.name, placement))
    loaded = await _loaded(loop, model.name, placement)
    rewarm_tokens, chat_prefill, chat_load = _chat_rewarm(loop, turn)
    left = _left(loop)
    budget = prompt = None
    for slim in (False, True):
        prompt = build_prompt(facts, slim)
        budget = plan_budget(left_s=left, prompt_tokens=estimate_text_tokens(prompt), placement=placement,
                             gen_tps=gen_tps, prefill_tps=prefill_tps, load_s=load_s, loaded=loaded,
                             size_gb=float(getattr(model, "size_bytes", 0) or 0) / 2 ** 30,
                             chat_rewarm_tokens=rewarm_tokens, chat_prefill_tps=chat_prefill, chat_load_s=chat_load,
                             share=_setting(loop, "second_opinion_time_share", DEFAULT_SHARE),
                             max_s=_setting(loop, "second_opinion_max_s", DEFAULT_MAX_S),
                             max_tokens=_setting(loop, "second_opinion_tokens", DEFAULT_TOKENS))
        outcome.budget, outcome.slim = budget, slim
        if budget.fits:
            break
    if not budget.fits:                                   # no model call: the turn exactly as before
        outcome.result = f"not run: {budget.reason}"
        return _finish(loop, outcome, started)
    await _status(loop)
    answer = await ask(loop, model.name, prompt, budget, placement)
    outcome.answer = answer
    if not answer.diagnosis:
        outcome.result = "no usable answer" + (f" ({answer.error})" if answer.error else "")
        return _finish(loop, outcome, started)
    await _deliver(loop, outcome, facts, answer, copies_factory)
    return _finish(loop, outcome, started)


async def ask(loop, name: str, prompt: str, budget: Budget, placement: str) -> Answer:
    """One streamed call of the larger model, cut at the budget's slice; traced as a call of kind second_opinion."""
    from engine.llm.residency import cpu_lane

    options = {"num_ctx": SECOND_NUM_CTX, "num_predict": budget.tokens, "temperature": TEMPERATURE, "seed": SEED}
    if placement == PLACEMENT_CPU:
        options["num_gpu"] = 0                            # never on the GPU: the chat's model stays loaded
        cpu_lane.hold(name)
    messages = [{"role": "user", "content": prompt}]
    parts: list[str] = []
    final: dict = {}
    began = time.monotonic()

    async def consume() -> None:
        stream = loop._services.ollama.chat_stream(name, messages, tools=None, think=False, options=options)
        async with aclosing(stream):
            async for chunk in stream:
                content = (chunk.get("message") or {}).get("content")
                if content:
                    parts.append(content)
                if chunk.get("done"):
                    final.update(chunk)

    complete, error = True, ""
    try:
        await asyncio.wait_for(consume(), timeout=max(1.0, budget.slice_s))
    except asyncio.TimeoutError:
        complete, error = False, f"cut at the time slice ({budget.slice_s:.0f} s)"
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # missing, overloaded or refused: the turn goes on
        complete, error = False, f"{type(exc).__name__}: {str(exc)[:160]}"
    finally:
        if placement == PLACEMENT_CPU:
            cpu_lane.release(name)
    text = "".join(parts)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            trace.record_call(model=speed_label(name, placement), options=options, messages=messages, tools=None,
                              think=False, final=final, content=text, wall_s=time.monotonic() - began,
                              kind="second_opinion", error=error)
        except Exception as exc:
            logger.debug("Second opinion call not traced: %s", exc)
    found = parse_answer(text, complete and not error)
    found.error = error
    return found


async def _deliver(loop, outcome: Outcome, facts: Facts, answer: Answer, copies_factory) -> None:
    """The note: the edit checked and applied (agent.candidate_fixes on), checked and refused, or only suggested."""
    from engine.coding.strategies.agentless_patches import apply_blocks, parse_blocks, unified_diff
    from engine.coding.workspace.edit_guard import check_edit

    root = Path(loop._ctx.project_root)
    changed, problem = apply_blocks(facts.contents, parse_blocks(answer.text)) if answer.complete else ({}, "cut")
    if changed and not problem:
        refusal = next((r for r in (check_edit(root / p, facts.contents[p], t) for p, t in changed.items()) if r), None)
        changed = {} if refusal else changed
    diff = unified_diff(facts.contents, changed) if changed else ""
    outcome.edit_files = sorted(changed)
    model = outcome.model
    if not changed:
        loop.add_note(suggested_note(model, outcome.reason, answer, facts.target))
        outcome.result = "diagnosis noted"
        return
    trigger = _check_target(loop, facts)
    if trigger is None or not _check_fits(loop):
        loop.add_note(suggested_note(model, outcome.reason, answer, facts.target, diff))
        outcome.result = "diagnosis and edit noted (not checked)"
        return
    from engine.coding.strategies.candidate_fixes import check_one
    from engine.coding.strategies.candidate_fixes_apply import apply_chosen
    from engine.coding.strategies.candidate_fixes_plan import Candidate

    candidate = Candidate(1, TEMPERATURE, "second opinion", hypothesis=answer.diagnosis[:200], files=changed, diff=diff,
                          via="second_opinion")
    await check_one(loop, trigger, candidate, copies_factory)
    outcome.checked, outcome.passed = candidate.validated, candidate.passed
    if candidate.passed:
        outcome.applied, why = await apply_chosen(loop, candidate, facts.contents)
        if outcome.applied:
            attempts = getattr(loop, "attempts", None)
            if attempts is not None:
                attempts.drop_trigger()                   # the reset would restore an older state over the fix
            loop.add_note(applied_note(model, outcome.reason, answer, trigger.label))
            outcome.result = "edit checked and applied"
            return
        outcome.result = f"edit passed, not applied: {why}"
        loop.add_note(suggested_note(model, outcome.reason, answer, trigger.label, diff))
        return
    state = candidate.summary().split(": ", 1)[-1]
    loop.add_note(rejected_note(model, outcome.reason, answer, trigger.label, state, diff))
    outcome.result = f"edit checked, not passing: {state}"


def _check_target(loop, facts: Facts):
    """What an edit is checked against in a copy (agent.candidate_fixes on): the reproduction, else the failing test."""
    from engine.coding.strategies import candidate_fixes as C

    if not C.enabled(loop):
        return None
    session = getattr(loop, "debug", None)
    if session is not None and session.active:
        found = C.reproduction_trigger(loop, ("confirmed", "still_failing"))
        if found is not None:
            return found
    key = str(getattr(getattr(loop, "attempts", None), "last_failing_key", "") or "")
    if key.startswith("run_tests:"):
        root = Path(loop._ctx.project_root)
        targets = [t for t in (_relative(w.split("::")[0], root) for w in key.split(":", 1)[1].split()) if t]
        if targets:
            return C.Trigger("named", targets[:3], facts.failure)
    return None


def _check_fits(loop) -> bool:
    from engine.coding.strategies.candidate_fixes import _test_seconds
    from engine.coding.strategies.candidate_fixes_plan import COPY_S, DEFAULT_TEST_S

    left = _left(loop)
    one = (_test_seconds(loop) or DEFAULT_TEST_S) + COPY_S
    return left is None or left >= 2 * one + VALIDATION_MARGIN_S


async def _status(loop) -> None:
    try:
        from engine.core.i18n import msg
        await loop._ctx.status(msg("Consulting another model"))
    except Exception as exc:
        logger.debug("Second opinion status not shown: %s", exc)


def _finish(loop, outcome: Outcome, started: float) -> Outcome:
    """The record: the trace event and the task part "second_opinion" (also when nothing was called)."""
    outcome.seconds = time.monotonic() - started
    answer = outcome.answer
    data = {"reason": outcome.reason, "model": outcome.model, "placement": outcome.placement,
            "budget": outcome.budget.as_dict() if outcome.budget is not None else None, "slim": outcome.slim,
            "diagnosis": answer.diagnosis if answer else "", "confidence": answer.confidence if answer else "",
            "complete": answer.complete if answer else None, "edit_files": outcome.edit_files,
            "checked": outcome.checked, "passed": outcome.passed, "applied": outcome.applied,
            "result": outcome.result, "seconds": round(outcome.seconds, 1)}
    text = f"{outcome.result} ({outcome.model or 'no model'}, {outcome.reason})"
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            trace.event("second_opinion", text, problem=False, **data)
        except Exception as exc:
            logger.debug("Second opinion not traced: %s", exc)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        try:
            recorder.set_part("second_opinion", data)
            recorder.decision("second_opinion", text, applied=outcome.applied)
        except Exception as exc:
            logger.debug("Second opinion not recorded: %s", exc)
    return outcome


__all__ = ["Outcome", "after_step", "ask", "enabled", "facts_of", "failing_now", "pick_model", "run", "speed_label",
           "stuck_signal", "trigger"]
