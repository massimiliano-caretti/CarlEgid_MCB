"""
DESK-GATE on TODAY's desktop tools (mouse_click, keyboard_type, keyboard_key), behind desktop_agent.gate_existing_tools
(off by default: with it off these tools behave exactly as before). Imported by the tools only when the switch is on,
never at start-up.

With it on, every call of every path (a tree ref, pixel coordinates, typing, keys) is decided by
engine/tools/desktop/gate.py BEFORE its input is sent, on the target as it is now:

  ref        the element of the chat's last accessibility tree (role, label, password field, window)
  pixel      the element of the last tree under the point when there is one; else DESK-07's target selection
             (targets.py: the element the program exposes through AT-SPI under the point, else the word local OCR
             reads exactly there, else only the X11 window under the point: its title, program, pid, enough to refuse
             CarlEgid's own windows) and, when nothing names the element, an UNIDENTIFIED element: the gate treats it
             as sensitive, so such a click asks the owner every time (fail-closed)
  type/key   the focused element of the last tree, else the focused element AT-SPI reports, else the X11 window
             holding the focus
  drag       (DESK-08's drag, "desktop_drag": not a model-facing tool) the element under the start and under the
             drop, both decided

  refuse     never sent (CarlEgid's own windows and confirmation cards, lock / log out / force quit keys)
  confirm    the trusted local confirmation (confirm.py, DESK-CONFIRM): the card with action, target, recipient and
             effect, single-use, bound to the target's identity, short deadline; approved only by the local owner at
             the CarlEgid window; the target is resolved AGAIN after the approval and any change refuses the action
  ask/allow  the tool's ordinary permission, as before
"""

from __future__ import annotations

import asyncio
import os
from typing import Awaitable, Callable

from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop.confirm import BROKER, EFFECTS, Identity, ask_owner, text_digest
from engine.tools.framework.base import PermissionPlan, ToolResult

SECRET_MASK = "••••••"
REFUSED = ("DESKTOP ACTION REFUSED ({why}). It is never sent: do not retry it nor work around it; tell the user.")
KIND_OF_BUTTON = {"left": "click", "right": "right_click", "middle": "middle_click"}
DRAG = "desktop_drag"                                 # DESK-08's drag (the bench, a session): not a model-facing tool


def active(context) -> bool:
    settings = getattr(getattr(context, "services", None), "settings", None)
    return bool(getattr(getattr(settings, "desktop_agent", None), "gate_existing_tools", False))


def desktop_name() -> str:
    from engine.tools.desktop.stop import current_desktop

    return current_desktop()                          # the same name as a session's claim (session.desktop_identity)


# --------------------------------------------------------------------------- #
# The target as it is now
# --------------------------------------------------------------------------- #

def _tree(chat: str):
    from engine.tools.desktop import accessibility

    snapshot = accessibility.recall(chat)
    return None if snapshot is None or snapshot.background else snapshot


def _x11(call, *args):
    if not os.environ.get("DISPLAY"):
        return None
    try:
        from engine.tools.desktop import x11

        return getattr(x11, call)(*args)
    except Exception:                                 # no X server, a window that vanished: not identified
        return None


def _node_target(node, window: str, info, source: str) -> tuple[desktop_gate.Target, Identity]:
    target = desktop_gate.Target(role=node.role, name=node.name, app=getattr(info, "app", ""), window=window,
                                 pid=getattr(info, "pid", None), secret=node.secret, source=source)
    identity = Identity(pid=target.pid, window=window, app=target.app, element=node.ref, role=node.role,
                        label=node.name, text_digest=text_digest(node.value))
    return target, identity


def _located(call: str, *args) -> tuple[desktop_gate.Target, Identity] | None:
    """DESK-07: the target as targets.py finds it (None when it cannot run here: the fail-closed path follows)."""
    try:
        from engine.tools.desktop import targets

        resolver = targets.shared()
        resolver.observe()                            # each gated call looks at the screen as it is now
        found = getattr(resolver, call)(*args)
    except Exception:                                 # no reader, no display: the X11 window alone, as before
        return None
    return found.target, found.identity


def resolve_pixel(chat: str, x: int, y: int) -> tuple[desktop_gate.Target, Identity]:
    snapshot = _tree(chat)
    info = _x11("window_at", x, y) if snapshot is not None else None
    if snapshot is not None:
        inside = [node for node in snapshot.nodes if node.bounds and node.bounds[2] > 0 and node.bounds[3] > 0
                  and node.bounds[0] <= x < node.bounds[0] + node.bounds[2]
                  and node.bounds[1] <= y < node.bounds[1] + node.bounds[3]]
        if inside:
            node = min(inside, key=lambda item: item.bounds[2] * item.bounds[3])     # the innermost element
            target, identity = _node_target(node, snapshot.window, info, "pixel")
            return target, Identity(**{**identity.__dict__, "point": (x, y)})
    found = _located("at_point", x, y)
    if found is not None:
        return found
    info = _x11("window_at", x, y)
    target = desktop_gate.Target(app=getattr(info, "app", ""), window=getattr(info, "title", ""),
                                 pid=getattr(info, "pid", None), source="pixel")
    return target, Identity(pid=target.pid, window=target.window, app=target.app, point=(x, y))


def resolve_ref(chat: str, ref: str) -> tuple[desktop_gate.Target, Identity] | None:
    snapshot = _tree(chat)
    node = snapshot.node(ref) if snapshot is not None else None
    if node is None:
        return None
    return _node_target(node, snapshot.window, None, "ref")


def resolve_focus(chat: str) -> tuple[desktop_gate.Target, Identity]:
    snapshot = _tree(chat)
    if snapshot is not None:
        focused = next((node for node in snapshot.nodes if "focused" in node.states), None)
        if focused is not None:
            return _node_target(focused, snapshot.window, _x11("focused_window"), "ref")
    found = _located("at_focus")
    if found is not None:
        return found
    info = _x11("focused_window")
    target = desktop_gate.Target(app=getattr(info, "app", ""), window=getattr(info, "title", ""),
                                 pid=getattr(info, "pid", None), source="focus")
    return target, Identity(pid=target.pid, window=target.window, app=target.app)


def resolve(tool_name: str, arguments: dict, chat: str) -> tuple[desktop_gate.DesktopAction, Identity] | str:
    """The action as the gate sees it, and the identity a confirmation binds; a string = why it cannot be built."""
    ref = str(arguments.get("ref") or "").strip()
    if tool_name == "mouse_click":
        kind = "double_click" if arguments.get("double") else KIND_OF_BUTTON.get(arguments.get("button", "left"),
                                                                                 "click")
        if ref:
            found = resolve_ref(chat, ref)
            if found is None:
                return ""                                 # the tool's own path says the ref is unknown
            target, identity = found
        else:
            try:
                x, y = int(arguments["x"]), int(arguments["y"])
            except (KeyError, TypeError, ValueError):
                return ""
            target, identity = resolve_pixel(chat, x, y)
        return desktop_gate.DesktopAction(kind=kind, target=target), identity
    if tool_name == "keyboard_type":
        found = resolve_ref(chat, ref) if ref else resolve_focus(chat)
        if found is None:
            return ""
        target, identity = found
        return desktop_gate.DesktopAction(kind="type", target=target, text=str(arguments.get("text") or "")), identity
    if tool_name == "keyboard_key":
        target, identity = resolve_focus(chat)
        return desktop_gate.DesktopAction(kind="key", target=target, keys=str(arguments.get("keys") or "")), identity
    if tool_name == DRAG:
        try:
            x, y, to_x, to_y = (int(arguments[key]) for key in ("x", "y", "to_x", "to_y"))
        except (KeyError, TypeError, ValueError):
            return "a drag needs integer x, y, to_x, to_y"
        target, identity = resolve_pixel(chat, x, y)
        destination, _ = resolve_pixel(chat, to_x, to_y)
        return desktop_gate.DesktopAction(kind="drag", target=target, destination=destination), identity
    return f"not a gated desktop tool: {tool_name}"


# --------------------------------------------------------------------------- #
# The card's words
# --------------------------------------------------------------------------- #

def _target_words(action: desktop_gate.DesktopAction) -> str:
    target = action.target
    if target is None:
        return "the focused window"
    element = f"{target.role} \"{target.name}\"" if (target.role or target.name) else "an unidentified element"
    where = f" in \"{target.window}\"" if target.window else ""
    return f"{element}{where}"


def describe(tool_name: str, arguments: dict, action: desktop_gate.DesktopAction,
             decision: desktop_gate.GateDecision) -> tuple[str, str]:
    """(action words, effect words) of the card; a secret text is never shown."""
    if tool_name == "mouse_click":
        where = f"ref {arguments.get('ref')}" if arguments.get("ref") else f"({arguments.get('x')}, {arguments.get('y')})"
        words = f"{action.kind.replace('_', ' ')} at {where}"
    elif tool_name == DRAG:
        words = f"drag from ({arguments.get('x')}, {arguments.get('y')}) to ({arguments.get('to_x')}, {arguments.get('to_y')})"
    elif tool_name == "keyboard_type":
        text = action.text
        shown = SECRET_MASK if decision.risk == "secret" else (text[:60].replace("\n", "⏎") + ("…" if len(text) > 60 else ""))
        words = f"type {len(text)} characters: \"{shown}\""
    else:
        words = f"press {action.keys}"
    effect = EFFECTS.get(decision.risk, decision.risk) + (f" ({decision.reasons[0]})" if decision.reasons else "")
    return words, effect


def _title(decision: desktop_gate.GateDecision, window: str) -> str:
    from engine.core.i18n import msg
    from engine.tools.web.browser_views import CONFIRM_TITLES

    return msg(CONFIRM_TITLES.get(decision.risk) or CONFIRM_TITLES["submit"], site=window or "the desktop")


# --------------------------------------------------------------------------- #
# The tools' two hooks
# --------------------------------------------------------------------------- #

def permission_plan(tool_name: str, arguments: dict, context, fallback: PermissionPlan | None) -> PermissionPlan | None:
    """Before the ordinary dialog: refuse -> no dialog (run() refuses), confirm -> the tool's own card, else as before."""
    built = resolve(tool_name, arguments, context.conversation_id)
    if isinstance(built, str):
        return fallback
    decision = desktop_gate.decide(built[0], "ask")
    if decision.verdict == desktop_gate.REFUSE:
        return PermissionPlan(skip=True)
    if decision.verdict == desktop_gate.CONFIRM:
        words, effect = describe(tool_name, arguments, built[0], decision)
        return PermissionPlan(confirms_itself=True, summary=f"{words} -> {_target_words(built[0])}: {effect}")
    return fallback


async def run(tool_name: str, arguments: dict, context,
              execute: Callable[[str], Awaitable[ToolResult]]) -> ToolResult:
    """Decides on the target as it is now, asks the trusted confirmation when needed, resolves the target again after
    it, then execute(confirmed_risk)."""
    chat = context.conversation_id
    built = await asyncio.to_thread(resolve, tool_name, arguments, chat)
    if isinstance(built, str):
        return await execute("") if not built else ToolResult.failure(built)
    action, identity = built
    decision = desktop_gate.decide(action, "ask")
    if decision.verdict == desktop_gate.REFUSE:
        return ToolResult.failure(REFUSED.format(why="; ".join(decision.reasons) or decision.risk))
    if decision.verdict != desktop_gate.CONFIRM:
        return await execute("")
    words, effect = describe(tool_name, arguments, action, decision)
    card = BROKER.issue(desktop=desktop_name(), chat_id=chat, action=words, target=_target_words(action),
                        effect=effect, risk=decision.risk, identity=identity, reasons=decision.reasons,
                        recipient=(action.target.window if action.target and decision.risk == "send" else ""),
                        seconds=_card_seconds(context))

    async def current() -> Identity | None:
        again = await asyncio.to_thread(resolve, tool_name, arguments, chat)
        return None if isinstance(again, str) else again[1]
    from engine.tools.desktop.accessible_actions import CONFIRM_WARNING
    from engine.core.i18n import msg

    refusal = await ask_owner(context, tool_name, arguments, card, f"{words} -> {card.target}",
                              _title(decision, action.target.window if action.target else ""), msg(CONFIRM_WARNING),
                              current)
    if refusal:
        return ToolResult.failure(refusal)
    return await execute(decision.risk)


def _card_seconds(context) -> float:
    settings = getattr(getattr(context, "services", None), "settings", None)
    return float(getattr(getattr(settings, "desktop_agent", None), "confirm_seconds", 60) or 60)
