"""
PC-8.6: the Bug Reproducer in the ordinary bug path, and the same scenario shown before and after the fix.

A bug-fix coding turn (the localization trigger: engine/coding/analysis/localization/turn.py, debugging protocol
active) already asks the main agent for a reproduction test first (engine/coding/analysis/reproduction.py) and the
final verification proves new tests red on the old code and green on the new one (redgreen.py). With
agent.bug_reproducer_first (off by default) two steps are added:

  before_fix(loop, request)   before the first edit, the callable role "bug-reproducer" (engine/agents/roles/builtin/
                              bug-reproducer.md, run by engine.agents.roles.runner.run_role) tries to reproduce the
                              bug and to write the failing regression test. Its words are never taken for a fact: CODE
                              runs the test it names on the current code, and only a failure for the reported reason
                              (reproduction.failure_relates) makes it the turn's confirmed reproduction (the main
                              agent is told so, the debugging protocol moves on). A reproduction it could not get comes
                              back with what was observed and the missing conditions (data, platform, timing...).
  replay(card, session, ...)  at delivery: the turn's reproduction test (the role's or the agent's own) runs again on
                              the ORIGINAL sources (the red/green copy) and on the code now. The verdict is code's:
                                fixed            fails before for the reported reason, passes after: the SAME
                                                 test(s) by id, really run (same_test.py, CRIT-5)
                                not_fixed        fails before for the reported reason, still fails after
                                not_proven       fails before, and after that test was skipped, removed, renamed or
                                                 not identified while others passed: never "fixed" (fates, why)
                                not_reproduced   passes on the old code too
                                wrong_failure    fails before, for another reason (import, setup, another error)
                                blocked          it depends on something not available here (blockers below)
                                not_run          no test, no time, no framework: the reason is given
                              proof["reproduction"] = {test, source, verdict, before, after, observed, blockers,
                              not_run}: the delivery report and Run details show it under "Proof".

A blocker is named, never guessed into a pass: blockers_in() reads the failure for missing data, another platform,
timing, or a service that cannot be reached; the role's own "missing_conditions" are added as they are.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path, PurePosixPath
from typing import Any, Awaitable, Callable

from engine.coding.verification import copy_runs, same_test

logger = logging.getLogger(__name__)

ROLE = "bug-reproducer"
TEXT_CHARS = 600
MAX_BLOCKERS = 6
FIXED, NOT_FIXED, NOT_REPRODUCED, WRONG_FAILURE, BLOCKED, NOT_RUN, NOT_PROVEN = (
    "fixed", "not_fixed", "not_reproduced", "wrong_failure", "blocked", "not_run", "not_proven")
BLOCKER_PATTERNS = (
    ("data", re.compile(r"FileNotFoundError|No such file or directory|no such table|relation \"?\w+\"? does not exist|"
                        r"database \"?\w+\"? does not exist|fixture data|sample data|dataset", re.IGNORECASE)),
    ("service", re.compile(r"ConnectionRefusedError|Connection refused|ECONNREFUSED|could not connect|"
                           r"Name or service not known|Temporary failure in name resolution|getaddrinfo|"
                           r"\b50[23] (Service|Bad Gateway)|network is unreachable", re.IGNORECASE)),
    ("platform", re.compile(r"not supported on|only (on|for) (Windows|macOS|Linux)|requires? (Windows|macOS|darwin|"
                            r"win32|CUDA|a GPU)|No module named '(winreg|msvcrt|_winapi|AppKit)'|CUDA (is not "
                            r"available|error)|platform\.system|sys\.platform", re.IGNORECASE)),
    ("timing", re.compile(r"TimeoutError|timed out|deadline exceeded|race condition|intermittent|flaky",
                          re.IGNORECASE)),
)
BRIEF_GOAL = ("Reproduce this reported bug on the current code, before anyone fixes it, and write the failing "
              "regression test in the project's tests folder (suggested: {path}). Do not change the source code.\n"
              "Report: {request}")
NOTE_CONFIRMED = ("[Bug reproducer] {path} reproduces the reported bug: CarlEgid ran it on the current code and it "
                  "fails for the reported reason ({reason}):\n{failure}\nNow fix the root cause; then run {path} "
                  "again: it must pass. Keep it as the regression test.")
NOTE_UNCONFIRMED = ("[Bug reproducer] Its test {path} did not fail for the reported reason when CarlEgid ran it "
                    "({why}). Write your own reproduction test as asked, and see it fail before you fix.")
NOTE_NOT_REPRODUCED = ("[Bug reproducer] The bug did not reproduce here. Missing conditions: {missing}.{observed} "
                       "Fix only what the evidence supports, never claim a reproduction, and say plainly in the answer "
                       "that it was not reproduced and why.")

RoleRun = Callable[[str, str, Any], Awaitable[str]]


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "bug_reproducer_first", False))


def blockers_in(text: str) -> list[dict[str, str]]:
    """{"kind": data | service | platform | timing, "text": the line that says it} for each blocker in an output."""
    found: list[dict[str, str]] = []
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    for kind, pattern in BLOCKER_PATTERNS:
        line = next((line for line in lines if pattern.search(line)), "")
        if line:
            found.append({"kind": kind, "text": line[:300]})
    return found


def _texts(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value] if value else []
    return [str(item).strip()[:300] for item in items if str(item).strip()]


def _debug_test(loop: Any):
    """The reproduction test of the turn's debugging protocol (reproduction.ReproductionTest) or None."""
    return getattr(getattr(getattr(loop, "debug", None), "protocol", None), "repro", None)


def _names(loop: Any) -> list[str]:
    localization = getattr(loop, "localization", None)
    names = [s.name.split(".")[-1] for s in getattr(localization, "symbols", None) or []]
    names += [r.symbol.split(".")[-1] for r in getattr(localization, "ranges", None) or [] if r.symbol]
    return list(dict.fromkeys(n for n in names if n))


def _project_test(value: Any, root: Path) -> str:
    """The project-relative file of a "path::name" the role names, "" when it is not a file inside the project."""
    raw = str(value or "").split("::", 1)[0].strip()
    if not raw:
        return ""
    path = Path(raw) if Path(raw).is_absolute() else root / raw
    try:
        relative = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return ""
    return relative if path.is_file() else ""


def _register(session: Any, path: Path) -> None:
    """The role's test becomes a change of the turn (red/green proof, restore point originals)."""
    resolved = path.resolve()
    known: set[Path] = set()
    checkpoints, conversation = getattr(session, "checkpoints", None), getattr(session, "conversation_id", "")
    if checkpoints is not None and conversation:
        try:
            known = {Path(p).resolve() for p, _ in checkpoints.turn_changes(conversation)}
        except Exception:
            known = set()
    if resolved not in session._snapshots and resolved not in known:
        session._snapshots[resolved] = None              # written by the reproducer in this turn
    session.note_edit(resolved)


async def _confirm(loop: Any, test: Any, root: Path, relative: str) -> tuple[bool, str]:
    """CODE runs the role's test on the current code: (confirmed, why not)."""
    from engine.coding.analysis import reproduction

    session = getattr(loop, "verification", None)
    run = await copy_runs.run_tests(session, [relative], source="reproduction", phase="impact")
    if not run.ran:
        return False, run.not_run or "it did not run"
    if run.ok:
        return False, "it passed on the current code"
    relates, reason = reproduction.failure_relates(run.failure, test.symptom, _names(loop))
    if not relates:
        return False, reason
    path = root / relative
    test.path, test.absolute, test.scratch = relative, str(path.resolve()), False
    test.content = path.read_text(encoding="utf-8", errors="replace")[:reproduction.MAX_CONTENT_CHARS]
    test.tests = reproduction.test_names(test.content) or test.tests
    test.status, test.before_ok, test.failure, test.reason = reproduction.CONFIRMED, False, run.failure, reason
    test.command = test.command or f"run_tests {relative}"
    if session is not None:
        _register(session, path)
    reproduction.record_evidence(loop, test, False, "before")
    reproduction._persist(loop, test, test.summary())
    protocol = getattr(getattr(loop, "debug", None), "protocol", None)
    for note in protocol.record_failure(run.failure, f"run_tests {relative}", "run_tests") if protocol else []:
        loop.add_note(note)
    return True, ""


def _brief(request_text: str, test: Any, root: Path, localization: Any):
    from engine.agents.projects.handoff import TaskBrief

    hints = [f"{r.path} ({r.symbol or r.where()})" for r in getattr(localization, "ranges", None) or []][:5]
    return TaskBrief(task_id="reproduce-before-fix", project_id=root.name, role=ROLE,
                     goal=BRIEF_GOAL.format(path=test.suggested or "tests/", request=(request_text or "")[:1500]),
                     files=[test.suggested or "tests/"],
                     success=["the regression test fails on the current code for the reported reason",
                              "or: the conditions that are missing to reproduce it, with what was observed"],
                     context=("Code the localization points at: " + "; ".join(hints)) if hints else "")


async def before_fix(loop: Any, request_text: str, localization: Any = None, run: RoleRun | None = None) -> dict | None:
    """The role's reproduction before the first edit (module docstring); loop.bug_reproducer. Never raises."""
    services, context = getattr(loop, "_services", None), getattr(loop, "_ctx", None)
    test = _debug_test(loop)
    if context is None or not enabled(getattr(services, "settings", None)) or test is None:
        return None
    from engine.coding.analysis import reproduction
    if test.status != reproduction.PENDING or not getattr(context, "project_root", None):
        return None                                     # the pre-fetched failing test already reproduces it
    root = Path(context.project_root)
    try:
        from engine.agents.roles import runner
        from engine.core.i18n import msg

        await context.status(msg("Reproducing the bug before the fix"))
        result = await runner.run_role(ROLE, _brief(request_text, test, root, localization), context, run=run)
        art = result.artifact_json("reproduction") or {}
        found: dict[str, Any] = {
            "status": result.status, "claimed": art.get("reproduced") is True,
            "observed": str(art.get("first_result") or result.summary or "")[:TEXT_CHARS],
            "missing_conditions": _texts(art.get("missing_conditions")) + [
                b for b in _texts(result.blockers) if not b.startswith("check:")],
            "test": _project_test(art.get("regression_test"), root), "confirmed": False}
        if found["test"]:
            found["confirmed"], why = await _confirm(loop, test, root, found["test"])
            if found["confirmed"]:
                loop.add_note(NOTE_CONFIRMED.format(path=found["test"], reason=test.reason, failure=test.failure))
            else:
                found["why_not"] = why
                loop.add_note(NOTE_UNCONFIRMED.format(path=found["test"], why=why))
        else:
            missing = "; ".join(found["missing_conditions"]) or "none named"
            observed = f" Observed: {found['observed']}" if found["observed"] else ""
            loop.add_note(NOTE_NOT_REPRODUCED.format(missing=missing, observed=observed))
    except asyncio.CancelledError:
        raise
    except Exception as exc:                            # a help: the ordinary bug path goes on as before
        logger.warning("Bug reproducer not run: %s", exc, exc_info=True)
        found = {"status": "failed", "claimed": False, "observed": "", "missing_conditions": [], "test": "",
                 "confirmed": False, "why_not": f"the role failed ({type(exc).__name__})"}
    loop.bug_reproducer = found
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.decision("reproduction", "Bug reproducer: " + ("reproduced, confirmed by a run" if found["confirmed"]
                          else "not confirmed"), test=found["test"], status=found["status"])
    return found


def _target(test: Any, root: Path) -> tuple[str, dict[str, str] | None]:
    """(the test file to run, files to write first): a scratch test is written into the copies, never the project."""
    if test.absolute:
        try:
            return Path(test.absolute).resolve().relative_to(root.resolve()).as_posix(), None
        except ValueError:
            pass
    if test.path and not test.scratch and not Path(test.path).is_absolute() and (root / test.path).is_file():
        return PurePosixPath(test.path).as_posix(), None
    name = PurePosixPath(str(test.path or test.absolute or "test_repro.py").replace("\\", "/")).name
    return name, {name: test.content}


def _side(run: copy_runs.CopyRun, reason: str = "") -> dict[str, Any]:
    return {"ran": run.ran, "ok": run.ok, "failure": run.failure[-TEXT_CHARS:], "reason": reason,
            "not_run": run.not_run}


async def replay(session: Any, context: Any, loop: Any) -> dict | None:
    """proof["reproduction"] of a bug turn (module docstring); None when the turn has nothing to say about one."""
    from engine.coding.analysis import reproduction

    test, role = _debug_test(loop), getattr(loop, "bug_reproducer", None) or {}
    if test is None and not role:
        return None
    data: dict[str, Any] = {"test": "", "source": "agent", "verdict": NOT_RUN, "before": {}, "after": {},
                            "observed": role.get("observed", ""),
                            "blockers": [{"kind": "other", "text": t} for t in role.get("missing_conditions") or []],
                            "not_run": ""}
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    if test is None or not (test.path and test.content) or not root:
        data["verdict"] = BLOCKED if data["blockers"] else NOT_RUN
        data["not_run"] = "" if data["blockers"] else "no reproduction test was written in this turn"
        return data
    root = Path(root)
    relative, extra = _target(test, root)
    data["test"] = relative
    data["source"] = "bug_reproducer" if role.get("confirmed") and role.get("test") == relative else "agent"
    before = await copy_runs.run_tests(session, [relative], original=True, extra=extra)
    if not before.ran:
        data["before"], data["not_run"] = _side(before), before.not_run
        return data
    blockers = blockers_in(before.failure)
    data["observed"] = data["observed"] or (before.failure if not before.ok else "")[:TEXT_CHARS]
    if before.ok:
        data["before"], data["verdict"] = _side(before), NOT_REPRODUCED
        data["blockers"] += blockers
        return data
    relates, reason = reproduction.failure_relates(before.failure, test.symptom, _names(loop))
    data["before"] = _side(before, reason)
    if not relates:
        data["verdict"] = BLOCKED if blockers else WRONG_FAILURE
        data["blockers"] += blockers
        return data
    after = await copy_runs.run_tests(session, [relative], extra=extra)
    data["after"] = _side(after)
    if not after.ran:
        data["not_run"] = after.not_run
        return data
    # by each test's identity (CRIT-5): the test failing before must run and pass after, not another one
    fates = same_test.fates(before.failed, after if after.passed or after.failed or after.skipped else None,
                            before=before, selection=[relative])
    data["fates"] = same_test.compact(fates)
    if fates[same_test.STILL_FAILING] or not after.ok:
        data["verdict"] = NOT_FIXED
    elif same_test.proven(fates):
        data["verdict"] = FIXED
    else:
        data["verdict"], data["not_run"] = NOT_PROVEN, same_test.summary(fates)
    return data


async def attach(proof: dict, session: Any, context: Any, loop: Any) -> None:
    """The delivery hook (delivery_evidence.attach): proof["reproduction"] when the setting is on."""
    if not enabled(getattr(getattr(context, "services", None), "settings", None)):
        return
    data = await replay(session, context, loop)
    if data is None:
        return
    data["blockers"] = data["blockers"][:MAX_BLOCKERS]
    proof["reproduction"] = data
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.decision("reproduction", f"Reproduction before and after the fix: {data['verdict']}",
                          test=data["test"])


__all__ = ["attach", "before_fix", "blockers_in", "enabled", "replay"]
