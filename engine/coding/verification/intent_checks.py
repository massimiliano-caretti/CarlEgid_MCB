"""
Executable success checks from the Intent Contract of a coding turn (engine/agents/intent, loop.intent).

  P6  quoted commands  every command quoted in the request (contract.commands, at most MAX_CHECKS) runs at the end of
                       the turn in the open project, in the sandbox (purpose tests, network off, CHECK_TIMEOUT_S, output
                       capped). Success = exit code 0 AND, when the request states what it prints
                       (contract.expected_outputs), that text in the output (whitespace normalised, literal match,
                       case-insensitive only for a single plain word). A failed check is a BLOCKING finding given back
                       to the model inside the shared fix-round budget of the review coordinator
                       (engine/agents/review/coordinator.py); the card shows each check as a requirement-like row.
                       A command killed by CHECK_TIMEOUT_S is reported "not run" (never "failed": it proved nothing).
                       Never run (reported "not run", never "passed"): destructive-looking commands
                       (security/destructive_guard), commands that need the network or act outside the project
                       (permissions/impact.py), no open project, no sandbox isolation, fast effort.
  P10 measure first    performance goals without a metric ("faster", "optimise"): a step note asks for a baseline
                       measurement before the change; at the end, a non-blocking report line when the model made no
                       measurement both before the first edit and after the last one (tests, benchmarks, timing,
                       probe_function).

  run_all              the command checks and the request's property checks (LAB-3, properties/: "every returned date
                       is UTC" run against the produced code) in one list of the same protocol, for the review layer.

No model call here. Results are cached per state of the turn (edits and tool calls so far): the coordinator asks again
after a fix round and the commands run again only when something happened in between.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.core.i18n import localization_fields, msg

logger = logging.getLogger(__name__)

MAX_CHECKS = 3
CHECK_TIMEOUT_S = 60.0
OUTPUT_TAIL_CHARS = 1500                 # output kept for the model and the evidence
FIX_OUTPUT_CHARS = 700                   # output tail shown to the model in the fix note
PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"
CATEGORY = "command_check"
PROPERTY_CATEGORY = "property_check"     # properties/results.py: the request's property checks (LAB-3)
CATEGORIES = (CATEGORY, PROPERTY_CATEGORY)
STATE_ATTRIBUTE = "intent_checks"
NO_CHECK_ACTIONS = {"explain", "research", "plan"}

MEASURE_NOTE = ("[Measure first] Measure a baseline first (run the relevant test/benchmark, or probe_function for a "
                "Python function), change, then compare and report the numbers.")

# (command line) -> (exit code, output, exit reason) ; the default runs it in the sandbox of the chat
Runner = Callable[[str, Path, float], Awaitable[tuple[int, str, str]]]


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

@dataclass
class CommandCheck:
    command: str
    expected: str = ""
    status: str = NOT_RUN
    reason: Any = ""                     # msg() text: why it failed / was not run, or what it proved
    exit_code: int | None = None
    output: str = ""                     # tail of the output
    blocking: bool = False               # a failure the model must fix (a timeout is reported, not blocking)
    seconds: float = 0.0
    timed_out: bool = False              # killed by CHECK_TIMEOUT_S: status NOT_RUN (it ran, but proved nothing)

    def title(self) -> str:
        if self.expected:
            return msg("Command `{command}` prints `{expected}`", command=_short(self.command, 120),
                       expected=_short(self.expected, 80))
        return msg("Command `{command}` runs successfully", command=_short(self.command, 120))

    def row(self, row_id: int) -> dict:
        """Requirement-like row of the verification card (met / unmet / unchecked = not run)."""
        status = {PASSED: "met", FAILED: "unmet"}.get(self.status, "unchecked")
        evidence = {"text": str(self.reason), **localization_fields(self.reason)} if self.reason else None
        return {"id": row_id, "text": str(self.title()), "kind": "command", "status": status, "evidence": evidence,
                "method": "command"}

    def finding(self):
        """Finding of a failed check (None otherwise): high = blocking, low = reported only."""
        if self.status != FAILED:
            return None
        from engine.agents.review.findings import Finding

        message = self.reason or msg("Command `{command}` failed", command=_short(self.command, 120))
        return Finding(severity="high" if self.blocking else "low", message=str(message)[:600],
                       evidence=_short(self.command, 200), category=CATEGORY, source="verification",
                       key=getattr(message, "key", ""), params=dict(getattr(message, "params", {}) or {}))

    def fix_line(self) -> str:
        """The failed check for the model (English): what was expected, what happened, the output tail."""
        expectation = f" and print `{self.expected}`" if self.expected else ""
        tail = self.output[-FIX_OUTPUT_CHARS:].strip()
        return (f"The request asks that `{self.command}` succeeds{expectation}, but it does not: {self.reason}. "
                f"Output tail:\n{tail or '(no output)'}")

    def report_line(self) -> str:
        """Still failing / not run at the end: a line of the correction block under the answer (msg() text)."""
        return self.reason

    def to_dict(self) -> dict:
        return {"command": self.command, "expected": self.expected, "status": self.status, "reason": str(self.reason),
                "exit_code": self.exit_code, "output": self.output[-OUTPUT_TAIL_CHARS:], "blocking": self.blocking,
                "seconds": round(self.seconds, 2)}


@dataclass
class ChecksState:
    """The checks of the turn (on the loop) and the state of the turn they describe."""
    key: tuple = ()
    checks: list[CommandCheck] = None    # type: ignore[assignment]


def _short(text: Any, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


# --------------------------------------------------------------------------- #
# Expected output
# --------------------------------------------------------------------------- #

PLAIN_WORD = re.compile(r"[A-Za-z]+")


def output_matches(expected: str, output: str) -> bool:
    """
    The expected text appears in the output: whitespace normalised on both sides, literal (regex-escaped) match, not
    inside a longer word or number ("42" is not found in "142"); case-insensitive only for one plain word ("OK" / "ok").
    """
    wanted = " ".join(str(expected or "").split())
    if not wanted:
        return True
    text = " ".join(str(output or "").split())
    pattern = re.escape(wanted)
    if re.match(r"\w", wanted):
        pattern = r"(?<![\w.])" + pattern if wanted[0].isdigit() else r"(?<!\w)" + pattern
    if re.search(r"\w$", wanted):
        pattern += r"(?!\w|\.\d)"
    flags = re.IGNORECASE if PLAIN_WORD.fullmatch(wanted) else 0
    return re.search(pattern, text, flags) is not None


# --------------------------------------------------------------------------- #
# Which commands may run
# --------------------------------------------------------------------------- #

def screen_command(command: str, context, root: Path) -> Any:
    """Why the command must not run as a check (msg() text), or "" when it may run in the sandbox."""
    from engine.security.guards.destructive_guard import shell_candidates

    try:
        destructive = bool(shell_candidates(command))
    except Exception as exc:                                  # a parser problem: do not run it
        logger.warning("Command check not screened (%s): %s", command[:80], exc)
        destructive = True
    if destructive:
        return msg("Command `{command}` not run: it looks destructive", command=_short(command, 120))
    try:
        from engine.security.permissions.impact import CATEGORY_FILE_READ, shell_impact, zone_for

        impact = shell_impact(command, root)
        outside = set(impact.categories(zone_for(context))) - {CATEGORY_FILE_READ}
        needs_host = impact.needs_host()
    except Exception as exc:
        logger.warning("Impact of the command check not classified (%s): %s", command[:80], exc)
        outside, needs_host = {"unknown"}, False
    if outside or needs_host:
        return msg("Command `{command}` not run: it needs the network or acts outside the project",
                   command=_short(command, 120))
    return ""


def sandbox_runner(context) -> Runner:
    """Runs a check in the chat's sandbox: purpose tests, network off; never without isolation."""
    async def run(command: str, root: Path, timeout_s: float) -> tuple[int, str, str]:
        from engine.coding.workspace.scratch import scratch_dir
        from engine.sandbox.core import PURPOSE_TESTS, plan_for, run_sandboxed

        plan = plan_for(context, purpose=PURPOSE_TESTS, network=False, cwd=root, timeout_s=timeout_s)
        if not plan.isolated or plan.network:
            raise SandboxUnavailable()
        env = {"PYTHONDONTWRITEBYTECODE": "1", "CARLEGID_SCRATCH": str(scratch_dir(context))}
        result = await run_sandboxed(plan, command, root, timeout_s, extra_env=env, workspace=context.workspace,
                                     label=f"intent check: {command}"[:200])
        return result.code, result.output, result.exit_reason
    return run


class SandboxUnavailable(Exception):
    """No isolation (sandbox off or bubblewrap missing): checks are not run."""


# --------------------------------------------------------------------------- #
# Running the checks
# --------------------------------------------------------------------------- #

def contract_commands(loop) -> list[tuple[str, str]]:
    """(command, expected output) of the turn's Intent Contract, at most MAX_CHECKS ([] without a contract)."""
    intent = getattr(loop, "intent", None)
    if intent is None or getattr(intent, "read_only", False) or getattr(intent, "action", "") in NO_CHECK_ACTIONS:
        return []                                             # explain / research / plan: nothing to make succeed
    commands = [str(c).strip() for c in getattr(intent, "commands", None) or [] if str(c).strip()]
    expected = getattr(intent, "expected_outputs", None) or {}
    return [(command, str(expected.get(command) or "").strip()) for command in commands[:MAX_CHECKS]]


def _state_key(loop) -> tuple:
    edits = getattr(loop, "edit_log_indexes", None)
    count = len(edits) if edits is not None else len(getattr(loop, "modified_files", None) or [])
    return (count, len(getattr(loop, "tool_log", None) or []))


def checks_of(loop) -> list[CommandCheck]:
    """The last results of the turn ([] when no check ran)."""
    state = getattr(loop, STATE_ATTRIBUTE, None)
    return list(state.checks or []) if isinstance(state, ChecksState) else []


def _not_run(command: str, expected: str, reason: Any) -> CommandCheck:
    return CommandCheck(command, expected, NOT_RUN, reason)


async def run_checks(loop, context, *, runner: Runner | None = None, status=None) -> list[CommandCheck]:
    """
    Runs the contract's commands as checks (cached while the turn did nothing new). [] when the turn has no Intent
    Contract or no quoted command. Never raises.
    """
    commands = contract_commands(loop)
    if not commands:
        return []
    key = _state_key(loop)
    state = getattr(loop, STATE_ATTRIBUTE, None)
    if isinstance(state, ChecksState) and state.key == key and state.checks is not None:
        return list(state.checks)
    checks: list[CommandCheck] = []
    root = getattr(context, "project_root", None)
    blocked: Callable[[str], Any] | None = None
    if not root or not Path(root).is_dir():
        blocked = lambda command: msg("Command `{command}` not run: no project is open", command=command)   # noqa: E731
    elif not getattr(context, "computer_access", True) or getattr(context, "restricted", False):
        blocked = lambda command: msg("Command `{command}` not run: no computer access in this chat",  # noqa: E731
                                      command=command)
    elif getattr(context, "effort", "normal") == "fast":
        blocked = lambda command: msg("Command `{command}` not run: fast effort", command=command)   # noqa: E731
    if blocked is not None:
        checks = [_not_run(c, e, blocked(_short(c, 120))) for c, e in commands]
    else:
        root = Path(root).resolve()
        runner = runner or sandbox_runner(context)
        if status is not None:
            try:
                await status(msg("Running the commands of the request..."))
            except Exception as exc:
                logger.debug("Status of the command checks not sent: %s", exc)
        for command, expected in commands:
            checks.append(await _run_one(command, expected, context, root, runner))
    _record(loop, checks)
    try:
        setattr(loop, STATE_ATTRIBUTE, ChecksState(key, checks))
    except AttributeError:
        pass
    return list(checks)


async def _run_one(command: str, expected: str, context, root: Path, runner: Runner) -> CommandCheck:
    import asyncio

    reason = screen_command(command, context, root)
    if reason:
        return _not_run(command, expected, reason)
    from engine.agents.strategy import turn_deadline
    limit = turn_deadline.limit(context, CHECK_TIMEOUT_S, final=True)      # the caller's time budget of the turn
    started = time.monotonic()
    short = _short(command, 120)
    if limit.too_short:
        return _not_run(command, expected, msg("Command `{command}` not run: no time left in this turn", command=short))
    try:
        code, output, exit_reason = await runner(command, root, limit.seconds)
    except asyncio.CancelledError:
        raise
    except SandboxUnavailable:
        return _not_run(command, expected, msg("Command `{command}` not run: no sandbox isolation on this computer",
                                               command=short))
    except Exception as exc:
        logger.warning("Command check failed to start (%s): %s", command[:80], exc)
        return _not_run(command, expected, msg("Command `{command}` not run: it could not be started ({error})",
                                               command=short, error=_short(exc, 160)))
    check = CommandCheck(command, expected, exit_code=code, output=str(output or "")[-OUTPUT_TAIL_CHARS * 4:],
                         seconds=time.monotonic() - started)
    if exit_reason == "timeout" or (code == -1 and str(output or "").startswith("Timed out")):
        check.status, check.blocking, check.timed_out = NOT_RUN, False, True
        check.reason = msg("Command `{command}` did not finish within {seconds} s", command=short,
                           seconds=int(limit.seconds))
    elif code != 0:
        check.status, check.blocking = FAILED, True
        check.reason = msg("Command `{command}` failed with exit code {code}", command=short, code=code)
    elif expected and not output_matches(expected, output):
        check.status, check.blocking = FAILED, True
        check.reason = msg("Command `{command}` exited with 0 but did not print `{expected}`", command=short,
                           expected=_short(expected, 80))
    else:
        check.status = PASSED
        check.reason = (msg("Command `{command}` exited with 0 and printed `{expected}`", command=short,
                            expected=_short(expected, 80)) if expected
                        else msg("Command `{command}` exited with 0", command=short))
    check.output = check.output[-OUTPUT_TAIL_CHARS:]
    return check


async def run_all(loop, context, *, status=None) -> list:
    """The turn's executable checks: the quoted commands (run_checks) and the request's property checks (LAB-3,
    properties/run.py), in one list of the same protocol. Never raises: a crash of one leaves the other's results."""
    checks: list = []
    if getattr(loop, "intent", None) is not None:
        try:
            checks += await run_checks(loop, context, status=status)
        except Exception as exc:
            logger.warning("Command checks failed: %s", exc)
            from engine.agents.review.evidence_port import record_check_crash
            record_check_crash(loop, "command checks", exc)
    from engine.coding.verification.properties.run import run_for_turn
    return checks + await run_for_turn(loop, context, status=status)


def _record(loop, checks: list[CommandCheck]) -> None:
    """The runs that happened go into the evidence log of the verification session (kind "command")."""
    session = getattr(loop, "verification", None)
    log = getattr(session, "evidence", None)
    if log is None or not hasattr(log, "record"):
        return
    from engine.coding.verification.evidence import RunRecord

    for check in checks:
        if check.status == NOT_RUN and not check.timed_out:
            continue
        log.record(RunRecord(kind="command", source="intent_check", command=check.command[:500],
                             exit_code=check.exit_code, timed_out=check.timed_out,
                             duration_s=round(check.seconds, 2), edit_generation=getattr(session, "generation", 0),
                             note=str(check.reason)[:300]))


# --------------------------------------------------------------------------- #
# What the review layer reads
# --------------------------------------------------------------------------- #

def findings_of(checks: list[CommandCheck]) -> list:
    return [f for f in (check.finding() for check in checks) if f is not None]


def fix_lines(checks: list[CommandCheck]) -> list[str]:
    return [check.fix_line() for check in checks if check.status == FAILED and check.blocking]


def annotate_evidence(evidence, checks: list[CommandCheck]) -> None:
    """Checks not run -> "skipped" rows of the evidence (the card shows what was not verified); property checks also
    set the evidence's property failures and red/green rows (properties/results.py)."""
    if evidence is None:
        return
    if any(getattr(check, "category", CATEGORY) == PROPERTY_CATEGORY for check in checks):
        from engine.coding.verification.properties.results import annotate_evidence as property_evidence
        property_evidence(evidence, checks)
    skipped = getattr(evidence, "skipped", None)
    if skipped is None:
        return
    texts = {item.get("text") for item in skipped if isinstance(item, dict)}
    for check in checks:
        if check.status == NOT_RUN and check.reason and str(check.reason) not in texts:
            skipped.append({"text": str(check.reason), **localization_fields(check.reason)})
            texts.add(str(check.reason))


def card_rows(checks: list[CommandCheck], requirement_rows: list[dict] | None = None) -> list[dict]:
    """Requirement-like rows, numbered after the requirements of the turn."""
    start = max([int(row.get("id") or 0) for row in requirement_rows or [] if isinstance(row.get("id"), int)] or [0])
    return [check.row(start + index + 1) for index, check in enumerate(checks)]


def report_lines(checks: list[CommandCheck]) -> list[str]:
    """Still failing or not run at the end of the turn: lines of the correction block under the answer."""
    return [check.report_line() for check in checks if check.status in (FAILED, NOT_RUN) and check.reason]


# --------------------------------------------------------------------------- #
# P10: measure first
# --------------------------------------------------------------------------- #

MEASURE_TOOLS = {"run_tests", "probe_function"}
BENCH_SHELL = re.compile(r"\b(bench\w*|timeit|hyperfine|perf\s+stat|cProfile|profile|pyinstrument|py-spy|asv|"
                         r"pytest-benchmark|/usr/bin/time)\b|(?:^|[;&|]\s*)time\s+\S", re.IGNORECASE)
BENCH_PYTHON = re.compile(r"\b(timeit|perf_counter|process_time|cProfile|pyinstrument|tracemalloc)\b")


def performance_goal(loop) -> bool:
    """The contract has a performance vague term ("faster", "optimise") without a metric."""
    intent = getattr(loop, "intent", None)
    if intent is None or not getattr(intent, "vague_terms", None):
        return False
    from engine.agents.intent.detectors import is_performance_term
    return any(is_performance_term(term) for term in intent.vague_terms)


def measure_first(loop) -> bool:
    """Coding turn on an open project with a performance goal: the measure-first step note (once)."""
    session = getattr(loop, "verification", None)
    if session is None or getattr(session, "measure_requested", False) or not performance_goal(loop):
        return False
    session.measure_requested = True
    loop.add_note(MEASURE_NOTE)
    return True


def is_measurement(call: dict, result) -> bool:
    """A call of the model that measures: tests, benchmarks / timing / profiling, probe_function."""
    name = call.get("name")
    arguments = call.get("arguments") or {}
    if name in MEASURE_TOOLS:
        return True
    if name in ("run_shell", "shell_session"):
        from engine.coding.verification.loop_hooks import classify_command
        command = str(arguments.get("command") or "")
        return classify_command(command) == "test" or bool(BENCH_SHELL.search(command))
    if name in ("run_python", "python_session"):
        return bool(BENCH_PYTHON.search(str(arguments.get("code") or "")))
    return False


def observe_measurement(session, call: dict, result) -> None:
    """Measurements before the first edit and at the latest edit generation (only when measuring was requested)."""
    if not getattr(session, "measure_requested", False) or not is_measurement(call, result):
        return
    generation = int(getattr(session, "generation", 0) or 0)
    if generation == 0 or call.get("name") == "probe_function":     # probe_function compares with the original
        session.measured_before = True
    session.measured_generation = generation


def measurement_lines(loop) -> list[str]:
    """Non-blocking report line when the requested before/after measurement was not made ([] otherwise)."""
    session = getattr(loop, "verification", None)
    if session is None or not getattr(session, "measure_requested", False):
        return []
    generation = int(getattr(session, "generation", 0) or 0)
    if generation == 0:
        return []                                             # nothing changed: nothing to compare
    if getattr(session, "measured_before", False) and getattr(session, "measured_generation", -1) == generation:
        return []
    return [msg("No before/after measurement was made")]
