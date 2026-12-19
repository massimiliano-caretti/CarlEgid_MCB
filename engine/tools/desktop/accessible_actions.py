"""
The desktop tools on the accessibility tree (engine/tools/desktop/accessibility.py):

  run_tree()                    take_screenshot(action="tree"): the focused window's elements with refs a1, a2...
  click_plan() / run_click()    mouse_click(ref): the element's own action, or the centre of its bounds (X11)
  type_plan() / run_type()      keyboard_type(ref, text): the element's text, or focus + the keyboard backend

The permission policies are the desktop tools' own (ask). A click that would send, submit, buy, pay, book, delete or
log in always gets the explicit confirmation (full access and "always allow" do not apply; automations cannot confirm
it); a password field (or a card number / IBAN) is typed only with a value the user wrote in this turn, after its own
dialog. Network users and chats without computer access never get any of it.
"""

from __future__ import annotations

import asyncio

from engine.core.i18n import localization_fields, mark, msg
from engine.core.service_views import PermissionsSandbox
from engine.integrations.browser.safety import provided_by_user, sensitive_text
from engine.tools.desktop import accessibility
from engine.tools.desktop import backends as desktop_backends
from engine.tools.desktop import background_input
from engine.tools.framework.base import PermissionPlan, ToolContext, ToolResult, truncate
from engine.tools.web.browser_views import CONFIRM_TITLES

ACTION_TIMEOUT_S = 15.0
SECRET_MASK = "••••••"
TEXT_ROLES = {"text", "entry", "password text", "terminal", "paragraph", "editbar", "spin button", "combo box"}
CONFIRM_WARNING = mark("This desktop action can send data, spend money or change an account. Check the window, the "
                       "element and the text below: CarlEgid never confirms it on its own.")
NOT_HERE = ("desktop control is not available here: it needs computer access and it is never available to users "
            "connected from the network")
NO_TREE = "no element {ref} in the last accessibility tree of this chat: take_screenshot(action=\"tree\") first"
REFUSED_NOT_CONFIRMED = ("the user did NOT confirm this desktop action ({what}). Do not retry it or work around it "
                         "(no other click or key that does the same): tell the user what you wanted to do.")
REFUSED_NOT_CONFIRMABLE = ("DESKTOP ACTION REFUSED ({what}): sending, submitting, buying or logging in runs only after "
                           "the user confirms it in the CarlEgid window, which is not possible here. Tell the user what "
                           "is ready so they can finish it themselves.")
REFUSED_SECRET = ("REFUSED: {ref} is a password field (or the text is card / bank data). CarlEgid types such values "
                  "only when the user wrote that exact value in their message of this turn: ask them to type it "
                  "themselves or to write it in their next message.")


def _services(context: ToolContext) -> PermissionsSandbox:
    """The narrow view these actions need: the permissions and the settings."""
    return context.services


async def _blocking(function, *args):
    """AT-SPI calls are blocking D-Bus calls: in a worker thread, bounded."""
    return await asyncio.wait_for(asyncio.to_thread(function, *args), timeout=accessibility.TREE_TIMEOUT_S)


def _not_here(context: ToolContext) -> str | None:
    return NOT_HERE if context.restricted or not context.computer_access else None


def _lookup(arguments: dict, context: ToolContext):
    snapshot = accessibility.recall(context.conversation_id)
    ref = str(arguments.get("ref") or "").strip()
    return snapshot, (snapshot.node(ref) if snapshot is not None and ref else None)


# --------------------------------------------------------------------------- #
# The tree
# --------------------------------------------------------------------------- #

async def run_tree(context: ToolContext) -> ToolResult:
    refusal = _not_here(context)
    if refusal:
        return ToolResult.failure(refusal)
    backend = accessibility.get_backend()
    if isinstance(backend, str):
        return ToolResult.failure(backend)
    try:
        snapshot = await _blocking(accessibility.snapshot_tree, backend)
    except asyncio.TimeoutError:
        return ToolResult.failure(f"the accessibility tree did not answer within {accessibility.TREE_TIMEOUT_S:.0f}s: "
                                  "use take_screenshot and mouse_click with x, y")
    except Exception as exc:                          # the AT-SPI bus gone, a program that vanished meanwhile...
        return ToolResult.failure(f"the accessibility tree could not be read ({type(exc).__name__}: {exc}). "
                                  f"{accessibility.NO_WINDOW}")
    if snapshot is None:
        return ToolResult.failure(accessibility.NO_WINDOW)
    accessibility.remember(context.conversation_id, snapshot)
    limit = int(getattr(_services(context).settings.agent, "max_tool_output_chars", 12000) or 12000)
    return ToolResult(truncate(accessibility.format_tree(snapshot), limit))


# --------------------------------------------------------------------------- #
# Click on an element
# --------------------------------------------------------------------------- #

def _click_summary(node, window: str) -> str:
    return msg("Click {role} \"{name}\" in the window \"{window}\"", role=node.role, name=node.name or node.ref,
               window=window)


def _background_summary(snapshot, summary: str) -> str:
    """A captured window's ref acts in the background: the dialog says so first."""
    return f"{msg(background_input.SUMMARY_NOTE)}\n\n{summary}" if snapshot.background else summary


def click_plan(arguments: dict, context: ToolContext) -> PermissionPlan | None:
    snapshot, node = _lookup(arguments, context)
    if node is None or background_input.refusal(context, snapshot):
        return PermissionPlan(skip=True)              # run() refuses without acting
    summary = _background_summary(snapshot, _click_summary(node, snapshot.window))
    if accessibility.commit_kind(node, snapshot.window):
        return PermissionPlan(confirms_itself=True, summary=summary)
    return PermissionPlan(summary=summary)


def confirmation_preview(kind: str, node, window: str) -> dict:
    title = msg(CONFIRM_TITLES.get(kind) or CONFIRM_TITLES["submit"], site=window or "the desktop")
    lines = [f"Window: {window}", f"Element: {node.role} \"{node.name}\" ({node.ref})"]
    if node.actions:
        lines.append(f"Its actions: {', '.join(node.actions[:4])}")
    warning = msg(CONFIRM_WARNING)
    item = {"kind": "desktop", "command": f"click {node.role} \"{node.name}\" @ {window}"[:200], "title": title,
            **localization_fields(title), "severity": "full", "lines": lines, "count": len(lines), "size": None}
    return {"kind": "desktop", "severity": "full", "items": [item], "warning": warning,
            **localization_fields(warning, "warning_")}


async def _confirmed(tool_name: str, arguments: dict, context: ToolContext, kind: str, node, window: str) -> str | None:
    """None = the user confirmed; otherwise the refusal for the model."""
    from engine.security.permissions.permission_manager import CONFIRMED, DENIED

    permissions = _services(context).permissions
    if hasattr(permissions, "take_deferred"):
        permissions.take_deferred(context.conversation_id, tool_name, arguments)     # this dialog replaces the normal one
    what = f"{kind} in \"{window}\": {node.role} \"{node.name}\""
    if not hasattr(permissions, "confirm_destructive"):
        return REFUSED_NOT_CONFIRMABLE.format(what=what)
    outcome = await permissions.confirm_destructive(context.conversation_id, tool_name, arguments,
                                                    _click_summary(node, window),
                                                    confirmation_preview(kind, node, window), context.emit)
    if outcome == CONFIRMED:
        return None
    return (REFUSED_NOT_CONFIRMED if outcome == DENIED else REFUSED_NOT_CONFIRMABLE).format(what=what)


async def run_click(tool_name: str, arguments: dict, context: ToolContext, preconfirmed: str = "") -> ToolResult:
    """preconfirmed: the desktop gate's trusted confirmation was already given for this very call (gated.py)."""
    refusal = _not_here(context)
    if refusal:
        return ToolResult.failure(refusal)
    snapshot, node = _lookup(arguments, context)
    if node is None:
        return ToolResult.failure(NO_TREE.format(ref=arguments.get("ref")))
    if background_input.refusal(context, snapshot):
        return ToolResult.failure(background_input.refusal(context, snapshot))
    kind = accessibility.commit_kind(node, snapshot.window) or preconfirmed
    if kind and not preconfirmed:
        refusal = await _confirmed(tool_name, arguments, context, kind, node, snapshot.window)
        if refusal:
            return ToolResult.failure(refusal)
    confirmed = f" The user confirmed: {kind}." if kind else ""
    if snapshot.background:                           # a captured window: its own action only (background_input.py)
        return await background_input.click(context, snapshot, node, confirmed)
    action = node.click_action
    if action:
        # The element's own action. When it fails it is never repeated by position: the first attempt may have acted
        # (a second click could send twice)
        try:
            done = await _blocking(snapshot.backend.do_action, node.handle, action)
        except Exception as exc:                      # the element went away, the program stopped answering
            return ToolResult.failure(f"the action {action} of {node.ref} failed ({type(exc).__name__}): take a new tree")
        if not done:
            return ToolResult.failure(f"the action {action} of {node.ref} did not run: take a new tree")
        return ToolResult(f"Clicked {node.ref} ({node.role} \"{node.name}\") with its action {action}.{confirmed} "
                          "Take a new tree to see the result.")
    if accessibility.wayland_session():
        return ToolResult.failure(f"{node.ref} has no AT-SPI action, and on Wayland its position is not a reliable "
                                  "screen position: use take_screenshot and mouse_click with x, y")
    centre = node.centre()
    if centre is None:
        return ToolResult.failure(f"{node.ref} has no action and no position on the screen")
    code, output = await desktop_backends.click(centre[0], centre[1], "1", False, ACTION_TIMEOUT_S)
    if code != 0:
        return ToolResult.failure(output)
    return ToolResult(f"Clicked {node.ref} at its centre ({centre[0]}, {centre[1]}).{confirmed} "
                      "Take a new tree to see the result.")


# --------------------------------------------------------------------------- #
# Type into an element
# --------------------------------------------------------------------------- #

def _secret(node, text: str) -> bool:
    return bool(node.secret or sensitive_text(text))


def _type_summary(node, window: str, text: str) -> str:
    shown = SECRET_MASK if _secret(node, text) else text
    return msg("Type into {role} \"{name}\" in the window \"{window}\":\n\n{text}", role=node.role,
               name=node.name or node.ref, window=window, text=shown)


def type_plan(arguments: dict, context: ToolContext) -> PermissionPlan | None:
    snapshot, node = _lookup(arguments, context)
    if node is None or background_input.refusal(context, snapshot):
        return PermissionPlan(skip=True)
    text = str(arguments.get("text") or "")
    summary = _background_summary(snapshot, _type_summary(node, snapshot.window, text))
    return PermissionPlan(confirms_itself=True, summary=summary) if _secret(node, text) else PermissionPlan(summary=summary)


def redact_typed(arguments: dict, context: ToolContext) -> dict | None:
    text = str(arguments.get("text") or "")
    _, node = _lookup(arguments, context)
    if text and ((node is not None and node.secret) or sensitive_text(text)):
        return {**arguments, "text": SECRET_MASK}
    return None


async def run_type(tool_name: str, arguments: dict, context: ToolContext) -> ToolResult:
    from engine.tools.web.browser import turn_user_texts

    refusal = _not_here(context)
    if refusal:
        return ToolResult.failure(refusal)
    snapshot, node = _lookup(arguments, context)
    if node is None:
        return ToolResult.failure(NO_TREE.format(ref=arguments.get("ref")))
    if background_input.refusal(context, snapshot):
        return ToolResult.failure(background_input.refusal(context, snapshot))
    text = str(arguments.get("text") or "")
    if not node.editable and node.role not in TEXT_ROLES:
        return ToolResult.failure(f"{node.ref} is a {node.role}, not a text field: use mouse_click(ref)")
    if _secret(node, text):
        if not provided_by_user(text, turn_user_texts(context)):
            return ToolResult.failure(REFUSED_SECRET.format(ref=node.ref))
        permissions = _services(context).permissions
        if hasattr(permissions, "take_deferred"):
            permissions.take_deferred(context.conversation_id, tool_name, arguments)
        allowed = await permissions.request(context.conversation_id, tool_name, arguments,
                                            _type_summary(node, snapshot.window, text), context.emit, force_ask=True,
                                            always_ask=True, destructive_checked=True,
                                            shown_arguments={**arguments, "text": SECRET_MASK})
        if not allowed:
            return ToolResult.failure("the user DENIED the permission for this action. Do not retry it.")
    shown = SECRET_MASK if _secret(node, text) else f"\"{text[:80]}\""
    if snapshot.background:                           # a captured window: its text contents only, never the focus
        return await background_input.type_into(context, snapshot, node, text, shown)
    try:
        if node.editable and await _blocking(snapshot.backend.set_text, node.handle, text):
            return ToolResult(f"Typed {shown} into {node.ref} ({node.role} \"{node.name}\").")
        await _blocking(snapshot.backend.focus, node.handle)
    except Exception as exc:
        return ToolResult.failure(f"{node.ref} could not take the text ({type(exc).__name__}): take a new tree")
    code, output = await desktop_backends.type_text(text, ACTION_TIMEOUT_S + len(text) * desktop_backends.TYPE_DELAY_MS / 1000)
    if code != 0:
        return ToolResult.failure(output)
    return ToolResult(f"Focused {node.ref} and typed {shown}.")
