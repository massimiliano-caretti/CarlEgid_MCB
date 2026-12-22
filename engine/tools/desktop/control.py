"""
Tools to see and control the desktop (X11 session on Linux; Wayland, Windows and macOS through desktop_backends.py).

  - take_screenshot  captures the screen (or only the frontmost window: window_capture.py) and has the vision model
                     describe it; action="tree": the focused window's accessibility tree (Linux AT-SPI) with element
                     refs a1, a2... (accessible_actions.py); action="capture" (agent.desktop_app_capture, off by
                     default): ONE window chosen by app=, alone, with the text its program exposes, its refs acting in
                     the background (app_capture.py, background_input.py)
  - mouse_click      mouse click at pixel coordinates (xdotool), or on an element of the tree (ref)
  - keyboard_type    types some text (xdotool), or into an element of the tree (ref)
  - keyboard_key     presses key combinations, e.g. "ctrl+s" (xdotool)

All of them require the user's permission (configurable in settings.yaml); a click on an element that sends, submits,
buys or logs in always asks the explicit confirmation first. With desktop_agent.enabled on, the chat's Desktop chip and
mode picker decide what they do in that chat (chat_desktop.py: chip off refuses the input tools; chip on runs every call
as a step of the chat's desktop session in guide / simulation / background / direct); off, nothing of it is imported. With desktop_agent.gate_existing_tools on (off by
default) every path (ref, pixel, typing, keys) also goes through the desktop gate and its trusted confirmation
(gated.py, DESK-GATE / DESK-CONFIRM). A stopped call releases every key and button its input program held (DESK-03).
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import time
from datetime import datetime

from engine.core.i18n import msg
from engine.tools.desktop import accessible_actions
from engine.tools.desktop import backends as desktop_backends
from engine.tools.framework.base import PROJECT_FILES, PermissionPlan, Tool, ToolContext, ToolResult, path_note
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import MediaBackends
from engine.core.platform import spawn


XDOTOOL_TIMEOUT_S = 15.0                    # a click or a key combination; typing adds the per-character delay
TYPE_DELAY_MS = 20


async def run_xdotool(*args: str, timeout_s: float = XDOTOOL_TIMEOUT_S) -> tuple[int, str]:
    """Runs xdotool with a timeout (a stuck X server or a hung xdotool never blocks the turn). Typing a character the
    keyboard lacks first binds it for the whole typing (keymap.py, DESK-08: never remapped key by key)."""
    foreign = _foreign_characters(args)
    if not foreign:
        return await _run_xdotool(*args, timeout_s=timeout_s)
    from engine.tools.desktop import keymap

    holding = asyncio.ensure_future(asyncio.to_thread(keymap.hold, foreign))
    try:
        await asyncio.shield(holding)
    except asyncio.CancelledError:
        holding.add_done_callback(lambda _done: keymap.let_go())
        raise
    try:
        return await _run_xdotool(*args, timeout_s=timeout_s)
    finally:
        keymap.let_go()


def _foreign_characters(args: tuple[str, ...]) -> str:
    """The characters outside ASCII an xdotool typing sends: its text, or the U+XXXX keys of a key command."""
    if not args or args[0] not in ("type", "key"):
        return ""
    sent = args[args.index("--") + 1:] if "--" in args else args[1:]
    if args[0] == "type":
        return "".join(char for part in sent for char in part if not char.isascii())
    found = []
    for name in (name for part in sent for combo in part.split() for name in combo.split("+")):
        if len(name) > 4 and name[0] == "U" and all(char in "0123456789ABCDEFabcdef" for char in name[1:]):
            found.append(chr(int(name[1:], 16)))
    return "".join(char for char in found if not char.isascii())


async def _run_xdotool(*args: str, timeout_s: float = XDOTOOL_TIMEOUT_S) -> tuple[int, str]:
    try:
        process = await spawn.start(
            "xdotool", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True,
        )
    except FileNotFoundError:
        return 127, desktop_backends.missing_text()

    def stop() -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)               # the whole group: nothing keeps the pipe open
        except (ProcessLookupError, PermissionError):
            pass

    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        requested = time.monotonic_ns()
        stop()
        await process.wait()
        await _release_after_kill(args, "timeout", requested)
        return 124, f"xdotool did not finish within {timeout_s:.0f}s: stopped"
    except asyncio.CancelledError:
        requested = time.monotonic_ns()
        if process.returncode is None:
            stop()
            await asyncio.shield(process.wait())
            await asyncio.shield(_release_after_kill(args, "turn_stopped", requested))
        raise
    return process.returncode, output.decode(errors="replace")


INPUT_COMMANDS = {"type", "key", "keydown", "keyup", "click", "mousedown", "mouseup", "mousemove"}


async def _release_after_kill(args: tuple[str, ...], source: str, requested_ns: int) -> None:
    """DESK-03, today's tools: an input program killed mid-way (a stopped turn, its time limit) can leave a key or a
    button down, repeated by the X server's autorepeat. Once it is dead every held key and button is released, and only
    then is the stop acknowledged: the release synchronises with the X server first, so a key the server was still
    reading from the dead program lands before "stopped" (engine/tools/desktop/stop.py, imported here only)."""
    if not any(arg in INPUT_COMMANDS for arg in args):
        return
    from engine.tools.desktop import stop as desktop_stop

    record = desktop_stop.StopRecord(source=source, requested_ns=requested_ns)   # acknowledged after the release
    await desktop_stop.release_inputs(record)


def _chat_desktop(context):
    """engine/tools/desktop/chat_desktop.py when desktop_agent.enabled is on (off: None, nothing imported, the tools
    exactly as before)."""
    settings = getattr(getattr(context, "services", None), "settings", None)
    if getattr(getattr(settings, "desktop_agent", None), "enabled", False) is not True:
        return None
    from engine.tools.desktop import chat_desktop

    return chat_desktop


def _gated(context):
    """engine/tools/desktop/gated.py when desktop_agent.gate_existing_tools is on (off: None, nothing imported, the tools
    exactly as before)."""
    settings = getattr(getattr(context, "services", None), "settings", None)
    if not getattr(getattr(settings, "desktop_agent", None), "gate_existing_tools", False):
        return None
    from engine.tools.desktop import gated

    return gated


class TakeScreenshotTool(Tool):
    name = "take_screenshot"
    group = "computer"
    description = "Screenshot described by vision (pixels for mouse_click). Webcam: look_through_camera."
    input_schema = {"type": "object", "properties": {
        "question": {"type": "string", "description": "What to look for"},
        "window": {"type": "boolean", "description": "Front window only"},
        "action": {"type": "string", "enum": ["screenshot", "tree", "capture"],
                   "description": "tree: element refs; capture: app window+text"},
        "app": {"type": "string", "description": "Window title/app"}}}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "capture":
            from engine.tools.desktop.app_capture import permission_summary

            return permission_summary(arguments)
        if arguments.get("action") == "tree":
            return msg("Read the accessibility tree of the focused window (its buttons, fields and texts).")
        if arguments.get("window"):
            return msg("Capture and analyse a screenshot of the window in front.")
        return msg("Capture and analyse a screenshot of the desktop.")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        desk = _chat_desktop(context)
        if desk is not None and not desk.inside():         # the chat's Desktop mode: masked, fenced, journalled
            return await desk.screenshot(self, arguments, context)
        if arguments.get("action") == "tree":
            return await accessible_actions.run_tree(context)
        if arguments.get("action") == "capture":
            from engine.tools.desktop.app_capture import run_capture

            return await run_capture(arguments, context)
        if arguments.get("window"):
            return await self._front_window(arguments, context)
        if "engine.tools.desktop.session" in sys.modules:   # a desktop session may carry the helper (DESK-06)
            from engine.tools.desktop import deskd_screenshot

            fast = await _no_ink(deskd_screenshot.capture(context))
            if fast is not None:
                target, size = fast
                question = str(arguments.get("question") or "") or "Describe in detail what is on the screen."
                question += (f"\n(The screenshot measures {size[0]}x{size[1]} pixels; if positions are needed give "
                             "coordinates in pixels.)")
                return await self._described(context, target, question, "Screenshot saved")
        try:
            import mss
            import mss.tools
        except ImportError:
            return ToolResult.failure("screenshots need the Python package mss in CarlEgid's environment")

        # microseconds in the name: two screenshots of the same second never overwrite each other
        target = context.workspace / "outputs" / f"screenshot_{datetime.now():%Y%m%d_%H%M%S_%f}.png"

        def grab():
            with mss.mss() as grabber:
                return grabber.grab(grabber.monitors[0])          # all the screens together

        try:
            shot = await _no_ink(asyncio.to_thread(grab)) if _ink() is not None else grab()
            mss.tools.to_png(shot.rgb, shot.size, output=str(target))
        except Exception as exc:                   # no graphical session, Wayland without XWayland, macOS permission
            return ToolResult.failure(f"the screen could not be captured: {type(exc).__name__}: {exc}"
                                      + (" (macOS: allow Screen Recording for CarlEgid)" if sys.platform == "darwin" else ""))
        question = str(arguments.get("question") or "") or "Describe in detail what is on the screen."
        question += f"\n(The screenshot measures {shot.size[0]}x{shot.size[1]} pixels; if positions are needed give coordinates in pixels.)"
        return await self._described(context, target, question, "Screenshot saved")

    @staticmethod
    async def _described(context: ToolContext, target, question: str, saved: str) -> ToolResult:
        """The image analysed by the vision model, as the tool's result."""
        services: MediaBackends = context.services
        description = await services.vision.describe_path(target, question)
        return ToolResult(f"{saved}: {target}{path_note(target)}\nAnalysis:\n{description}", files=[target])

    async def _front_window(self, arguments: dict, context: ToolContext) -> ToolResult:
        """Only the frontmost window (engine/tools/desktop/window_capture.py); a clear message where it cannot."""
        from engine.tools.desktop.window_capture import capture_active_window

        target = context.workspace / "outputs" / f"window_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
        outcome = await _no_ink(capture_active_window(target))
        if not outcome.ok:
            return ToolResult.failure(f"the front window could not be captured: {outcome.error} The whole screen: "
                                      "take_screenshot without window.")
        question = str(arguments.get("question") or "") or "Describe in detail what is in this window."
        return await self._described(context, target, question, f"Window screenshot saved ({outcome.backend})")


def _ink():
    return sys.modules.get("engine.tools.desktop.overlay")        # DESK-05 (desktop_agent.overlay): loaded only then


async def _no_ink(grabbing):
    """A frame grabbed with the overlay's ink withdrawn (it never reaches the model); as before without it."""
    ink = _ink()
    return await (ink.fenced(grabbing) if ink is not None else grabbing)


class MouseClickTool(Tool):
    name = "mouse_click"
    project_writes = PROJECT_FILES        # acts in any program, an editor included (delegation/writers.py)
    group = "computer"
    description = "Clicks at screen pixel (x, y) or on a tree ref; see take_screenshot."
    input_schema = {
        "type": "object",
        "properties": {
            "x": {"type": "integer", "description": "px"},
            "y": {"type": "integer", "description": "px"},
            "ref": {"type": "string", "description": "Tree ref (a3)"},
            "button": {"type": "string", "description": "left, right, middle (others: left)"},
            "double": {"type": "boolean", "description": "Double click"},
        },
    }
    # A click can trigger any action of the program under the pointer, irreversible ones included
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        plan = accessible_actions.click_plan(arguments, context) if arguments.get("ref") else None
        desk = _chat_desktop(context)
        if desk is not None:
            return desk.permission_plan(self.name, arguments, context, plan)
        gated = _gated(context)
        return gated.permission_plan(self.name, arguments, context, plan) if gated else plan

    def permission_summary(self, arguments: dict) -> str:
        button, x, y = arguments.get("button", "left"), arguments.get("x"), arguments.get("y")
        if arguments.get("double"):
            return msg("Double click ({button} button) at the coordinates ({x}, {y})", button=button, x=x, y=y)
        return msg("Click ({button} button) at the coordinates ({x}, {y})", button=button, x=x, y=y)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        desk = _chat_desktop(context)
        if desk is not None:
            return await desk.run(self.name, arguments, context,
                                  lambda confirmed: self._click(arguments, context, confirmed))
        gated = _gated(context)
        if gated:
            return await gated.run(self.name, arguments, context,
                                   lambda confirmed: self._click(arguments, context, confirmed))
        return await self._click(arguments, context, "")

    async def _click(self, arguments: dict, context: ToolContext, confirmed: str) -> ToolResult:
        if arguments.get("ref"):
            return await accessible_actions.run_click(self.name, arguments, context, preconfirmed=confirmed)
        button = {"left": "1", "middle": "2", "right": "3"}.get(arguments.get("button", "left"), "1")
        repeat = "2" if arguments.get("double") else "1"
        try:
            x, y = int(arguments["x"]), int(arguments["y"])
        except (KeyError, TypeError, ValueError):
            return ToolResult.failure("x and y must be integer pixel coordinates (or give the ref of a tree element)")
        # xdotool on Linux as before; ydotool on Wayland, pyautogui on Windows / macOS (desktop_backends.py)
        code, output = await desktop_backends.click(x, y, button, repeat == "2", XDOTOOL_TIMEOUT_S)
        return ToolResult("Click done" if code == 0 else output, ok=(code == 0))


class KeyboardTypeTool(Tool):
    name = "keyboard_type"
    project_writes = PROJECT_FILES        # acts in any program, an editor included (delegation/writers.py)
    group = "computer"
    description = "Types text in the focused window or a tree ref (keys: keyboard_key)."
    input_schema = {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "Text"},
                       "ref": {"type": "string", "description": "Tree ref (a3)"}},
        "required": ["text"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        plan = accessible_actions.type_plan(arguments, context) if arguments.get("ref") else None
        desk = _chat_desktop(context)
        if desk is not None:
            return desk.permission_plan(self.name, arguments, context, plan)
        gated = _gated(context)
        return gated.permission_plan(self.name, arguments, context, plan) if gated else plan

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return accessible_actions.redact_typed(arguments, context) if arguments.get("ref") else None

    def permission_summary(self, arguments: dict) -> str:
        return msg("Type into the active window:\n\n{text}", text=arguments.get("text", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        desk = _chat_desktop(context)
        if desk is not None:
            return await desk.run(self.name, arguments, context, lambda _confirmed: self._type(arguments, context))
        gated = _gated(context)
        if gated:
            return await gated.run(self.name, arguments, context, lambda _confirmed: self._type(arguments, context))
        return await self._type(arguments, context)

    async def _type(self, arguments: dict, context: ToolContext) -> ToolResult:
        if arguments.get("ref"):
            return await accessible_actions.run_type(self.name, arguments, context)
        text = str(arguments.get("text", ""))
        code, output = await desktop_backends.type_text(text, XDOTOOL_TIMEOUT_S + len(text) * TYPE_DELAY_MS / 1000)
        return ToolResult("Text typed" if code == 0 else output, ok=(code == 0))


class KeyboardKeyTool(Tool):
    name = "keyboard_key"
    project_writes = PROJECT_FILES        # acts in any program, an editor included (delegation/writers.py)
    group = "computer"
    description = "Presses a key or combination in the focused window. Text: keyboard_type."
    input_schema = {
        "type": "object",
        "properties": {"keys": {"type": "string", "description": "xdotool syntax, e.g. 'ctrl+s', 'Escape'"}},
        "required": ["keys"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Press the keys: {keys}", keys=arguments.get("keys"))

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        desk = _chat_desktop(context)
        if desk is not None:
            return desk.permission_plan(self.name, arguments, context, None)
        gated = _gated(context)
        return gated.permission_plan(self.name, arguments, context, None) if gated else None

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        desk = _chat_desktop(context)
        if desk is not None:
            return await desk.run(self.name, arguments, context, lambda _confirmed: self._press(arguments))
        gated = _gated(context)
        if gated:
            return await gated.run(self.name, arguments, context, lambda _confirmed: self._press(arguments))
        return await self._press(arguments)

    async def _press(self, arguments: dict) -> ToolResult:
        code, output = await desktop_backends.press_keys(str(arguments.get("keys", "")), XDOTOOL_TIMEOUT_S)
        return ToolResult("Keys pressed" if code == 0 else output, ok=(code == 0))
