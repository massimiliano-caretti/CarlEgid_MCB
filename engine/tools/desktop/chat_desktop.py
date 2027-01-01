"""
The chat's Desktop chip and mode picker drive the chat model's desktop tools (DESK chat). Imported by
take_screenshot / mouse_click / keyboard_type / keyboard_key (control.py) only while desktop_agent.enabled is on: off,
nothing here is imported and the tools behave exactly as before. Never imported at start-up.

  chip off     the INPUT tools (mouse_click, keyboard_type, keyboard_key) are refused with the reason: the owner has
               Desktop mode off for this chat ("turn on Desktop in the chat's top bar"); nothing is sent. take_screenshot
               keeps today's behaviour: it only reads, and it already asks its own permission (policy ask)
  chip on      every desktop call of the chat goes through ONE desktop session (session.py), opened at the chat's first
               desktop call (lazily: a chip switched on and never used opens nothing, claims nothing). Its owner is the
               local owner of the chat; its scope: any program (CarlEgid's own refused by the gate, the private ones of
               privacy.EXCLUDED_APPS refused here), the click / type / key kinds, desktop_agent.session_minutes, the
               mode the owner picked next to the chip (chat_mode.py: guide by default; the model never sets it).
               Only the owner's own interactive turns act: an automation, a delegated agent, an MCP client or a network
               user is refused
    guide        nothing is sent: the step becomes a "point" (where it would act, on what, what the gate would say),
                 the model guides the owner
    simulation   nothing is sent: the planned step, its target and the gate's verdict
    background   only an element's own accessibility action or text (targets.py finds it, actions.Executor acts): the
                 pointer, the focus and the keys are never touched; keys, a double / right click, or an element with no
                 action / text interface end "not possible in background", never escalated to direct control
    direct       pixel clicks, typing and keys through actions.Executor (counted, verified, held inputs released); a
                 tree ref through today's element path. Only with desktop_agent.direct_control where the owner's own
                 input can be told from the agent's (session.open_session refuses it elsewhere)
  every step   session.run_step: the gate (never the model) with the mode, the trusted confirmation card (DESK-CONFIRM)
               through the CarlEgid dialog, the target identified again before the input (stale: re-plan), the journal
               (written before the input), the stop switch and the watchdog
  the screen   take_screenshot through chat_screen.py: the frame masked (privacy.py) before the vision model reads it,
               the screen's text fenced as untrusted data and kept as the session's screen data, so a step whose
               target only hostile screen text named is refused (untrusted.mandate_refusal)
  open_path    (opens a file, a folder or a web address) with the chip on is one step of the same session: guide and
               simulation say what would open and open nothing; background refuses it ("not possible in background":
               a new window takes the front and the focus, which background never touches, modes.py); direct opens it
               through actions.Executor (open_url / open_folder / open_file) after the tool's own permission. Chip off:
               open_path exactly as before (it is no keyboard or mouse input, so the chip does not refuse it)
  per app      desktop_agent.ask_per_app: the first acting step on a program asks the owner (app_grants.py)
  restarts     the chip and the mode come back (chat_store.py); a session is released at the end of each turn
               (session.turn_ended) and resumed by the chat's next desktop call
  turn_note()  one short line in a chip-on chat's turn note: the mode and what the tools may do (nothing otherwise)
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field, replace
from typing import Any, Awaitable, Callable

from engine.core.service_views import SettingsView
from engine.tools.desktop import app_grants, chat_mode, chat_store
from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import session as desk
from engine.tools.framework.base import PermissionPlan, ToolResult

INPUT_TOOLS = ("mouse_click", "keyboard_type", "keyboard_key")
SCREEN_TOOL = "take_screenshot"
OPEN_KINDS = ("open_url", "open_folder", "open_file")
KINDS = frozenset({"click", "double_click", "right_click", "middle_click", "type", "key", "point", *OPEN_KINDS,
                   "scroll", "open_app"})      # the last two: the instant commands only (instant_steps.py)
MAX_SCREEN_TEXTS = 6                      # screen texts kept per chat for the mandate check
MAX_SCREEN_CHARS = 6000
CHIP_OFF = ("DESKTOP MODE IS OFF in this chat: nothing was sent. The owner turns it on with Desktop in the chat's top "
            "bar; tell them so if they want you to act on their PC. Do not retry nor work around it.")
NOT_OWNER = ("DESKTOP ACTION REFUSED: with Desktop mode on, only the owner's own turns in this chat use the desktop, "
             "never {who}. Tell the owner what you wanted to do.")
WHO = {"remote": "a user connected from the network", "delegated": "a delegated agent",
       "automation": "an automation or an MCP client"}
NO_SESSION = "DESKTOP ACTION NOT SENT: {why}. Tell the owner."
PRIVATE = "DESKTOP ACTION REFUSED: {app} is a private program, never used nor captured by CarlEgid. Tell the owner."
GUIDED = ("GUIDE MODE, nothing was sent. Show the owner: {words} -> {target}{where}{verdict}. They do it themselves "
          "(or pick another mode next to Desktop in the top bar).")
SIMULATED = "SIMULATION, nothing was sent: {words} -> {target}{where}; the safety gate would {verdict}{why}."
STALE = "NOT SENT: {why}. Look again (take_screenshot) and re-plan."
OPEN_GUIDED = ("GUIDE MODE, nothing was opened: {what}. Tell the owner how to open it themselves (or to pick another "
               "mode next to Desktop in the top bar).")
OPEN_SIMULATED = "SIMULATION, nothing was opened: {what}; the safety gate would {verdict}."
OPEN_NOT_IN_BACKGROUND = "opening it would bring a new window to the front and take the focus"
DONE = "Done ({mode}): {words} -> {target}. {evidence}"
VERDICT_WORDS = {desktop_gate.ALLOW: "let it run", desktop_gate.ASK: "ask the owner's usual permission",
                 desktop_gate.CONFIRM: "ask the owner's explicit confirmation", desktop_gate.REFUSE: "refuse it"}
TURN_NOTES = {
    desktop_modes.GUIDE: "Desktop mode on, GUIDE: your desktop tools see the screen but send nothing; a click, typing "
                         "or keys comes back as where to point. Guide the owner step by step.",
    desktop_modes.SIMULATION: "Desktop mode on, SIMULATION: your desktop tools see the screen but send nothing; a "
                              "click, typing or keys comes back as the plan and its safety verdict.",
    desktop_modes.BACKGROUND: "Desktop mode on, BACKGROUND: clicks and typing act only through an app's accessibility "
                              "(tree refs); never keys, the pointer or the focus.",
    desktop_modes.DIRECT: "Desktop mode on, DIRECT: your desktop tools drive the real pointer and keyboard; risky steps "
                          "wait for the owner's confirmation.",
}

ENV: dict | None = None                   # the desktop of the sessions (None = this one; the tests name a fake one)
executor_run: Callable[..., Awaitable[tuple[int, str]]] | None = None   # tests: the input program (None = xdotool)
executor_launch: Callable[[list], Awaitable[tuple[int, str]]] | None = None   # tests: the opener (None = detached)

_SCREEN_TEXTS: dict[str, list] = {}       # chat id -> recent untrusted.ScreenText (the session's screen data)


# --------------------------------------------------------------------------- #
# Who asks, and may it
# --------------------------------------------------------------------------- #

def requester_origin(context) -> str:
    """local_owner for the owner's own interactive turn of the main agent; else who it is."""
    if getattr(context, "restricted", False) or not getattr(context, "computer_access", True):
        return "remote"
    if int(getattr(context, "delegation_depth", 0) or 0) > 0 or getattr(context, "agent_label", None):
        return "delegated"
    if not getattr(context, "interactive", False):
        return "automation"
    return desk.LOCAL_OWNER


def bind(context) -> None:
    """The chips and modes saved in the data folder (chat_store.py), loaded once."""
    chat_store.bind(getattr(getattr(context, "services", None), "settings", None))


def refusal(tool_name: str, context) -> str:
    """Why this call may not use the desktop ("" = it may; for take_screenshot with the chip off: "" too, today's
    behaviour)."""
    bind(context)
    if not desk.chat_on(getattr(context, "conversation_id", "") or ""):
        return CHIP_OFF if tool_name in INPUT_TOOLS else ""
    who = requester_origin(context)
    return "" if who == desk.LOCAL_OWNER else NOT_OWNER.format(who=WHO.get(who, who))


def inside() -> bool:
    """True while chat_screen.py itself runs take_screenshot (its own capture: no second pass)."""
    screen = sys.modules.get("engine.tools.desktop.chat_screen")
    return bool(screen is not None and screen.INSIDE.get())


async def screenshot(tool, arguments: dict, context) -> ToolResult:
    """take_screenshot with desktop_agent.enabled on (chat_screen.py: masked, fenced, journalled)."""
    from engine.tools.desktop import chat_screen

    return await chat_screen.screenshot(tool, arguments, context)


def _section(context):
    return getattr(getattr(getattr(context, "services", None), "settings", None), "desktop_agent", None)


async def session_for(context) -> desk.DesktopSession:
    """The chat's running session in the mode the owner picked, opened now when there is none."""
    chat = context.conversation_id
    mode = chat_mode.chat_mode(chat)
    running = desk._SESSIONS.get(chat)
    if running is not None and running.alive():
        if running.scope.mode == mode:
            return running
        running.cancel(f"the owner changed the mode to {mode}")
    settings = getattr(getattr(context, "services", None), "settings", None)   # the turn's settings view
    scope = desk.SessionScope(frozenset({desktop_modes.ANY_APP}), KINDS, float(settings.desktop_agent.session_minutes),
                              mode=mode)
    try:
        session = await desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), scope, env=ENV)
    except desk.DesktopBusy:
        again = desk._SESSIONS.get(chat)           # a parallel call of the same turn opened it first
        if again is not None and again.alive() and again.scope.mode == mode:
            return again
        raise
    asks = getattr(settings.desktop_agent, "ask_per_app", True) is not False
    session.app_grants = (session.app_grants or app_grants.AppGrants()) if asks else None   # resumed: its grants kept
    return session


def _resolver():
    """The resolver of the gated tools too (gated._located): one observation of the screen for both."""
    from engine.tools.desktop import targets

    return targets.shared()


def _executor(mode: str, resolver):
    from engine.tools.desktop import actions

    executor = actions.Executor(mode=mode, scope_apps=frozenset({desktop_modes.ANY_APP}), reader=resolver.reader,
                                resolver=resolver)
    if executor_run is not None:
        executor.run = executor_run
    return executor


# --------------------------------------------------------------------------- #
# The permission dialog before the call
# --------------------------------------------------------------------------- #

def permission_plan(tool_name: str, arguments: dict, context, fallback: PermissionPlan | None) -> PermissionPlan | None:
    """No dialog for what sends nothing (a refusal, guide, simulation, keys in background); else the gate's plan on
    the target as it is now (refuse: none, confirm: the trusted card at the step, ask: the ordinary dialog)."""
    if refusal(tool_name, context):
        return PermissionPlan(skip=True)
    mode = chat_mode.chat_mode(context.conversation_id)
    if mode in (desktop_modes.GUIDE, desktop_modes.SIMULATION):
        return PermissionPlan(skip=True)
    if mode == desktop_modes.BACKGROUND and (tool_name == "keyboard_key" or chat_mode.background_refusal(ENV)[0]):
        return PermissionPlan(skip=True)              # nothing will be sent (DESK-15: the session refuses it)
    if mode == desktop_modes.DIRECT and chat_mode.direct_refusal(_section(context), ENV)[0]:
        return PermissionPlan(skip=True)
    from engine.tools.desktop import gated

    return gated.permission_plan(tool_name, arguments, context, fallback)


# --------------------------------------------------------------------------- #
# One input call as one session step
# --------------------------------------------------------------------------- #

@dataclass
class _Plan:
    action: desktop_gate.DesktopAction | None = None   # what the gate decides ("point" in guide)
    real: desktop_gate.DesktopAction | None = None     # the action the call asked for
    identity: Any = None
    words: str = ""
    via: str = desktop_modes.VIA_INPUT
    located: Any = None                                # targets.Located (background; an element in direct)
    point: tuple | None = None                         # where it would act on the screen (guide, simulation)
    why_not: str = ""                                  # why background cannot do it (its own words)
    error: str = ""
    result: list = field(default_factory=list)         # today's path's ToolResult (direct on a ref)


def _bad_arguments(tool_name: str, arguments: dict) -> str:
    if arguments.get("ref"):
        from engine.tools.desktop.accessible_actions import NO_TREE

        return NO_TREE.format(ref=arguments.get("ref"))
    if tool_name == "mouse_click":
        return "x and y must be integer pixel coordinates (or give the ref of a tree element)"
    return f"{tool_name}: the target cannot be found"


def _element(tool_name: str, arguments: dict, chat: str, resolver):
    """The element its program exposes through accessibility for this call (None: there is none)."""
    from engine.tools.desktop import accessibility, targets

    resolver.observe()
    ref = str(arguments.get("ref") or "").strip()
    try:
        if ref:
            snapshot = accessibility.recall(chat)
            node = snapshot.node(ref) if snapshot is not None else None
            if node is None or not node.name:
                return None
            for role in (node.role, ""):
                try:
                    return resolver.by_label(node.name, role, snapshot.window)
                except targets.AmbiguousTarget:
                    return None
                except targets.TargetNotFound:
                    continue
            return None
        if tool_name == "mouse_click":
            found = resolver.at_point(int(arguments["x"]), int(arguments["y"]))
        else:
            found = resolver.at_focus()
    except Exception:                                  # no reader, no display, a window gone: none
        return None
    return found if found.element else None


def _words(tool_name: str, arguments: dict, action: desktop_gate.DesktopAction) -> str:
    from engine.tools.desktop import gated

    return gated.describe(tool_name, arguments, action, desktop_gate.decide(action, "ask"))[0]


def build_plan(tool_name: str, arguments: dict, chat: str, mode: str) -> _Plan:
    """Blocking (AT-SPI, X11): what this call would do, on which target, by which way, in this mode."""
    from engine.tools.desktop import gated, privacy

    built = gated.resolve(tool_name, arguments, chat)
    if isinstance(built, str):
        return _Plan(error=built or _bad_arguments(tool_name, arguments))
    action, identity = built
    plan = _Plan(action=action, real=action, identity=identity, words=_words(tool_name, arguments, action),
                 point=getattr(identity, "point", None) or _ref_centre(arguments, chat))
    if mode == desktop_modes.BACKGROUND or (mode == desktop_modes.DIRECT and arguments.get("ref")):
        located = None if tool_name == "keyboard_key" else _element(tool_name, arguments, chat, _resolver())
        if located is not None:
            plan.located = located
            plan.identity = located.identity
            plan.action = plan.real = replace(action, target=located.target)
        if mode == desktop_modes.BACKGROUND:
            if tool_name == "keyboard_key":
                plan.why_not = "keys need the keyboard"
            elif located is None:
                plan.why_not = "the target is not an element its program exposes through accessibility"
            elif tool_name == "mouse_click" and not located.click_action:
                plan.why_not = f"\"{located.target.name}\" has no accessible action"
            elif tool_name == "keyboard_type" and not located.editable:
                plan.why_not = f"\"{located.target.name}\" takes no text through its accessibility"
            else:
                plan.via = desktop_modes.VIA_ELEMENT
    target = plan.action.target
    private = privacy.excluded(target.app, target.window) if target is not None else ""
    if private:
        plan.error = PRIVATE.format(app=target.app or target.window)
    if mode == desktop_modes.GUIDE:
        plan.action = replace(plan.action, kind="point", text="", keys="")
    return plan


def _target_words(action: desktop_gate.DesktopAction | None) -> str:
    from engine.tools.desktop import gated

    return gated._target_words(action) if action is not None else "the focused window"


def _ref_centre(arguments: dict, chat: str) -> tuple | None:
    ref = str(arguments.get("ref") or "").strip()
    if not ref:
        return None
    from engine.tools.desktop import accessibility

    snapshot = accessibility.recall(chat)
    node = snapshot.node(ref) if snapshot is not None else None
    return node.centre() if node is not None else None


def _where(plan: _Plan, arguments: dict) -> str:
    centre = plan.located.centre() if plan.located is not None else None
    centre = centre or plan.point
    return f" at ({centre[0]}, {centre[1]})" if centre else ""


def _screen_texts(chat: str) -> tuple:
    return tuple(_SCREEN_TEXTS.get(chat, ()))


async def run(tool_name: str, arguments: dict, context,
              legacy: Callable[[str], Awaitable[ToolResult]]) -> ToolResult:
    """mouse_click / keyboard_type / keyboard_key with desktop_agent.enabled on. legacy(confirmed_risk): today's path
    for this call (direct mode on a tree ref)."""
    why = refusal(tool_name, context)
    if why:
        return ToolResult.failure(why)
    try:
        session = await session_for(context)
    except desk.SessionRefused as exc:
        return ToolResult.failure(NO_SESSION.format(why=str(exc)))
    chat, mode = context.conversation_id, session.scope.mode
    plan = await asyncio.to_thread(build_plan, tool_name, arguments, chat, mode)
    if plan.error:
        return ToolResult.failure(plan.error)
    from engine.tools.web.browser import turn_user_texts

    session.scope = replace(session.scope, goal=" ".join(turn_user_texts(context))[:2000])   # the owner's own words
    try:
        record = await session.run_step(session.owner, _phases(tool_name, arguments, context, session, plan, legacy))
    except desk.SessionEnded as exc:
        return ToolResult.failure(f"DESKTOP SESSION ENDED, nothing more is sent: {exc}. Tell the owner.")
    except desk.SessionRefused as exc:
        return ToolResult.failure(NO_SESSION.format(why=str(exc)))
    from engine.tools.desktop import app_context        # DESK-13: the target program's notes, once per turn

    services: SettingsView = context.services              # only the settings (engine/core/service_views)
    return app_context.attach(chat, _answer(record, plan, mode, arguments), record.app, services.settings)


def _phases(tool_name: str, arguments: dict, context, session: desk.DesktopSession, plan: _Plan,
            legacy: Callable[[str], Awaitable[ToolResult]]) -> desk.StepPhases:
    chat, mode = context.conversation_id, session.scope.mode

    async def observe():
        return desk.Observation(version=session.steps, texts=_screen_texts(chat))

    async def plan_step(_observation):
        arguments_seen = {"via": plan.via, **{key: value for key, value in arguments.items() if key != "text"}}
        return desk.PlannedStep(plan.action, arguments_seen, plan.words, plan.identity)

    async def execute(step):
        if mode == desktop_modes.BACKGROUND:
            executor = _executor(mode, _resolver())
            outcome = await (executor.element_type(plan.located, str(arguments.get("text") or ""))
                             if tool_name == "keyboard_type" else executor.element_click(plan.located))
            return desk.Execution(outcome.ok, "; ".join(part for part in (outcome.detail, outcome.consequence) if part))
        if arguments.get("ref"):                                   # direct on a tree ref: today's element path
            decision = desktop_gate.decide(step.action, "ask")      # a confirm step reaches here only approved
            confirmed = decision.risk if decision.verdict == desktop_gate.CONFIRM else ""
            result = await legacy(confirmed)
            plan.result.append(result)
            return desk.Execution(result.ok, result.output)
        executor = _executor(mode, _resolver())
        if tool_name == "mouse_click":
            outcome = await executor.click(int(arguments["x"]), int(arguments["y"]),
                                           str(arguments.get("button") or "left"), 2 if arguments.get("double") else 1)
        elif tool_name == "keyboard_key":
            outcome = await executor.keys(str(arguments.get("keys") or ""))
        else:
            outcome = await executor.type_text(str(arguments.get("text") or ""))
        return desk.Execution(outcome.ok, "; ".join(part for part in (outcome.detail, outcome.consequence) if part))

    async def verify(_step, execution):
        return desk.Verification(execution.ok, execution.detail)

    async def identify(_step):
        if plan.located is not None:
            again = await asyncio.to_thread(_resolver().again, plan.located)
            return again.identity if again is not None else None
        from engine.tools.desktop import gated

        built = await asyncio.to_thread(gated.resolve, tool_name, arguments, chat)
        return None if isinstance(built, str) else built[1]

    async def confirm(card):
        return await _ask_owner(tool_name, arguments, context, card, plan)

    release = None
    if mode == desktop_modes.DIRECT:
        from engine.tools.desktop import stop as desktop_stop

        release = desktop_stop.release_inputs_now
    from engine.tools.desktop.confirm import answerable

    return desk.StepPhases(observe, plan_step, execute, verify, policy="ask",
                           confirm=confirm if answerable(context) else None, identify=identify, release=release)


async def _ask_owner(tool_name: str, arguments: dict, context, card, plan: _Plan):
    """The trusted card through the CarlEgid dialog: (approver, nonce) when the local owner approved it, else None.
    The session spends the card (target identified again) and closes it."""
    from engine.core.i18n import msg
    from engine.tools.desktop import gated
    from engine.tools.desktop.accessible_actions import CONFIRM_WARNING
    from engine.tools.desktop.confirm import preview

    permissions = getattr(context.services, "permissions", None)
    if not hasattr(permissions, "confirm_destructive"):
        return None
    from engine.security.permissions.permission_manager import CONFIRMED

    if hasattr(permissions, "take_deferred"):
        permissions.take_deferred(context.conversation_id, tool_name, arguments)

    async def emit(event) -> None:                    # the dialog's request id binds the card
        data = getattr(event, "data", None)
        if isinstance(data, dict) and data.get("request_id") and not card.request_id:
            card.request_id = str(data["request_id"])
        await context.emit(event)
    decision = desktop_gate.decide(plan.action, "ask")
    title = gated._title(decision, plan.action.target.window if plan.action.target else "")
    warning = msg(CONFIRM_WARNING)
    if card.risk == "app":                            # the per-app card (app_grants.py)
        title, warning = app_grants.title(plan.action), msg(app_grants.WARNING)
    try:
        outcome = await permissions.confirm_destructive(context.conversation_id, tool_name, arguments,
                                                        f"{card.action} -> {card.target}",
                                                        preview(card, title, warning), emit)
    except asyncio.CancelledError:                    # expired or stopped: the dialog closes, silence cancels
        if card.request_id and hasattr(permissions, "resolve"):
            permissions.resolve(card.request_id, "deny")
        raise
    if outcome != CONFIRMED or card.approver is None:
        return None
    return card.approver, card.nonce


def _answer(record: desk.StepRecord, plan: _Plan, mode: str, arguments: dict) -> ToolResult:
    from engine.tools.desktop import confirm as desktop_confirm
    from engine.tools.desktop import gated

    status, decision = record.status, record.decision
    target = _target_words(plan.real)
    if status == "guided":
        real = desktop_gate.decide(plan.real, "ask")
        verdict = "" if real.verdict in (desktop_gate.ALLOW, desktop_gate.ASK) else \
            f" (it would need the owner's explicit confirmation: {real.reasons[0] if real.reasons else real.risk})" \
            if real.verdict == desktop_gate.CONFIRM else " (CarlEgid would refuse it)"
        return ToolResult(GUIDED.format(words=plan.words, target=target, where=_where(plan, arguments), verdict=verdict))
    if status == "simulated":
        why = f" ({'; '.join(decision.reasons)})" if decision and decision.reasons else ""
        return ToolResult(SIMULATED.format(words=plan.words, target=target, where=_where(plan, arguments),
                                           verdict=VERDICT_WORDS.get(decision.verdict, decision.verdict), why=why))
    if status == "not_in_mode":
        why = desktop_modes.NOT_IN_BACKGROUND.format(why=plan.why_not) if plan.why_not else record.refusal
        return ToolResult.failure(f"NOT SENT ({mode}): {why}")
    if status == "not_permitted":
        return ToolResult.failure(gated.REFUSED.format(why="; ".join(decision.reasons) or decision.risk))
    if status == "out_of_scope":
        return ToolResult.failure(f"NOT SENT: {decision.reasons[0] if decision and decision.reasons else status}")
    if status == "injection_refused":
        return ToolResult.failure(f"NOT SENT, {record.refusal}. Tell the owner what the screen asked for.")
    if status == "needs_confirmation":
        return ToolResult.failure(desktop_confirm.HAND_OFF.format(what=f"{plan.words} -> {target}"))
    if status == "not_confirmed":
        return ToolResult.failure(desktop_confirm.NOT_APPROVED.format(what=f"{plan.words} -> {target}",
                                                                       reason=record.refusal))
    if status == "stale":
        return ToolResult.failure(STALE.format(why=record.refusal))
    if plan.result:                                   # today's element path: its own result, as it was
        return plan.result[0]
    detail = record.execution.detail if record.execution else status
    if status == "done":
        evidence = record.verification.evidence if record.verification else detail
        return ToolResult(DONE.format(mode=mode, words=plan.words, target=target, evidence=evidence))
    return ToolResult.failure(f"the desktop action failed ({mode}): {detail}")


# --------------------------------------------------------------------------- #
# open_path with the chip on
# --------------------------------------------------------------------------- #

def _open_kind(target: str) -> str:
    from pathlib import Path

    if target.startswith(("http://", "https://")):
        return "open_url"
    return "open_folder" if Path(target).is_dir() else "open_file"


def open_permission_plan(context) -> PermissionPlan | None:
    """open_path's dialog: chip off as today (None); none for what opens nothing (a refusal, guide, simulation,
    background, direct where it is not offered); direct: the tool's ordinary permission."""
    bind(context)
    chat = getattr(context, "conversation_id", "") or ""
    if not desk.chat_on(chat):
        return None
    if requester_origin(context) != desk.LOCAL_OWNER or chat_mode.chat_mode(chat) != desktop_modes.DIRECT \
            or chat_mode.direct_refusal(_section(context), ENV)[0]:
        return PermissionPlan(skip=True)
    return None


async def open_path(target: str, context, legacy: Callable[[], Awaitable[ToolResult]]) -> ToolResult:
    """open_path with desktop_agent.enabled on. legacy(): today's opener (the chip off)."""
    bind(context)
    chat = getattr(context, "conversation_id", "") or ""
    if not desk.chat_on(chat):
        return await legacy()
    who = requester_origin(context)
    if who != desk.LOCAL_OWNER:
        return ToolResult.failure(NOT_OWNER.format(who=WHO.get(who, who)))
    try:
        session = await session_for(context)
    except desk.SessionRefused as exc:
        return ToolResult.failure(NO_SESSION.format(why=str(exc)))
    mode, kind = session.scope.mode, _open_kind(target)
    real = desktop_gate.DesktopAction(kind=kind, target=desktop_gate.Target(
        role={"open_url": "web address", "open_folder": "folder"}.get(kind, "file"), name=target[:300]))
    plan = _Plan(action=replace(real, kind="point") if mode == desktop_modes.GUIDE else real, real=real,
                 words=f"open the {real.target.role} {target}")
    if mode == desktop_modes.BACKGROUND:
        plan.why_not = OPEN_NOT_IN_BACKGROUND
    from engine.tools.web.browser import turn_user_texts

    session.scope = replace(session.scope, goal=" ".join(turn_user_texts(context))[:2000])   # the owner's own words

    async def observe():
        return desk.Observation(version=session.steps, texts=_screen_texts(chat))

    async def plan_step(_observation):
        return desk.PlannedStep(plan.action, {"via": desktop_modes.VIA_INPUT, "target": target}, plan.words)

    async def execute(_step):
        from engine.tools.desktop import actions

        executor = actions.Executor(mode=mode, scope_apps=frozenset({desktop_modes.ANY_APP}))
        if executor_launch is not None:
            executor.launch = executor_launch
        outcome = await getattr(executor, kind)(target)
        return desk.Execution(outcome.ok, "; ".join(part for part in (outcome.detail, outcome.consequence) if part))

    async def verify(_step, execution):
        return desk.Verification(execution.ok, execution.detail)
    try:
        record = await session.run_step(session.owner, desk.StepPhases(observe, plan_step, execute, verify))
    except desk.SessionEnded as exc:
        return ToolResult.failure(f"DESKTOP SESSION ENDED, nothing more is sent: {exc}. Tell the owner.")
    if record.status == "guided":
        return ToolResult(OPEN_GUIDED.format(what=plan.words))
    if record.status == "simulated":
        return ToolResult(OPEN_SIMULATED.format(what=plan.words,
                                                verdict=VERDICT_WORDS.get(record.decision.verdict, "decide")))
    if record.status == "done":
        return ToolResult(f"Opened ({mode}): {target}. {record.verification.evidence if record.verification else ''}")
    return _answer(record, plan, mode, {})


# --------------------------------------------------------------------------- #
# The turn note
# --------------------------------------------------------------------------- #

def turn_note(chat_id: str) -> str:
    """The mode and what the tools may do, in a chat with Desktop on ("" otherwise)."""
    if not desk.chat_on(chat_id):
        return ""
    return TURN_NOTES.get(chat_mode.chat_mode(chat_id), "")


def forget(chat_id: str) -> None:
    _SCREEN_TEXTS.pop(chat_id, None)
