"""
Goals: an objective pursued in a chat over several unattended turns, within a budget, until a check proves it reached
("/goal make the parser handle dates 30m until tests pass").

A goal is a loop (engine/assistant/scheduler/loops.py) whose schedule carries a "goal" part, so it reuses everything the loops
have: a task of kind "loop" created only by the loop routes, iterations as unattended turns IN the chat (permission
requests denied, nobody answers a question), the per-user floors, loops.max_iterations, a busy chat never
interrupted, the stop during an iteration, persistence in the scheduled tasks (a goal survives an engine restart and
shows in the Activity panel with Pause / Resume). Nothing changes for loops or chats where no goal is started.

  schedule["goal"]  {"budget_seconds", "budget_tokens", "check": {...} | None}
  state             {"iteration", "used_seconds", "used_tokens", "extra_seconds", "extra_tokens",
                     "last_check": {"status", "detail", "exit_code", "output"}, "last_verdict", "outcome"}

Budget: the time is the WORK time of the goal (its turns and checks added up), so a paused goal or a wait between
iterations costs nothing; the tokens are the ones the model wrote in its turns (from the turn's activity events). Both
are checked between iterations (a turn is never cut in the middle); "/goal resume 30m" or "/goal resume 20k tokens"
adds budget to a goal that used it up. Without a time budget the goal gets loops.goal_default_minutes, capped by
loops.goal_max_minutes; without a token budget, no token limit.

Stop condition ("until ..."): when it names something a program can verify, CarlEgid verifies it after every
iteration, and that verdict decides (the model's own "LOOP: DONE" is not enough):

  tests pass [in <target>]      the project's tests through the run_tests machinery (sandbox, framework detection)
  `<command>` [succeeds]        a command's exit code 0, screened and run like the recipe checks (sandbox, network
  command: <command>            off, never a destructive command or one acting outside the project)
  file <path> exists            a file or folder in the chat's project / working folder

A check that cannot run (no sandbox, no tests found, killed by its time limit) pauses the goal as "not verified",
never "reached". Free text ("until the summary is good") falls back to the model's "LOOP: DONE" as in a loop.
Network users' goals only take free-text conditions (the checks need access to the computer).

Progress is visible in the chat (each iteration's note carries the iteration, the budget used and the last check
result), in the Activity panel (the task's state and last outcome) and with "/goal status"; the end of a goal is a
notification with the same numbers.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from engine.core.i18n import mark, msg
from engine.assistant.scheduler import cut_runs, loops
from engine.assistant.scheduler.loops import KIND, LoopError
from engine.core.service_views import Scheduling, SettingsView, ToolTurn

if TYPE_CHECKING:
    from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService

logger = logging.getLogger(__name__)

PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"
# Outcomes kept in the state ("/goal resume" takes back any goal that is neither reached nor stopped)
ACHIEVED, STOPPED, PAUSED, BUDGET, NOT_VERIFIED, LIMIT = "achieved", "stopped", "paused", "budget", "not_verified", "limit"
CHECK_OUTPUT_CHARS = 700                  # tail of a failed check shown to the model in the next note
FIRST_RUN_SECONDS = 1
GOAL_NOTE = (
    "[Goal iteration {iteration} of at most {maximum}, run automatically in this chat: the user may be away, actions "
    "that require permission will be denied. Objective: the message below. {stop} Budget used so far: {budget}. "
    "Work toward the objective with concrete steps, then end your answer with ONE line: `LOOP: DONE` when you "
    "believe the objective is reached, otherwise `LOOP: CONTINUE` (or `LOOP: NEXT <wait>`, e.g. `LOOP: NEXT 10m`, "
    "when something must happen before the next iteration).]\n\n"
)
STOP_VERIFIED = ("Stop condition, verified by CarlEgid after each of your turns (your own word is not enough): "
                 "{check}. Last check: {last}")
STOP_FREE = "Stop condition: {until}."

_NUMBER = r"(\d+(?:\.\d+)?)"
_TIME_WORD = re.compile(rf"^{_NUMBER}(s|sec|secs|m|min|mins|h|hr|hrs|hours?)$", re.I)
_TOKEN_WORD = re.compile(rf"^{_NUMBER}([km]?)(?:-?tok(?:ens?)?)?$", re.I)
_TOKEN_UNIT = re.compile(r"^tok(?:ens?)?$", re.I)
_TESTS = re.compile(r"^(?:the\s+|all\s+(?:the\s+)?|i\s+|tutti\s+i\s+)?tests?\s+(?:pass|passes|are\s+green|passano)"
                    r"(?:\s+(?:in|for|on)\s+(\S+))?$", re.I)
_COMMAND_QUOTED = re.compile(r"^`([^`]+)`(?:\s+(?:succeeds|passes|works|exits\s+(?:with\s+)?0|returns\s+0))?$", re.I)
_COMMAND_PREFIX = re.compile(r"^(?:command|cmd|comando|exit\s*0)\s*:\s*(.+)$", re.I)
_FILE = re.compile(r"^(?:the\s+)?(?:file|folder|il\s+file|la\s+cartella)\s+`?([^`\s]+)`?\s+(?:exists|esiste)$", re.I)
_PATH_EXISTS = re.compile(r"^`?([^`\s]*[/.][^`\s]*)`?\s+(?:exists|esiste)$", re.I)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def parse_check(text: str) -> dict[str, Any] | None:
    """The stop condition when a program can verify it (see the module docstring), else None (free text)."""
    text = " ".join(str(text or "").split()).rstrip(".")
    if not text:
        return None
    match = _TESTS.match(text)
    if match:
        return {"type": "tests", "target": (match.group(1) or "").strip("`")}
    match = _COMMAND_QUOTED.match(text) or _COMMAND_PREFIX.match(text)
    if match:
        command = match.group(1).strip().strip("`").strip()
        return {"type": "command", "command": command[:loops.MAX_CONDITION_CHARS]} if command else None
    match = _FILE.match(text) or _PATH_EXISTS.match(text)
    if match:
        return {"type": "file", "path": match.group(1)}
    return None


def describe_check(check: dict) -> str:
    """English description of a check (sent to the model and shown as the goal's condition)."""
    if check["type"] == "tests":
        return f"the project's tests pass ({check['target']})" if check.get("target") else "the project's tests pass"
    if check["type"] == "command":
        return f"the command `{check['command']}` exits with code 0"
    return f"the file {check['path']} exists"


def _token_count(number: str, unit: str) -> int:
    factor = {"k": 1000, "m": 1_000_000}.get((unit or "").lower(), 1)
    return int(round(float(number) * factor))


def _take_budget(words: list[str], from_end: bool) -> tuple[str, int] | None:
    """One budget item at an end of the words (removed from the list): ("seconds" | "tokens", amount)."""
    if not words:
        return None
    at = -1 if from_end else 0
    word = words[at].rstrip(",;")
    if from_end and len(words) >= 2 and _TOKEN_UNIT.match(word):
        number = _TOKEN_WORD.match(words[-2].rstrip(","))
        if number:
            del words[-2:]
            return "tokens", _token_count(number.group(1), number.group(2))
    if not from_end and len(words) >= 2 and _TOKEN_UNIT.match(words[1].rstrip(",;")):
        number = _TOKEN_WORD.match(word)
        if number:
            del words[:2]
            return "tokens", _token_count(number.group(1), number.group(2))
    if re.search(r"tok", word, re.I):
        number = _TOKEN_WORD.match(word)
        if number:
            words.pop(at)
            return "tokens", _token_count(number.group(1), number.group(2))
    if _TIME_WORD.match(word):
        words.pop(at)
        return "seconds", loops.parse_duration(word)
    return None


def parse_budget(text: str) -> tuple[str, int | None, int | None]:
    """
    The budget written at the start or at the end of the objective ("30m", "2h", "50k tokens", "budget 1h 20k tokens")
    -> (objective without it, seconds | None, tokens | None). A bare number is never a budget.
    """
    words = str(text or "").split()
    seconds = tokens = None
    for from_end in (True, False):
        while True:
            if words and words[-1 if from_end else 0].lower().rstrip(":") == "budget":
                words.pop(-1 if from_end else 0)
                continue
            taken = _take_budget(words, from_end)
            if not taken:
                break
            kind, amount = taken
            if kind == "seconds":
                seconds = (seconds or 0) + amount
            else:
                tokens = (tokens or 0) + amount
    return " ".join(words), seconds, tokens


def parse_command(text: str) -> dict[str, Any]:
    """
    The text after "/goal": "<objective> [budget] [until <check>]", "pause", "resume [budget]", "stop" or ""/"status".
    -> {"action", "objective", "seconds", "tokens", "until"}
    """
    text = " ".join((text or "").split())
    first, _, rest = text.partition(" ")
    word = first.lower()
    if not text or text.lower() in ("status", "list"):
        return {"action": "status"}
    if text.lower() in ("pause", "pausa"):
        return {"action": "pause"}
    if text.lower() in ("stop", "off", "cancel", "ferma"):
        return {"action": "stop"}
    if word in ("resume", "riprendi"):
        remaining, seconds, tokens = parse_budget(rest)
        if remaining:
            raise LoopError(msg("Write only a budget after resume, e.g. /goal resume 30m or /goal resume 20k tokens"))
        return {"action": "resume", "seconds": seconds, "tokens": tokens}
    parts = loops._UNTIL.split(text)
    until = ""
    if len(parts) > 1:
        until = parts[-1].strip()
        text = " until ".join(parts[:-1]).strip()           # only the LAST "until" separates the condition
    objective, seconds, tokens = parse_budget(text)
    if not objective:
        raise LoopError(msg("Write the objective: /goal <objective> [budget] [until <check>]"))
    return {"action": "start", "objective": objective[:loops.MAX_PROMPT_CHARS], "seconds": seconds, "tokens": tokens,
            "until": until[:loops.MAX_CONDITION_CHARS]}


# --------------------------------------------------------------------------- #
# Schedule, budget and progress
# --------------------------------------------------------------------------- #

def is_goal(task: dict) -> bool:
    return task.get("kind") == KIND and isinstance((task.get("schedule") or {}).get("goal"), dict)


def validate_goal(goal: dict) -> dict:
    """Shape of the goal part of a loop schedule."""
    check = goal.get("check")
    if isinstance(check, dict) and check.get("type") in ("tests", "command", "file"):
        check = {key: str(value)[:loops.MAX_CONDITION_CHARS] for key, value in check.items()
                 if key in ("type", "target", "command", "path")}
    else:
        check = None
    return {"budget_seconds": max(1, int(goal.get("budget_seconds") or 1)),
            "budget_tokens": max(0, int(goal.get("budget_tokens") or 0)), "check": check}


def budget_of(task: dict) -> tuple[int, int]:
    """(seconds, tokens) of the goal, the additions of "/goal resume <budget>" included; tokens 0 = no limit."""
    goal = task["schedule"]["goal"]
    state = task.get("state") or {}
    return (int(goal["budget_seconds"]) + int(state.get("extra_seconds") or 0),
            int(goal["budget_tokens"]) + int(state.get("extra_tokens") or 0) if goal["budget_tokens"] else 0)


def exhausted(task: dict) -> bool:
    seconds, tokens = budget_of(task)
    state = task.get("state") or {}
    return (float(state.get("used_seconds") or 0) >= seconds
            or bool(tokens and int(state.get("used_tokens") or 0) >= tokens))


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:.1f}".rstrip("0").rstrip(".")


def budget_text(task: dict) -> str:
    """English "3.5 of 60 min, 4200 of 50000 tokens" (the note to the model and the stored status)."""
    seconds, tokens = budget_of(task)
    state = task.get("state") or {}
    text = f"{_minutes(float(state.get('used_seconds') or 0))} of {_minutes(seconds)} min"
    used_tokens = int(state.get("used_tokens") or 0)
    return text + (f", {used_tokens} of {tokens} tokens" if tokens else f", {used_tokens} tokens")


def check_line(task: dict) -> str:
    """English line of the last check result for the next note (with the failure's output tail)."""
    last = (task.get("state") or {}).get("last_check")
    if not last:
        return "not run yet."
    if last["status"] == PASSED:
        return "passed."
    if last["status"] == FAILED:
        line = f"failed (exit code {last.get('exit_code')})."
        output = str(last.get("output") or "")[-CHECK_OUTPUT_CHARS:]
        return line + (f" Output:\n```\n{output}\n```" if output else "")
    return f"not run ({last.get('detail') or 'unknown reason'})."


def progress(task: dict) -> dict[str, Any]:
    """The numbers the interface shows (chat command, Activity panel)."""
    state = task.get("state") or {}
    seconds, tokens = budget_of(task)
    check = task["schedule"]["goal"].get("check")
    last = state.get("last_check") or {}
    return {"iteration": int(state.get("iteration") or 0), "used_seconds": round(float(state.get("used_seconds") or 0), 1),
            "budget_seconds": seconds, "used_tokens": int(state.get("used_tokens") or 0), "budget_tokens": tokens,
            "check": describe_check(check) if check else "", "verified": bool(check),
            "last_check": last.get("status") or "", "last_check_detail": str(last.get("detail") or "")[:300],
            "outcome": state.get("outcome") or ""}


def describe_goal(schedule: dict) -> str:
    """English description (the interface shows it as the task's schedule)."""
    check = (schedule.get("goal") or {}).get("check")
    return f"goal until: {describe_check(check) if check else schedule.get('until') or loops.DEFAULT_CONDITION}"


def _status_text(task: dict, head: str) -> str:
    """The stored last outcome: what happened + the progress numbers (English, shown as it is)."""
    state = task.get("state") or {}
    last = (state.get("last_check") or {}).get("status")
    return f"{head}; iteration {int(state.get('iteration') or 0)}, {budget_text(task)}" + (f", check {last}" if last else "")


# --------------------------------------------------------------------------- #
# Creation and commands
# --------------------------------------------------------------------------- #

def of_conversation(services: Scheduling, user_id: str | None, conversation_id: str) -> list[dict[str, Any]]:
    """The user's goals of a chat, the active ones first (then the latest)."""
    goals = [task for task in loops.of_conversation(services, user_id, conversation_id) if is_goal(task)]
    return sorted(goals, key=lambda task: (task["enabled"], task.get("last_run_at") or task["created_at"] or ""),
                  reverse=True)


def active(services: Scheduling, user_id, conversation_id) -> dict | None:
    return next((task for task in of_conversation(services, user_id, conversation_id) if task["enabled"]), None)


def create(services: Scheduling, user_id: str | None, conversation_id: str, objective: str, until: str, seconds: int | None,
           tokens: int | None, restricted: bool) -> dict[str, Any]:
    """A new goal in the chat (its first iteration at the next scheduler tick); one active goal per chat."""
    settings = services.settings.loops
    objective = " ".join(str(objective or "").split())[:loops.MAX_PROMPT_CHARS]
    if not objective:
        raise LoopError(msg("Write the objective: /goal <objective> [budget] [until <check>]"))
    if active(services, user_id, conversation_id):
        raise LoopError(msg("A goal is already active in this chat: /goal stop or /goal pause it first"))
    check = parse_check(until)
    if check and restricted:
        raise LoopError(msg("A goal of a network user cannot run checks on the computer: describe the condition in words"))
    if (seconds is not None and int(seconds) <= 0) or (tokens is not None and int(tokens) <= 0):
        raise LoopError(msg("The budget must be positive"))
    maximum = max(1, int(float(settings.goal_max_minutes or 1) * 60))
    budget_seconds = min(maximum, int(seconds) if seconds else int(float(settings.goal_default_minutes or 1) * 60))
    schedule = {"every_seconds": None, "until": until or "", "max_iterations": max(1, int(settings.max_iterations or 1)),
                "deadline": "",                     # the time limit of a goal is its work budget (pauses are free)
                "goal": {"budget_seconds": budget_seconds, "budget_tokens": int(tokens or 0), "check": check}}
    title = f"Goal: {objective[:60]}"
    return services.scheduler.tasks.create(user_id, title, KIND, objective, "loop", schedule, allow_loop=True,
                                           conversation_id=conversation_id)


def pause(services: Scheduling, runner, user_id, conversation_id, final: bool = False) -> dict | None:
    """Pauses (or, final, stops) the chat's active goal; a running iteration's turn is stopped too."""
    task = active(services, user_id, conversation_id)
    if task is None:
        return None
    state = {**(task.get("state") or {}), "outcome": STOPPED if final else PAUSED}
    services.scheduler.tasks.reschedule(task["id"], None, _status_text(
        {**task, "state": state}, "stopped by the user" if final else "paused by the user"), state, user=True)
    if task["id"] in services.scheduler.running and runner is not None:
        runner.stop(conversation_id)                   # the iteration in progress ends like a Stop in the chat
    return services.scheduler.tasks.get(task["id"])


def resume(services: Scheduling, user_id, conversation_id, seconds: int | None = None, tokens: int | None = None) -> dict:
    """Takes back the latest paused goal of the chat (not a reached or stopped one), adding the given budget."""
    if active(services, user_id, conversation_id):
        raise LoopError(msg("A goal is already active in this chat"))
    candidates = [task for task in of_conversation(services, user_id, conversation_id)
                  if (task.get("state") or {}).get("outcome") not in (ACHIEVED, STOPPED)]
    if not candidates:
        raise LoopError(msg("No paused goal in this chat"))
    task = max(candidates, key=lambda item: item.get("last_run_at") or item["created_at"] or "")
    state = dict(task.get("state") or {})
    if seconds:
        state["extra_seconds"] = int(state.get("extra_seconds") or 0) + int(seconds)
    if tokens and task["schedule"]["goal"]["budget_tokens"]:
        state["extra_tokens"] = int(state.get("extra_tokens") or 0) + int(tokens)
    if exhausted({**task, "state": state}):
        raise LoopError(msg("The goal used up its budget: add some, e.g. /goal resume 30m or /goal resume 20k tokens"))
    if state.get("outcome") == LIMIT:              # paused at its iteration limit: a new round of iterations, never
        state["extra_iterations"] = int(state.get("extra_iterations") or 0) + \
            int(task["schedule"].get("max_iterations") or 1)          # re-paused at once (review 2026-10-29)
    state["outcome"] = ""
    services.scheduler.tasks.reschedule(task["id"], datetime.now().astimezone() + timedelta(seconds=FIRST_RUN_SECONDS),
                                        _status_text({**task, "state": state}, "resumed by the user"), state,
                                        user=True)
    return services.scheduler.tasks.get(task["id"])


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #

# Test seams (None = the real sandbox): async (command, root, timeout_s) -> (exit code, output, reason)
command_runner = None


async def run_tests_check(target: str, context, timeout_s: float) -> dict[str, Any]:
    """
    The project's tests through the run_tests tool (its sandbox and framework detection), by the one path of the calls
    from outside a turn (engine/agents/loop/invoke.py: strict arguments, path rules, an audit row "scheduler").
    """
    from engine.agents.loop.invoke import ORIGIN_SCHEDULER, invoke_tool
    from engine.tools.code.tests import RUN_TESTS_TOOL, RunTestsTool

    result = await invoke_tool(context.services, context, RUN_TESTS_TOOL, {"target": target} if target else {},
                               ORIGIN_SCHEDULER, tool=RunTestsTool())
    record = getattr(result, "test_record", None)
    output = str(result.output or "")
    if record is None:                       # nothing ran (no tests found, folder missing...): never "passed"
        return {"status": NOT_RUN, "exit_code": None, "detail": output[:300], "output": ""}
    if getattr(record, "timed_out", False):
        return {"status": NOT_RUN, "exit_code": record.exit_code, "detail": "the tests did not finish in time",
                "output": output[-CHECK_OUTPUT_CHARS:]}
    return {"status": PASSED if result.ok else FAILED, "exit_code": record.exit_code, "detail": "",
            "output": output[-CHECK_OUTPUT_CHARS:]}


async def run_check(services: ToolTurn, conversation: dict, user_id: str | None, restricted: bool,
                    check: dict) -> dict[str, Any]:
    """One verification of the goal's condition: {"status": passed | failed | not_run, "exit_code", "detail", "output"}."""
    from engine.agents.recipes.runner import check_context, run_command

    context = check_context(services, conversation, user_id, restricted)
    if restricted or not context.computer_access:
        return {"status": NOT_RUN, "exit_code": None, "output": "",
                "detail": "the check needs access to the computer"}
    timeout = float(services.settings.loops.goal_check_timeout_seconds or 60)
    try:
        if check["type"] == "tests":
            return await run_tests_check(check.get("target") or "", context, timeout)
        if check["type"] == "command":
            result = await run_command(check["command"], context, timeout, command_runner)
            return {"status": result["status"], "exit_code": result["exit_code"], "output": result["output"],
                    "detail": str(result["detail"] or "")}
        from engine.coding.workspace.paths import resolve_code_path
        found = resolve_code_path(check["path"], context).exists()
        return {"status": PASSED if found else FAILED, "exit_code": 0 if found else 1, "output": "",
                "detail": "" if found else f"{check['path']} does not exist"}
    except Exception as exc:                           # a broken check is "not verified", never a crash or a pass
        logger.warning("Goal check failed to run: %s", exc)
        return {"status": NOT_RUN, "exit_code": None, "output": "", "detail": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- #
# One iteration
# --------------------------------------------------------------------------- #

def _finish(scheduler: "SchedulerService", task: dict, state: dict, outcome: str, head: str, template: str,
            **params) -> None:
    """The goal ends or pauses by itself: stored outcome + a notification with the iterations and the budget used."""
    state["outcome"] = outcome
    final = {**task, "state": state}
    scheduler.tasks.reschedule(task["id"], None, _status_text(final, head), state, revision=task.get("revision"))
    body = msg(template, count=int(state.get("iteration") or 0), budget=budget_text(final), **params)
    scheduler.tasks.notify(task["user_id"], msg("🎯 {title}", title=task["title"]), body, task["conversation_id"])


def _note(services: SettingsView, task: dict, iteration: int, maximum: int) -> str:
    check = task["schedule"]["goal"].get("check")
    stop = (STOP_VERIFIED.format(check=describe_check(check), last=check_line(task)) if check else
            STOP_FREE.format(until=task["schedule"].get("until") or loops.DEFAULT_CONDITION))
    return GOAL_NOTE.format(iteration=iteration, maximum=maximum, stop=stop, budget=budget_text(task))


async def run_iteration(scheduler: "SchedulerService", task: dict, running: "RunningJob") -> None:
    """One due iteration of a goal (see the module docstring). Never raises: an error pauses the goal."""
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.assistant.scheduler.run_outcome import doubt, doubt_note

    services, runner, store = scheduler._services, scheduler._runner, scheduler.tasks
    state = dict(task.get("state") or {})
    schedule = task["schedule"]
    conversation_id = task["conversation_id"]
    started = None                                         # when this iteration's turn began
    try:
        conversation = services.conversations.get_conversation(conversation_id) if conversation_id else None
        if not conversation or runner is None:
            _finish(scheduler, task, state, STOPPED, "chat not found", mark("Goal stopped: its chat no longer exists"))
            return
        iteration = int(state.get("iteration") or 0)
        maximum = int(schedule.get("max_iterations") or 1) + int(state.get("extra_iterations") or 0)
        if iteration >= maximum:
            _finish(scheduler, task, state, LIMIT, "iteration limit",
                    mark("Goal paused after {count} iterations without reaching it (budget used: {budget})"))
            return
        if exhausted({**task, "state": state}):
            _finish(scheduler, task, state, BUDGET, "budget exhausted",
                    mark("Goal paused after {count} iterations: its budget is used up ({budget}); "
                         "/goal resume <budget> adds more"))
            return
        if runner.is_busy(conversation_id):                # never interrupts the user's own turn
            store.reschedule(task["id"], datetime.now().astimezone() + timedelta(seconds=loops.BUSY_RETRY_SECONDS),
                             "waiting: the chat is busy", state, revision=task.get("revision"))
            return
        restricted = scheduler._is_restricted(task)
        note = _note(services, {**task, "state": state}, iteration + 1, maximum)
        user = services.users.get(task["user_id"]) if task["user_id"] else None
        request = ChatTurnRequest(
            conversation_id=conversation_id, message=note + doubt_note(state) + task["prompt"], user_id=task["user_id"],
            user_display_name=user["display_name"] if user else None,
            computer_access=not restricted, restricted=restricted,
            autonomous=True,                                   # unattended: nobody answers a question or a dialog
        )
        running.detail = f"{iteration + 1}/{maximum}"
        running.tokens = 0
        started = time.monotonic()
        request = cut_runs.request(scheduler, task, request)
        answer = await scheduler._consume(runner.stream_turn(request), task, running)
        written = running.tokens or (len(answer) + 3) // 4     # no activity events: a rough estimate from the text
        state.update(iteration=iteration + 1, used_tokens=int(state.get("used_tokens") or 0) + int(written))
        verdict = loops.parse_verdict(answer)
        state["last_verdict"] = "done" if verdict["done"] else "continue"
        latest = store.get(task["id"])
        if latest is None or not latest["enabled"]:            # paused or stopped during the iteration
            state["used_seconds"] = float(state.get("used_seconds") or 0) + time.monotonic() - started
            if latest is not None:
                store.set_state(task["id"], {**state, "outcome": (latest.get("state") or {}).get("outcome") or PAUSED})
            return
        check = schedule["goal"].get("check")
        doubted = doubt(running.outcome, state, verdict["done"] and not check)     # a check decides by itself
        if check:
            running.detail = f"{iteration + 1}/{maximum}: check"
            state["last_check"] = await run_check(services, conversation, task["user_id"], restricted, check)
        state["used_seconds"] = float(state.get("used_seconds") or 0) + time.monotonic() - started
        if check and state["last_check"]["status"] == PASSED:
            _finish(scheduler, task, state, ACHIEVED, "goal reached (verified)",
                    mark("Goal reached: {check} (verified after iteration {count}; budget used: {budget})"),
                    check=describe_check(check))
            return
        if check and state["last_check"]["status"] == NOT_RUN:
            _finish(scheduler, task, state, NOT_VERIFIED, "not verified: the check could not run",
                    mark("Goal paused: its check could not run ({detail}); iterations: {count}, budget used: {budget}"),
                    detail=state["last_check"].get("detail") or "?")
            return
        if not check and verdict["done"] and not doubted:
            _finish(scheduler, task, state, ACHIEVED, "goal reached (the assistant's word)",
                    mark("Goal reached according to the assistant (iteration {count}; budget used: {budget})"))
            return
        if exhausted({**task, "state": state}):
            _finish(scheduler, task, state, BUDGET, "budget exhausted",
                    mark("Goal paused after {count} iterations: its budget is used up ({budget}); "
                         "/goal resume <budget> adds more"))
            return
        seconds = loops.clamp_seconds(services, verdict["seconds"] or loops.floor_seconds(services, restricted),
                                      restricted)
        state["last_seconds"] = seconds
        store.reschedule(task["id"], datetime.now().astimezone() + timedelta(seconds=seconds),
                         _status_text({**task, "state": state}, f"next in {seconds} s"), state,
                         revision=task.get("revision"))
    except Exception as exc:                                    # an error pauses the goal: never a tight retry
        spent = {} if started is None else {
            "iteration": int((task.get("state") or {}).get("iteration") or 0) + 1,
            "used_tokens": int((task.get("state") or {}).get("used_tokens") or 0) + int(running.tokens or 0),
            "used_seconds": float((task.get("state") or {}).get("used_seconds") or 0) + time.monotonic() - started}
        if loops.user_decided(store, task, spent):
            return
        logger.exception("Goal iteration failed: %s", task.get("title"))
        _finish(scheduler, task, state, PAUSED, f"error: {exc}", mark("Goal paused by an error: {error}"), error=str(exc))
