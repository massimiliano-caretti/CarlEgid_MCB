"""
DESK-11: the streaming desktop planner inside the chat turn. Behind desktop_agent.streaming_planner (off by default)
AND desktop_agent.enabled: off, nothing of it is imported (engine/agents/loop/model_call.py and progress.py look at the
two switches first) and every turn is byte-identical. Never imported at start-up.

  where      the main agent's streamed reply (model_call.py), in a chat with the Desktop chip on, the owner's own
             interactive turn only (chat_desktop.requester_origin: never an automation, a delegated agent, an MCP
             client, a channel or a network user: their ```desk lines stay text, nothing runs)
  how        Relay.feed() gets every streamed piece of text; plan_steps.LineReader hands over the complete lines of
             the reply's ```desk block, plan_run.Runner runs each one through plan_desktop.DesktopDriver while the
             model writes the next (the first may run before the reply ends); the stream's end waits for the last
  stop       the desktop's priority stop (the chat's Stop, Escape twice, the chip, the watchdog) ends the plan and the
             model's stream at once (Relay.stopped: model_call.py stops reading); a cancelled turn aborts the worker
  re-plan    at the end of the reply, turn_end() gives the model the plan's checked result as a note (never a chat
             message) and the loop goes on: a re-plan, or the answer to the owner. TurnPlan bounds it
             (desktop_agent.plan_attempts plans, desktop_agent.plan_seconds from the first); a plan written while an
             earlier result is unread, or past the bounds, is not run. A desktop request (desk_turn.py) whose first
             plan did all its steps and went through is answered from the steps: no model call after the block
  turn note  TURN_NOTE, one paragraph in a chip-on chat's turn note (context.py), only with the switch on
"""

from __future__ import annotations

import logging
from typing import Any

from engine.tools.desktop.plan_run import LIMIT, PlanRun, Runner, StepError, TurnPlan, report
from engine.tools.desktop.plan_steps import LineReader

logger = logging.getLogger(__name__)

TURN_NOTE = ("Desktop plan: to act, write ONE ```desk block, one step per line; each line runs as soon as it is "
             "written: click \"Label\" | click X Y | type \"text\" [into \"Label\"] | key ctrl+s | open URL | "
             "wait \"Label\" | expect \"Label\" [= \"text\"] | done. Add -> \"text\" for the change a step should "
             "show. End with expect lines and done: CarlEgid checks them. Write nothing after the block.")
MAX_NOTES_EXTRA = 2                         # result notes beyond plan_attempts: then the turn ends as it is
DRIVER: Any = None                          # tests / bench: a factory(context) -> driver (None = plan_desktop's)


def switched_on(settings) -> bool:
    section = getattr(settings, "desktop_agent", None)
    return getattr(section, "enabled", False) is True and getattr(section, "streaming_planner", False) is True


def owner_request(request) -> bool:
    """The owner's own interactive turn typed in this computer's CarlEgid window: never a network user, another
    host, an automation, a scheduled or woken turn, a channel, a custom or delegated agent, an MCP client's servers, a
    VS Code client, a plan-mode or read-only turn (their ```desk lines stay text)."""
    get = lambda name, default=None: getattr(request, name, default)   # noqa: E731
    return not (get("restricted") or get("remote") or not get("computer_access", True) or get("autonomous")
                or get("channel") or get("fixed_tools") is not None or get("callback") or get("chat_message")
                or get("background_task") or get("mcp_servers") or get("agent") or get("agent_definition") is not None
                or get("client") or get("plan_mode") or get("permission_mode") == "plan" or get("read_only"))


class _Closed:
    """No plan may run now (the bounds, an unread result): every line is recorded "not run"."""

    def __init__(self, reason: str):
        self.reason = reason

    async def start(self) -> None:
        raise StepError(self.reason, LIMIT)

    def stopped(self) -> bool:
        return False

    def journal(self, kind: str, **fields) -> None:
        logger.info("Desktop plan not run: %s", self.reason)


class Relay:
    """One streamed reply of the model: its ```desk block, run as it is written."""

    def __init__(self, context, turn: TurnPlan, overlap: bool = True):
        self.context, self.turn, self.overlap = context, turn, overlap
        self.reader = LineReader()
        self.runner: Runner | None = None

    @property
    def stopped(self) -> bool:
        """The desktop was stopped while the model writes: the model's stream ends now."""
        runner = self.runner
        return runner is not None and (runner.run.halt == "stopped" or runner.driver.stopped())

    def feed(self, text: str) -> None:
        try:
            lines = self.reader.feed(text)
            if self.reader.opened and self.runner is None:
                self._open()
            for line in lines:
                self.runner.line(line)
        except Exception as exc:                           # the planner never breaks the reply
            logger.warning("Desktop plan: a streamed piece was not read: %s", exc)

    def _open(self) -> None:
        turn = self.turn
        why = turn.over()
        if not why and turn.unreported() is not None:
            why = "the previous plan's result has not been read yet"
        run: PlanRun = turn.new_run()
        if why:
            driver: Any = _Closed(why)
        elif DRIVER is not None:
            driver = DRIVER(self.context)
        else:
            from engine.tools.desktop.plan_desktop import DesktopDriver

            driver = DesktopDriver(self.context)
        self.runner = Runner(driver, turn, run, overlap=self.overlap)
        self.runner.start()

    async def finish(self, complete: bool = True) -> PlanRun | None:
        """The reply ended: its last line counts when it was not cut; every step written runs (or is not run)."""
        if self.runner is None:
            return None
        if self.runner.run.stream_end_at is None:
            for line in self.reader.end(complete):
                self.runner.line(line)
            self.runner.end_stream()
        return await self.runner.finish()

    def abort(self, reason: str) -> None:
        if self.runner is not None:
            if self.runner.run.stream_end_at is None:
                self.runner.end_stream()
            self.runner.abort(reason)


def relay_for(loop) -> Relay | None:
    """The relay of the loop's next streamed reply (None: not this chat, not this turn, not this requester)."""
    context = getattr(loop, "_ctx", None)
    settings = getattr(getattr(loop, "_services", None), "settings", None)
    if context is None or not switched_on(settings) or int(getattr(context, "delegation_depth", 0) or 0) > 0 \
            or getattr(loop, "desk_owner_turn", False) is not True:
        return None
    from engine.tools.desktop import chat_desktop, chat_store
    from engine.tools.desktop import session as desk

    chat_store.bind(settings)
    if not chat_store.on(getattr(context, "conversation_id", "") or ""):
        return None
    if chat_desktop.requester_origin(context) != desk.LOCAL_OWNER:
        return None
    turn = loop.__dict__.get("_desk_plan")
    if turn is None:
        section = settings.desktop_agent
        turn = TurnPlan(max_attempts=max(1, int(getattr(section, "plan_attempts", 3) or 3)),
                        seconds=float(getattr(section, "plan_seconds", 180) or 180))
        loop._desk_plan = turn
    return Relay(context, turn)


async def turn_end(loop) -> bool:
    """At the end of a reply: the plan's checked result as a note, and the loop goes on (True); False: nothing to say."""
    turn: TurnPlan | None = loop.__dict__.get("_desk_plan")
    run = turn.unreported() if turn is not None else None
    if run is None:
        return False
    run.reported = True
    desk = getattr(loop, "desk_turn", None)
    if desk is not None and desk.closes(run):          # a desktop request's steps all went through: no model call
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("desktop_plan", f"plan {run.attempt}: {run.end} ({len(run.results)} steps), the answer "
                        "written from the steps", problem=False)
        return False
    if turn.notes >= turn.max_attempts + MAX_NOTES_EXTRA:
        for other in turn.runs:
            other.reported = True
        return False
    turn.notes += 1
    loop.add_note(report(turn, run))
    for block in _app_notes(loop, run):                # DESK-13: dropped at the turn's end (app_context.end_turn)
        loop.add_note(block)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("desktop_plan", f"plan {run.attempt}: {run.end} ({len(run.results)} steps)", problem=False)
    return True


def _app_notes(loop, run: PlanRun) -> list[str]:
    """DESK-13: the instructions and the notes of the programs the plan's steps targeted, once per turn."""
    context = getattr(loop, "_ctx", None)
    settings = getattr(getattr(loop, "_services", None), "settings", None)
    if context is None or not run.apps:
        return []
    from engine.tools.desktop import app_context

    return app_context.blocks_for(context.conversation_id, run.apps, settings)


__all__ = ["Relay", "TURN_NOTE", "owner_request", "relay_for", "switched_on", "turn_end"]
