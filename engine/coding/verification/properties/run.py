"""
The property checks of a coding turn (LAB-3): requirements -> functions -> one sandboxed run -> PropertyCheck rows.

run_for_turn(loop, context)   called by the review layer with the command checks (intent_checks.run_all), at every
                              check of the end-of-turn rounds. Cheap when there is nothing to do: off (agent.
                              property_checks), no project, or no cue in the request and the specs the turn read
                              (extract.has_cue: microseconds) -> []. Cached while the turn did nothing new (edits and
                              tool calls so far), like the command checks.
execute(planned, ...)         writes the probe (probe_script.py + probe_inputs.py), the spec and the original files
                              into a work folder of the chat's scratch, runs `<project python> probe.py spec.json` with
                              the runner (default: intent_checks.sandbox_runner: the chat's sandbox, network off, never
                              without isolation), reads the results and removes the folder. Time-boxed: the probe stops
                              starting checks after agent.property_checks_max_s, the runner kills it a little later.

Every run is recorded in the verification session's evidence log (RunRecord kind "property"): the proof block lists it
with the turn's other commands. Nothing is installed; hypothesis is not used (not in the sandbox environment:
inputs are the probe's own seeded generator).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shlex
import shutil
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.coding.verification.properties import extract, results, targets
from engine.coding.verification.properties.results import FAILED, NOT_RUN, PASSED, PropertyCheck

logger = logging.getLogger(__name__)

DEFAULT_MAX_S = 30.0
MIN_PROBE_S = 4.0                       # the least a probe is given under the caller's time budget of the turn
KILL_MARGIN_S = 10.0                    # the runner's own time-out: the probe's budget plus this
SEED = 20261218
MAX_EXAMPLES = 40
CALL_TIMEOUT_S = 2.0
PER_CHECK_S = 6.0
INPUTS_MODULE = "carlegid_probe_inputs.py"
RESULT_MARKER = "@@CARLEGID_PROPERTY_RESULTS@@"          # probe_script.RESULT_MARKER
Runner = Callable[[str, Path, float], Awaitable[tuple[int, str, str]]]


def enabled(context) -> tuple[bool, float]:
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    on = bool(getattr(agent, "property_checks", True))
    return on, float(getattr(agent, "property_checks_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)


def texts_of(loop) -> list[tuple[str, str]]:
    """The request, then the specs / issues the turn read (sources.py)."""
    from engine.coding.verification.request_checks import request_of

    texts = [(extract.REQUEST, request_of(loop))]
    session = getattr(loop, "verification", None)
    texts += [(f"spec:{path}", text) for path, text in (getattr(session, "spec_texts", None) or {}).items()]
    return [(source, text) for source, text in texts if text]


def _state_key(loop, texts: list[tuple[str, str]]) -> tuple:
    edits = getattr(loop, "edit_log_indexes", None)
    count = len(edits) if edits is not None else len(getattr(loop, "modified_files", None) or [])
    digest = hashlib.sha1("\0".join(text for _source, text in texts).encode("utf-8", "replace")).hexdigest()
    return (count, len(getattr(loop, "tool_log", None) or []), digest)


def _changes(loop, root: Path) -> list[tuple[str, str | None]]:
    """(project-relative path, original text) of the files the turn changed (the session's snapshots, else the
    restore points)."""
    session = getattr(loop, "verification", None)
    found: list[tuple[str, str | None]] = []
    originals = session.originals() if session is not None and hasattr(session, "originals") else None
    if originals:
        for path, original in originals.items():
            try:
                found.append((Path(path).resolve().relative_to(root.resolve()).as_posix(), original))
            except (OSError, ValueError):
                continue
        return found
    from engine.coding.verification.final_gate import _changed, turn_changes
    return _changed(root, turn_changes(loop))


async def run_for_turn(loop, context, *, status=None, runner: Runner | None = None) -> list[PropertyCheck]:
    """The turn's property checks ([] when there is nothing to check). Never raises: a crash is recorded as
    "not verified" (evidence_port.record_check_crash), never a pass."""
    try:
        on, max_s = enabled(context)
        root = getattr(context, "project_root", None)
        if not on or not root:
            return []
        texts = texts_of(loop)
        if not any(extract.has_cue(text) for _source, text in texts):
            return []                                         # the zero-cost path
        key = _state_key(loop, texts)
        state = getattr(loop, results.STATE_ATTRIBUTE, None)
        if isinstance(state, results.ChecksState) and state.key == key:
            return list(state.checks)
        checks = await _checks(loop, context, Path(root).resolve(), texts, max_s, status, runner)
        try:
            setattr(loop, results.STATE_ATTRIBUTE, results.ChecksState(key, checks))
        except AttributeError:
            pass
        return list(checks)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Property checks failed: %s", exc, exc_info=True)
        from engine.agents.review.evidence_port import record_check_crash
        record_check_crash(loop, "property checks", exc)
        return []


async def _checks(loop, context, root: Path, texts, max_s: float, status, runner) -> list[PropertyCheck]:
    requirements = extract.requirements(texts)
    if not requirements:
        return []
    changes = await asyncio.to_thread(_changes, loop, root)
    functions = await asyncio.to_thread(targets.changed_functions, root, changes)
    planned = targets.plan(requirements, functions, python_only=not targets.other_languages(changes))
    if not any(not row.reason for row in planned):
        return [_not_run(row) for row in planned]
    if status is not None:
        try:
            from engine.core.i18n import msg
            await status(msg("Checking the request's requirements by running the code..."))
        except Exception as exc:
            logger.debug("Status of the property checks not sent: %s", exc)
    from engine.coding.workspace.scratch import scratch_dir
    from engine.coding.python_pack.project import project_python

    session = getattr(loop, "verification", None)
    agent_settings = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    settings_python = str(getattr(agent_settings, "python_executable", "") or "python3")
    python = project_python(root, getattr(session, "python", "") or settings_python)
    if runner is None:
        from engine.coding.verification.intent_checks import sandbox_runner
        runner = sandbox_runner(context)
    from engine.agents.strategy import turn_deadline
    limit = turn_deadline.limit(loop, max_s + KILL_MARGIN_S, final=True)       # the caller's time budget of the turn
    if limit.too_short or limit.seconds <= MIN_PROBE_S:
        return [_not_run(row, None if row.reason else results.not_checked_reason("turn_time")) for row in planned]
    max_s = min(max_s, max(MIN_PROBE_S, limit.seconds - KILL_MARGIN_S))
    work = scratch_dir(context) / "property_checks" / f"run-{int(time.time() * 1000)}"
    checks = await execute(planned, root=root, work=work, python=python, runner=runner, max_s=max_s)
    _record(session, checks)
    return checks


def _not_run(row: targets.Planned, reason: Any = None) -> PropertyCheck:
    label = row.function.label if row.function else ""
    return PropertyCheck(row.requirement.sentence, row.requirement.kind, label, NOT_RUN,
                         reason if reason is not None else results.not_checked_reason(row.reason, label),
                         source=row.requirement.source, params=dict(row.params))


def build_spec(planned: list[targets.Planned], root: Path, work: Path, max_s: float) -> dict:
    """The probe's spec: the targets (module, file, original copy) and one check per runnable row."""
    from engine.coding.verification.properties import cues

    ids: dict[tuple, str] = {}
    spec_targets: list[dict] = []

    def target_id(function: targets.Function) -> str:
        key = (function.relative, function.name)
        if key not in ids:
            ids[key] = f"t{len(ids) + 1}"
            original = None
            if function.existed and function.original is not None:
                original = work / f"original_{ids[key]}.py"
                original.write_text(function.original, encoding="utf-8")
            spec_targets.append({"id": ids[key], "module": function.module, "function": function.name,
                                 "path": str(root / function.relative), "original": str(original) if original else None})
        return ids[key]

    checks = []
    for index, row in enumerate(planned):
        if row.reason:
            continue
        check = {"id": f"c{index}", "kind": row.requirement.kind, "params": row.params,
                 "target": target_id(row.function)}
        if row.partner is not None:
            check["partner"] = target_id(row.partner)
        checks.append(check)
    budget = max(1.0, max_s - 2.0)
    return {"paths": [str(root / "src"), str(root)], "seed": SEED, "max_examples": MAX_EXAMPLES,
            "call_timeout_s": CALL_TIMEOUT_S, "per_check_s": min(PER_CHECK_S, budget), "budget_s": budget,
            "name_hints": [list(item) for item in cues.NAME_HINTS], "key_synonyms": cues.KEY_SYNONYMS,
            "targets": spec_targets, "checks": checks, "out": str(work / "results.json")}


async def execute(planned: list[targets.Planned], *, root: Path, work: Path, python: str, runner: Runner,
                  max_s: float = DEFAULT_MAX_S) -> list[PropertyCheck]:
    """Runs the runnable rows in one probe process; every row comes back as a PropertyCheck (not run ones too)."""
    from engine.coding.verification.intent_checks import SandboxUnavailable

    work.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).parent
    shutil.copyfile(here / "probe_script.py", work / "probe.py")
    shutil.copyfile(here / "probe_inputs.py", work / INPUTS_MODULE)
    spec = build_spec(planned, root, work, max_s)
    (work / "spec.json").write_text(json.dumps(spec, default=str), encoding="utf-8")
    command = shlex.join([python, "-B", str(work / "probe.py"), str(work / "spec.json")])
    started = time.monotonic()
    error, timed_out, payload = "", False, None
    try:
        code, output, exit_reason = await runner(command, work, max_s + KILL_MARGIN_S)
        timed_out = exit_reason == "timeout"
        payload = _payload(work, output)
        if payload is None and not timed_out:
            error = f"exit code {code}: {_tail(output)}"
    except asyncio.CancelledError:
        raise
    except SandboxUnavailable:
        error = "no_sandbox"
    except Exception as exc:
        logger.warning("Property probe failed to start: %s", exc)
        error = f"{type(exc).__name__}: {exc}"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    elapsed = time.monotonic() - started
    by_check = {row["check"]: row for row in (payload or {}).get("results") or []}
    checks = []
    for index, row in enumerate(planned):
        if row.reason:
            checks.append(_not_run(row))
            continue
        outcome = by_check.get(f"c{index}")
        if outcome is None:
            reason = (results.not_checked_reason("no_sandbox") if error == "no_sandbox" else
                      results.not_checked_reason("timeout", seconds=int(max_s)) if timed_out else
                      results.not_checked_reason("error", error=error or "no result"))
            checks.append(_not_run(row, reason))
            continue
        checks.append(_from_outcome(row, outcome, max_s))
    logger.info("Property checks: %d run in %.2f s (%s)", len(by_check), elapsed,
                ", ".join(f"{c.kind}={c.status}" for c in checks))
    return checks


def _payload(work: Path, output: str) -> dict | None:
    try:
        return json.loads((work / "results.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    for line in reversed(str(output or "").splitlines()):
        if line.startswith(RESULT_MARKER):
            try:
                return json.loads(line[len(RESULT_MARKER):])
            except ValueError:
                return None
    return None


def _tail(output: str) -> str:
    return " ".join(str(output or "").split())[-200:]


def _from_outcome(row: targets.Planned, outcome: dict, max_s: float) -> PropertyCheck:
    label = row.function.label
    check = PropertyCheck(row.requirement.sentence, row.requirement.kind, label, source=row.requirement.source,
                          params=dict(row.params), examples=int(outcome.get("examples") or 0),
                          seconds=float(outcome.get("seconds") or 0.0), before=str(outcome.get("before") or ""))
    status = outcome.get("status")
    if status == "pass":
        check.status = PASSED
        from engine.core.i18n import msg
        check.reason = (msg("Held on {count} generated inputs of {function}; it failed on the code before the change",
                            count=check.examples, function=label) if check.proven else
                        msg("Held on {count} generated inputs of {function}", count=check.examples, function=label))
    elif status == "fail":
        from engine.core.i18n import msg
        check.status, check.blocking = FAILED, row.blocking
        check.counterexample = str(outcome.get("counterexample") or "")[:300]
        check.detail = str(outcome.get("detail") or "")[:400]
        check.reason = msg("{function} breaks it for the input {input}: {detail}", function=label,
                           input=check.counterexample[:120], detail=check.detail[:240])
    else:
        check.reason = results.not_checked_reason(str(outcome.get("reason") or "error"), label,
                                                  str(outcome.get("error") or ""), seconds=int(max_s))
    return check


def _record(session, checks: list[PropertyCheck]) -> None:
    """The run goes into the evidence log of the verification session (kind "property")."""
    log = getattr(session, "evidence", None)
    ran = [check for check in checks if check.status != NOT_RUN]
    if log is None or not hasattr(log, "record") or not ran:
        return
    from engine.coding.verification.evidence import RunRecord

    passed = [f"{c.function}::{c.kind}" for c in ran if c.status == PASSED]
    failed = [f"{c.function}::{c.kind}" for c in ran if c.status == FAILED]
    log.record(RunRecord(kind="property", source="property_check", command=f"property checks ({len(ran)})",
                         passed=passed, failed=failed, exit_code=1 if failed else 0,
                         duration_s=round(sum(c.seconds for c in ran), 2),
                         edit_generation=getattr(session, "generation", 0),
                         note="; ".join(str(c.reason) for c in ran)[:300]))


__all__ = ["build_spec", "enabled", "execute", "run_for_turn", "texts_of"]
