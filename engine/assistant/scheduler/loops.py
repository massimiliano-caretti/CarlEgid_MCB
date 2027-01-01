"""
Loops: a prompt repeated in a chat until a condition holds ("/loop 2m check the build until it passes").

Built on the scheduled tasks (task_store.py, scheduler_service.py): a loop is a task of kind "loop" with schedule type
"loop", created only by the loop route (never by the model's schedule_task tool, never by the generic task route):

  schedule  {"every_seconds": N | None, "until": "<condition>", "max_iterations", "deadline"}
            every_seconds None = self-paced: the assistant chooses each wait
  state     {"iteration", "last_seconds", "last_verdict"}
  conversation_id   the chat the loop was started from: every iteration is a turn THERE, visible like any turn

An iteration (run_iteration, called by the scheduler when the loop is due) is an unattended turn in that chat: the
prompt after a short note with the iteration number, the stop condition and how to close the answer:

    LOOP: DONE                 the condition holds: the loop ends
    LOOP: NEXT 90s | 5m | 1h   self-paced loops: the wait before the next iteration

Permission requests are denied as in every scheduled task (the user may be away; read-only and "auto" tools run).
The wait is clamped between the floor and loops.max_interval_seconds. Floors: the owner's loops
loops.min_interval_seconds (default 60 s, below the 5-minute minimum of the scheduled tasks: local checks; never below
the scheduler tick), a network user's loops loops.network_min_interval_seconds (default 300 s).

The loop ends when the condition holds, after loops.max_iterations iterations or loops.max_hours hours, when the chat
no longer exists, on an error, or when the user stops it ("/loop stop" in the chat, POST /api/loops/stop, pause or
delete in the Activity panel). A stop during an iteration also stops that turn. A chat busy with another turn is not
interrupted: the iteration waits for the next free moment (not counted). A loop never deletes anything by itself:
stopped loops stay in the Activity panel (paused) until the user deletes them.

A loop whose schedule has a "goal" part is a goal (/goal, engine/assistant/scheduler/goals.py): a budget, pause / resume and
a stop condition verified by a check; its iterations are run by goals.run_iteration.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from engine.assistant.scheduler import cut_runs
from engine.core.i18n import msg
from engine.core.service_views import Scheduling, SettingsView

if TYPE_CHECKING:
    from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService

logger = logging.getLogger(__name__)

KIND = "loop"
TICK_FLOOR_SECONDS = 30                    # the scheduler checks the due tasks every 30 s (scheduler_service.TICK_SECONDS)
BUSY_RETRY_SECONDS = 30
MAX_PROMPT_CHARS = 4000
MAX_CONDITION_CHARS = 500
LOOP_NOTE = (
    "[Loop iteration {iteration} of at most {maximum}, run automatically in this chat: the user may be away, actions "
    "that require permission will be denied. Stop condition: {until}. Do the task, then end your answer with ONE "
    "line: `LOOP: DONE` when the stop condition holds{pace}]\n\n"
)
PACE_FIXED = ", otherwise `LOOP: CONTINUE` (the next check comes in {seconds} s)."
PACE_SELF = (", otherwise `LOOP: NEXT <wait>` with the wait you choose before the next check (e.g. `LOOP: NEXT 90s`, "
             "`LOOP: NEXT 10m`, between {low} and {high}): short when something is about to change, long otherwise.")
DEFAULT_CONDITION = "the task is complete"
_VERDICT = re.compile(r"LOOP:\s*(DONE|CONTINUE|NEXT\s+(\d+(?:\.\d+)?)\s*([a-z]*))", re.I)
_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hours?)?$", re.I)
_UNTIL = re.compile(r"(?:^|\s+)(?:until|finché|finche|fino a quando)\s+", re.I)


class LoopError(ValueError):
    """A loop that cannot be created; the message (msg()) reaches the user."""


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def parse_duration(text: str) -> int | None:
    """'90', '90s', '2m', '1.5h' -> seconds (None when it is not a duration)."""
    match = _DURATION.match((text or "").strip())
    if not match:
        return None
    value, unit = float(match.group(1)), (match.group(2) or "s").lower()
    factor = 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1
    return int(round(value * factor))


def parse_command(text: str) -> dict[str, Any]:
    """
    The text after "/loop": "[interval] prompt [until condition]", "stop" or "" (status).
    -> {"action": "status" | "stop" | "start", "every_seconds", "prompt", "until"}
    """
    text = " ".join((text or "").split())
    if not text or text.lower() in ("status", "list"):
        return {"action": "status"}
    if text.lower() in ("stop", "off", "cancel", "ferma"):
        return {"action": "stop"}
    every = None
    first, _, rest = text.partition(" ")
    seconds = parse_duration(first)
    if seconds is not None and rest:
        every, text = seconds, rest
    parts = _UNTIL.split(text)
    until = ""
    if len(parts) > 1:
        until = parts[-1].strip()
        text = " until ".join(parts[:-1]).strip()          # only the LAST "until" separates the condition
    if not text:
        raise LoopError(msg("Write what to repeat: /loop [interval] prompt [until condition]"))
    return {"action": "start", "every_seconds": every, "prompt": text[:MAX_PROMPT_CHARS],
            "until": until[:MAX_CONDITION_CHARS]}


def parse_verdict(answer: str) -> dict[str, Any]:
    """The loop line of an answer (the last one wins): {"done": bool, "seconds": int | None}."""
    done, seconds = False, None
    for match in _VERDICT.finditer(answer or ""):
        word = match.group(1).upper()
        done, seconds = word == "DONE", None
        if word.startswith("NEXT"):
            seconds = parse_duration(f"{match.group(2)}{match.group(3) or 's'}")
    return {"done": done, "seconds": seconds}


# --------------------------------------------------------------------------- #
# Limits and description
# --------------------------------------------------------------------------- #

def _settings(services: SettingsView):
    return services.settings.loops


def floor_seconds(services: SettingsView, restricted: bool) -> int:
    loops = _settings(services)
    floor = loops.network_min_interval_seconds if restricted else loops.min_interval_seconds
    return max(TICK_FLOOR_SECONDS, int(floor or 0))


def clamp_seconds(services: SettingsView, seconds: int | None, restricted: bool) -> int:
    loops = _settings(services)
    low = floor_seconds(services, restricted)
    high = max(low, int(loops.max_interval_seconds or low))
    chosen = int(seconds) if seconds else int(loops.default_interval_seconds or low)
    return min(high, max(low, chosen))


def validate_loop_schedule(schedule: dict) -> dict:
    """Shape of a loop schedule (the floors were applied by create(), which knows the user)."""
    every = schedule.get("every_seconds")
    deadline = str(schedule.get("deadline") or "")
    shaped = {"every_seconds": int(every) if every else None,
              "until": str(schedule.get("until") or "")[:MAX_CONDITION_CHARS],
              "max_iterations": max(1, int(schedule.get("max_iterations") or 1)),
              "deadline": deadline}
    if isinstance(schedule.get("goal"), dict):          # a goal (engine/assistant/scheduler/goals.py): budget and check
        from engine.assistant.scheduler.goals import validate_goal
        shaped["goal"] = validate_goal(schedule["goal"])
    return shaped


def describe_loop(schedule: dict) -> str:
    """English description (the interface shows it as the task's schedule)."""
    if isinstance(schedule.get("goal"), dict):
        from engine.assistant.scheduler.goals import describe_goal
        return describe_goal(schedule)
    pace = f"every {schedule['every_seconds']} s" if schedule.get("every_seconds") else "self-paced"
    until = schedule.get("until") or DEFAULT_CONDITION
    return f"loop {pace} until: {until}"


def _human(seconds: int) -> str:
    return f"{seconds // 60} min" if seconds >= 120 and seconds % 60 == 0 else f"{seconds} s"


# --------------------------------------------------------------------------- #
# Creation, listing, stop
# --------------------------------------------------------------------------- #

def create(services: Scheduling, user_id: str | None, conversation_id: str, prompt: str, until: str,
           every_seconds: int | None, restricted: bool) -> dict[str, Any]:
    """A new loop in the chat (its first iteration at the next scheduler tick)."""
    loops = _settings(services)
    prompt = " ".join(str(prompt or "").split())[:MAX_PROMPT_CHARS]
    if not prompt:
        raise LoopError(msg("Write what to repeat: /loop [interval] prompt [until condition]"))
    if every_seconds is not None:
        floor = floor_seconds(services, restricted)
        if int(every_seconds) < floor:
            raise LoopError(msg("Minimum loop interval: {seconds} s", seconds=floor))
        every_seconds = min(int(every_seconds), max(floor, int(loops.max_interval_seconds or floor)))
    deadline = datetime.now().astimezone() + timedelta(hours=float(loops.max_hours or 24))
    schedule = {"every_seconds": every_seconds, "until": until or "",
                "max_iterations": max(1, int(loops.max_iterations or 1)), "deadline": deadline.isoformat()}
    title = f"Loop: {prompt[:60]}"
    return services.scheduler.tasks.create(user_id, title, KIND, prompt, "loop", schedule, allow_loop=True,
                                           conversation_id=conversation_id)


def of_conversation(services: Scheduling, user_id: str | None, conversation_id: str) -> list[dict[str, Any]]:
    """The user's loops of a chat, the active ones first."""
    return [task for task in services.scheduler.tasks.list(user_id)
            if task["kind"] == KIND and task["conversation_id"] == conversation_id]


def public(task: dict) -> dict[str, Any]:
    state = task.get("state") or {}
    schedule = task.get("schedule") or {}
    return {"id": task["id"], "prompt": task["prompt"], "until": schedule.get("until") or "",
            "every_seconds": schedule.get("every_seconds"), "max_iterations": schedule.get("max_iterations"),
            "iteration": int(state.get("iteration") or 0), "active": bool(task["enabled"]),
            "next_run_at": task["next_run_at"], "last_status": task["last_status"],
            "conversation_id": task["conversation_id"], **_goal_fields(task)}


def _goal_fields(task: dict) -> dict[str, Any]:
    """The progress of a goal (engine/assistant/scheduler/goals.py); nothing for a plain loop."""
    if not isinstance((task.get("schedule") or {}).get("goal"), dict):
        return {}
    from engine.assistant.scheduler.goals import progress
    return {"goal": progress(task)}


def stop(services: Scheduling, runner, user_id: str | None, conversation_id: str, task_id: str | None = None) -> int:
    """Stops the user's active loops of a chat (or one of them); a running iteration's turn is stopped too."""
    stopped = 0
    for task in of_conversation(services, user_id, conversation_id):
        if not task["enabled"] or (task_id and task["id"] != task_id):
            continue
        services.scheduler.tasks.reschedule(task["id"], None, "stopped by the user", user=True)
        stopped += 1
        if task["id"] in services.scheduler.running and runner is not None:
            runner.stop(conversation_id)                   # the iteration in progress ends like a Stop in the chat
    return stopped


# --------------------------------------------------------------------------- #
# One iteration
# --------------------------------------------------------------------------- #

def _finish(scheduler: "SchedulerService", task: dict, state: dict, status: str, body) -> None:
    scheduler.tasks.reschedule(task["id"], None, status, state, revision=task.get("revision"))
    scheduler.tasks.notify(task["user_id"], msg("🔁 {title}", title=task["title"]), body, task["conversation_id"])


def user_decided(store, task: dict, spent: dict) -> bool:
    """
    True when the user stopped, paused, resumed, edited or deleted the task while its iteration ran: an iteration that
    then ends without an answer is his decision, not an error. His stored state stays; `spent` (the counters of the
    cut iteration) is added to it, except after an edit, which starts the counters again.
    """
    latest = store.get(task["id"])
    if latest is None:
        return True
    if latest["enabled"] and latest["revision"] == task.get("revision", latest["revision"]):
        return False
    if latest.get("state") and spent:
        store.set_state(task["id"], {**latest["state"], **spent})
    return True


def _expired(schedule: dict) -> bool:
    try:
        return bool(schedule.get("deadline")) and datetime.fromisoformat(schedule["deadline"]) <= datetime.now().astimezone()
    except ValueError:
        return True


async def run_iteration(scheduler: "SchedulerService", task: dict, running: "RunningJob") -> None:
    """One due iteration of a loop (see the module docstring). Never raises: an error ends the loop."""
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.assistant.scheduler.run_outcome import doubt, doubt_note

    if isinstance(task["schedule"].get("goal"), dict):       # a goal: budget and verified stop (goals.py)
        from engine.assistant.scheduler import goals
        await goals.run_iteration(scheduler, task, running)
        return
    services, runner, store = scheduler._services, scheduler._runner, scheduler.tasks
    state = dict(task.get("state") or {})
    schedule = task["schedule"]
    conversation_id = task["conversation_id"]
    spent: dict = {}                                       # what a cut iteration still counts (user_decided)
    try:
        conversation = services.conversations.get_conversation(conversation_id) if conversation_id else None
        if not conversation or runner is None:
            _finish(scheduler, task, state, "chat not found", msg("Loop stopped: its chat no longer exists"))
            return
        iteration = int(state.get("iteration") or 0)
        maximum = int(schedule.get("max_iterations") or 1)
        if iteration >= maximum:
            _finish(scheduler, task, state, "iteration limit",
                    msg("Loop stopped after {count} iterations without meeting its condition", count=iteration))
            return
        if _expired(schedule):
            _finish(scheduler, task, state, "time limit",
                    msg("Loop stopped: time limit reached after {count} iterations", count=iteration))
            return
        if runner.is_busy(conversation_id):                # never interrupts the user's own turn
            store.reschedule(task["id"], datetime.now().astimezone() + timedelta(seconds=BUSY_RETRY_SECONDS),
                             "waiting: the chat is busy", state, revision=task.get("revision"))
            return
        restricted = scheduler._is_restricted(task)
        every = schedule.get("every_seconds")
        low = floor_seconds(services, restricted)
        high = max(low, int(_settings(services).max_interval_seconds or low))
        pace = PACE_FIXED.format(seconds=every) if every else PACE_SELF.format(low=_human(low), high=_human(high))
        note = LOOP_NOTE.format(iteration=iteration + 1, maximum=maximum,
                                until=schedule.get("until") or DEFAULT_CONDITION, pace=pace)
        user = services.users.get(task["user_id"]) if task["user_id"] else None
        request = ChatTurnRequest(
            conversation_id=conversation_id, message=note + doubt_note(state) + task["prompt"], user_id=task["user_id"],
            user_display_name=user["display_name"] if user else None,
            computer_access=not restricted, restricted=restricted,
            autonomous=True,                                   # unattended: nobody answers a question or a dialog
        )
        running.detail = f"{iteration + 1}/{maximum}"
        spent["iteration"] = iteration + 1
        request = cut_runs.request(scheduler, task, request)
        answer = await scheduler._consume(runner.stream_turn(request), task, running)
        verdict = parse_verdict(answer)
        state.update(iteration=iteration + 1, last_verdict="done" if verdict["done"] else "continue")
        doubted = doubt(running.outcome, state, verdict["done"])
        latest = store.get(task["id"])
        if latest is None or not latest["enabled"]:
            if latest is not None:                             # stopped during the iteration: keep the count
                store.set_state(task["id"], state)
            return
        if verdict["done"] and not doubted:
            _finish(scheduler, task, state, "condition met",
                    msg("Loop finished: the condition holds (iteration {count})", count=iteration + 1))
            return
        seconds = clamp_seconds(services, every or verdict["seconds"], restricted)
        state["last_seconds"] = seconds
        store.reschedule(task["id"], datetime.now().astimezone() + timedelta(seconds=seconds),
                         f"iteration {iteration + 1}: next in {seconds} s", state, revision=task.get("revision"))
    except Exception as exc:                                    # an error ends the loop: never a tight retry
        if user_decided(store, task, spent):
            return
        logger.exception("Loop iteration failed: %s", task.get("title"))
        _finish(scheduler, task, state, f"error: {exc}", msg("Loop stopped by an error: {error}", error=str(exc)))
