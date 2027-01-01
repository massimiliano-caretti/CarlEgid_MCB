"""
One instant desktop command (DESK-09) as ONE step of the chat's desktop session: the same session, gate, mode,
per-program card, trusted confirmation, journal and stop switch as the chat model's desktop tools (chat_desktop.py).
Imported only by instant.py, never at start-up.

  type / key / click   chat_desktop.build_plan and chat_desktop._phases of keyboard_type / keyboard_key /
                       mouse_click (the click at the pointer's position now): exactly the model's path
  scroll               the wheel at the pointer (actions.Executor.scroll); its target is the element or the window
                       under the pointer (gated.resolve_pixel), identified again before the input
  open                 an app (actions.Executor.open_app), a folder or a site (open_folder / open_url), as open_path
                       does with the chip on

  guide        nothing is sent: what it would do, and whether it would need the owner's confirmation
  simulation   nothing is sent: the plan and the gate's verdict
  background   only what AT-SPI can do (dictation into a field that takes text, a click on an element with an action);
               the wheel, keys and opening are "not possible in background", never escalated
  direct       acts. The owner's typed command is the ordinary permission of the step ("ask"): no dialog asks again what
               the owner just ordered; a risky step (confirm: close, delete, Enter that submits, a secret...) still gets the
               trusted card, the first step on a program the per-program card (desktop_agent.ask_per_app)
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace

from engine.tools.desktop import chat_desktop
from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop import limits
from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import session as desk
from engine.tools.framework.base import ToolResult

POINTER = None                            # tests: () -> (x, y) of the pointer (None = X11)


@dataclass
class Result:
    status: str                           # a StepRecord status, or busy | desktop_stopped | no_session | stopped |
                                          # private | no_pointer | no_target
    mode: str = ""
    window: str = ""
    verdict: str = ""                     # the gate's verdict (guide: the real step's, simulation: the step's)
    risk: str = ""
    app: str = ""
    action_at: float | None = None        # time.monotonic() when the input began (None: nothing was sent)
    session: object = None


def pointer() -> tuple[int, int] | None:
    if POINTER is not None:
        return POINTER()
    from engine.tools.desktop.actions import _X11

    return _X11().pointer()


def _tool_call(command, where: tuple[int, int] | None) -> tuple[str, dict]:
    if command.kind == "type":
        return "keyboard_type", {"text": command.text}
    if command.kind == "key":
        return "keyboard_key", {"keys": command.keys}
    return "mouse_click", {"x": where[0], "y": where[1], "button": command.button, "double": command.count == 2}


async def _legacy(_confirmed: str) -> ToolResult:       # a tree ref's path: an instant command never names one
    return ToolResult.failure("not used")


def _timed(phases: desk.StepPhases, result: Result) -> desk.StepPhases:
    inner = phases.execute

    async def execute(step):
        result.action_at = time.monotonic()
        return await inner(step)
    phases.execute = execute
    return phases


def _private(target) -> str:
    from engine.tools.desktop import privacy

    return privacy.excluded(target.app, target.window) if target is not None else ""


async def _scroll_plan(command, chat: str, mode: str, where: tuple[int, int]) -> chat_desktop._Plan:
    from engine.tools.desktop import gated

    target, identity = await asyncio.to_thread(gated.resolve_pixel, chat, where[0], where[1])
    real = desktop_gate.DesktopAction(kind="scroll", target=target)
    return chat_desktop._Plan(action=replace(real, kind="point") if mode == desktop_modes.GUIDE else real, real=real,
                              identity=identity, words=f"scroll {command.direction} {command.clicks}", point=where)


def _open_plan(kind: str, value: str, mode: str) -> chat_desktop._Plan:
    role = {"open_url": "web address", "open_folder": "folder", "open_app": "app"}[kind]
    real = desktop_gate.DesktopAction(kind=kind, target=desktop_gate.Target(
        role=role, name=value[:300], app=value[:120] if kind == "open_app" else ""))
    return chat_desktop._Plan(action=replace(real, kind="point") if mode == desktop_modes.GUIDE else real, real=real,
                              words=f"open the {role} {value}")


def _own_phases(command, opened, context, session: desk.DesktopSession, plan: chat_desktop._Plan,
                where: tuple[int, int] | None) -> desk.StepPhases:
    """The phases of a scroll or an open (the model has no tool for them): the shape of chat_desktop._phases."""
    chat, mode = context.conversation_id, session.scope.mode
    tool = "desktop_scroll" if command.kind == "scroll" else "open_path"
    arguments = {"x": where[0], "y": where[1], "direction": command.direction, "clicks": command.clicks} \
        if command.kind == "scroll" else {"target": opened[1]}

    async def observe():
        return desk.Observation(version=session.steps, texts=chat_desktop._screen_texts(chat))

    async def plan_step(_observation):
        return desk.PlannedStep(plan.action, {"via": desktop_modes.VIA_INPUT, **arguments}, plan.words, plan.identity)

    async def execute(_step):
        from engine.tools.desktop import actions

        if command.kind == "scroll":
            executor = chat_desktop._executor(mode, chat_desktop._resolver())
            outcome = await executor.scroll(where[0], where[1], command.direction, command.clicks)
        else:
            executor = actions.Executor(mode=mode, scope_apps=frozenset({desktop_modes.ANY_APP}))
            if chat_desktop.executor_launch is not None:
                executor.launch = chat_desktop.executor_launch
            kind, value = opened
            outcome = await (executor.open_app(value, command.lang) if kind == "open_app"
                             else getattr(executor, kind)(value))
        return desk.Execution(outcome.ok, "; ".join(part for part in (outcome.detail, outcome.consequence) if part))

    async def verify(_step, execution):
        return desk.Verification(execution.ok, execution.detail)

    async def identify(_step):
        if command.kind != "scroll":
            return plan.identity
        from engine.tools.desktop import gated

        return (await asyncio.to_thread(gated.resolve_pixel, chat, where[0], where[1]))[1]

    async def confirm(card):
        return await chat_desktop._ask_owner(tool, arguments, context, card, plan)

    release = None
    if mode == desktop_modes.DIRECT:
        from engine.tools.desktop import stop as desktop_stop

        release = desktop_stop.release_inputs_now
    from engine.tools.desktop.confirm import answerable

    return desk.StepPhases(observe, plan_step, execute, verify, policy="ask",
                           confirm=confirm if answerable(context) else None, identify=identify, release=release,
                           role_models=False)                 # DESK-12: an instant command never asks a model


async def _session(context, result: Result) -> desk.DesktopSession | None:
    try:
        return await chat_desktop.session_for(context)
    except desk.DesktopBusy:
        result.status = "busy"
    except desk.SessionRefused as exc:
        result.status = "desktop_stopped" if "was stopped" in str(exc) else \
            "limit" if limits.MARK in str(exc) else "no_session"
    return None


async def run(command, opened: tuple[str, str] | None, context, goal: str) -> Result:
    """The command as one session step; the Result says what happened (the reply is instant_replies.compose)."""
    result = Result("no_session")
    session = await _session(context, result)
    if session is None:
        return result
    chat, mode = context.conversation_id, session.scope.mode
    result.mode, result.session = mode, session
    session.scope = replace(session.scope, goal=goal[:2000])           # the owner's own words
    where = None
    if command.kind in ("click", "scroll"):
        where = await asyncio.to_thread(pointer)
        if not where:
            result.status = "no_pointer"
            return result
    if command.kind == "open":
        if opened[0] == "open_app" and _private(desktop_gate.Target(app=opened[1])):
            result.status, result.app = "private", opened[1]
            return result
        plan = _open_plan(opened[0], opened[1], mode)
        phases = _own_phases(command, opened, context, session, plan, None)
    elif command.kind == "scroll":
        plan = await _scroll_plan(command, chat, mode, where)
        phases = _own_phases(command, opened, context, session, plan, where)
    else:
        tool, arguments = _tool_call(command, where)
        plan = await asyncio.to_thread(chat_desktop.build_plan, tool, arguments, chat, mode)
        if plan.action is None:
            result.status = "no_target"
            return result
        phases = chat_desktop._phases(tool, arguments, context, session, plan, _legacy)
    target = plan.real.target if plan.real is not None else None
    result.window = getattr(target, "window", "") or ""
    private = _private(target)
    if private:
        result.status, result.app = "private", target.app or target.window
        return result
    try:
        record = await session.run_step(session.owner, _timed(phases, result))
    except desk.SessionEnded as exc:
        result.status = "limit" if limits.MARK in str(exc) else "stopped"     # DESK-13: the chat's limit
        return result
    except desk.SessionRefused:
        result.status = "no_session"
        return result
    result.status = record.status
    decision = record.decision
    result.risk = decision.risk if decision is not None else ""
    result.verdict = decision.verdict if decision is not None else ""
    if record.status == "guided":
        result.verdict = desktop_gate.decide(plan.real, "ask").verdict       # what the real step would need
    return result
