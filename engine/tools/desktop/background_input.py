"""
Background input on a captured window (A63-17; agent.desktop_background_input, off by default, with
agent.desktop_app_capture on): mouse_click(ref) and keyboard_type(ref) on the refs of take_screenshot(action="capture")
act on the element through its program's own AT-SPI interface (atspi_reader.py "act"), so the owner's pointer, keyboard
and front window are left alone.

  click()       the element's own action (press, click, activate...). An element without one is REFUSED: a click by
                position would move the pointer and raise the window
  type_into()   the element's text contents (EditableText). A field without it is REFUSED: typing would need the focus

Only Linux with AT-SPI offers it (app_capture.capability()); elsewhere the capture is refused before any ref exists.
The approvals are the existing ones, unchanged (accessible_actions.py: the tool's own permission, the explicit
confirmation of a send / submit / buy / log-in click, a password typed only with the user's own value); the reading
program is killed when the turn is stopped. The front window is read before and after: when the program brought its
own window forward by itself (some do on an action) the result says so.
"""

from __future__ import annotations

from engine.core.i18n import mark
from engine.core.service_views import PermissionsSandbox
from engine.tools.desktop import app_capture
from engine.tools.framework.base import ToolContext, ToolResult

SUMMARY_NOTE = mark("In the background: your pointer, keyboard and front window are left alone.")
OFF = ("background input is off (agent.desktop_background_input): the refs of a captured window are for reading. Act "
       "on the front window with take_screenshot(action=\"tree\") and its refs")
NO_ACTION = ("{ref} has no action of its own: a click by position would move your pointer and bring the window "
             "forward, so it is refused in the background. Ask the user, or use the front window's tools")
NO_TEXT = ("{ref} takes no text through AT-SPI: typing would need the keyboard focus, so it is refused in the "
           "background. Ask the user, or use the front window's tools")


def _switched_on(context: ToolContext) -> bool:
    services: PermissionsSandbox = context.services
    return app_capture.switches(services.settings)[1]


def refusal(context: ToolContext, snapshot) -> str | None:
    """Why a ref of this snapshot cannot act in the background now (None = it may, or it is not a captured window)."""
    return OFF if getattr(snapshot, "background", False) and not _switched_on(context) else None


async def _front(found: app_capture.Reader) -> tuple:
    """The front window now (program, title), () when it cannot be told."""
    answer = await found.call({"op": "windows"})
    active = [(window.get("app"), window.get("title")) for window in answer.get("windows") or [] if window.get("active")]
    return tuple(active)


async def _act(context: ToolContext, snapshot, node, request: dict, done: str) -> ToolResult:
    if refusal(context, snapshot):
        return ToolResult.failure(OFF)
    found = await app_capture.reader()
    if isinstance(found, str):
        return ToolResult.failure(f"background input is not available here: {found}")
    handle = node.handle if isinstance(node.handle, dict) else {}
    before = await _front(found)
    answer = await found.call({**request, "path": handle.get("path") or [], "title": snapshot.window,
                               "role": handle.get("role", node.role), "name": handle.get("name", node.name)})
    if not answer.get("ok"):
        detail = answer.get("detail") or answer.get("error") or "the program did not accept it"
        return ToolResult.failure(f"{node.ref}: {detail}")
    after = await _front(found)
    note = ("" if before == after else " Note: the front window changed after the action (the program brought a "
            "window forward by itself); tell the user.")
    return ToolResult(f"{done} in the background, without the pointer, the keyboard or the focus.{note} Capture "
                      "again to see the result.")


async def click(context: ToolContext, snapshot, node, confirmed: str) -> ToolResult:
    action = node.click_action
    if not action:
        return ToolResult.failure(NO_ACTION.format(ref=node.ref))
    return await _act(context, snapshot, node, {"op": "act", "kind": "action", "action": action},
                      f"Clicked {node.ref} ({node.role} \"{node.name}\") with its action {action}.{confirmed}")


async def type_into(context: ToolContext, snapshot, node, text: str, shown: str) -> ToolResult:
    if not node.editable:
        return ToolResult.failure(NO_TEXT.format(ref=node.ref))
    return await _act(context, snapshot, node, {"op": "act", "kind": "text", "text": text},
                      f"Typed {shown} into {node.ref} ({node.role} \"{node.name}\")")
