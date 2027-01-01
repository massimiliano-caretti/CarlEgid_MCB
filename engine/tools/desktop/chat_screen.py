"""
take_screenshot in a chat whose Desktop chip is on (DESK chat; chat_desktop.py hands it over). Imported on use only.

  _Masker          privacy.py on the frame BEFORE anything reads it: the password / PIN / one-time-code / card fields of
                   every window shown and the windows of private programs (privacy.EXCLUDED_APPS) are blacked out, in
                   the file itself; where one cannot be placed (no position, a Wayland window with no origin) there is no
                   frame at all (CaptureRefused, the file deleted). Without an accessibility reader nothing can be
                   checked: the result says so
  _MaskedServices  the turn's services with a vision whose describe_path() masks first: take_screenshot's own capture
                   and encoding run unchanged through its public run()
  _fenced()        the analysis, the tree or the capture as untrusted data (injection_guard.fence_external), scanned
                   (untrusted.scan: a notice in the session's journal) and kept as the session's screen data
  no frame kept    DESK-13's minimised history: once the vision model has read it, the frame file is deleted (never
                   attached to the chat, never in a temporary chat's folder either); the result says so
  notes            the owner's notes for the front program (or the captured one) follow the result, once per turn
                   (app_context.py)
"""

from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import os

from engine.core.service_views import SettingsView
from engine.tools.desktop import chat_desktop
from engine.tools.desktop import session as desk
from engine.tools.framework.base import ToolResult

INSIDE: contextvars.ContextVar[bool] = contextvars.ContextVar("carlegid_chat_screen_inside", default=False)


class _Masker:
    """Blacks out the secret fields and private windows of a frame, before anything reads it (privacy.py)."""

    def __init__(self, window: bool):
        self.window = window
        self.done: set[str] = set()
        self.masked = 0
        self.note = ""
        self.front_app = ""                           # the program of the active window (its notes: app_context)

    def _rects(self):
        """(rects on the screen, the frame's origin on the screen); CaptureRefused where one cannot be placed."""
        from types import SimpleNamespace

        from engine.tools.desktop import privacy

        resolver = chat_desktop._resolver()
        resolver.observe()
        try:
            windows = [window for window in resolver._atspi_windows() if window.get("showing", True)]
        except Exception:                             # no reading program here: nothing can be placed nor checked
            windows = []
        if not windows:
            self.note = "secret fields not checked: no accessibility reader here"
        rects: list = []
        front = None
        for window in windows[:8]:
            info = resolver._x11_for(window)
            if window.get("active"):
                front, self.front_app = info, str(window.get("app") or "")
            if privacy.excluded(window.get("app", ""), window.get("title", "")):
                if info is None:
                    raise privacy.CaptureRefused(f"the private program {window.get('app') or window.get('title')} "
                                                 "is on the screen and cannot be placed: no frame")
                rects.append(privacy.Box(info.x, info.y, info.width, info.height))
                continue
            origin = resolver._window_origin(info)
            nodes = []
            for node in resolver._dump(window):
                bounds = node.get("bounds")
                placed = (origin[0] + bounds[0], origin[1] + bounds[1], bounds[2], bounds[3]) \
                    if bounds and origin is not None else None
                nodes.append(SimpleNamespace(role=node.get("role", ""), name=node.get("name", ""), bounds=placed,
                                             secret=node.get("role") == "password text"))
            try:
                rects += privacy.secret_boxes(nodes)
            except privacy.SecretUnplaced as exc:
                raise privacy.CaptureRefused(f"a secret field cannot be masked: no frame ({exc})") from exc
        if self.window:
            if front is None:
                from engine.tools.desktop import x11

                try:
                    front = x11.focused_window()
                except Exception:
                    front = None
            if front is None:
                if rects:
                    raise privacy.CaptureRefused("the front window cannot be placed to mask its secret fields: no "
                                                 "frame")
                return [], (0, 0)
            return rects, (front.x, front.y)
        return rects, (0, 0)

    def mask(self, path) -> None:
        """Blocking: the frame on disk masked in place (once per file)."""
        from engine.tools.desktop import privacy

        key = str(path)
        if key in self.done or not str(path).lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            return
        self.done.add(key)
        rects, (left, top) = self._rects()
        if not rects:
            return
        from PIL import Image

        with Image.open(path) as opened:
            image = opened.convert("RGB")
        drawn = privacy.black_out(image, rects, privacy.Box(left, top, image.width, image.height))
        image.save(path)
        self.masked += drawn


class _MaskedVision:
    def __init__(self, inner, masker: _Masker):
        self._inner, self._masker = inner, masker

    async def describe_path(self, path, *args, **kwargs):
        await asyncio.to_thread(self._masker.mask, path)
        return await self._inner.describe_path(path, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _MaskedServices:
    """The turn's services with a vision that masks the frame first (everything else unchanged)."""

    def __init__(self, inner, masker: _Masker):
        self._inner, self._masker = inner, masker

    @property
    def vision(self):
        return _MaskedVision(self._inner.vision, self._masker)

    def __getattr__(self, name):
        return getattr(self._inner, name)


async def _own_capture(tool, arguments: dict, context) -> ToolResult:
    token = INSIDE.set(True)
    try:
        return await tool.run(arguments, context)
    finally:
        INSIDE.reset(token)


def _fenced(chat: str, session: desk.DesktopSession, output: str, arguments: dict) -> str:
    """The screen's text as untrusted data: fenced, scanned, kept as the session's screen data."""
    from engine.security.guards.injection_guard import OPEN_MARK, fence_external
    from engine.tools.desktop import untrusted

    action = str(arguments.get("action") or "screenshot")
    source = "accessibility" if action in ("tree", "capture") else "screen"
    label = f"desktop {source}: {action}" + (f" {arguments.get('app')}" if arguments.get("app") else "")
    kept = chat_desktop._SCREEN_TEXTS.setdefault(chat, [])
    kept.append(untrusted.ScreenText(output[:chat_desktop.MAX_SCREEN_CHARS], source=source, app=str(arguments.get("app") or "")))
    del kept[:-chat_desktop.MAX_SCREEN_TEXTS]
    phrases = untrusted.scan(output)
    if phrases:
        session.injection_notices.append(untrusted.InjectionNotice(label, tuple(phrases[:5])).as_dict())
        session.journal.write("injection_notice", source=label[:120], phrases=len(phrases))
    return output if OPEN_MARK in output else fence_external(output, label)


async def screenshot(tool, arguments: dict, context) -> ToolResult:
    """take_screenshot with desktop_agent.enabled on (called from its run(); the capture is the tool's own)."""
    chat = getattr(context, "conversation_id", "") or ""             # no chat: the chip is off
    chat_desktop.bind(context)                                       # the chips saved across restarts
    if not desk.chat_on(chat):
        return await _own_capture(tool, arguments, context)          # chip off: today's behaviour
    why = chat_desktop.refusal(chat_desktop.SCREEN_TOOL, context)
    if why:
        return ToolResult.failure(why)
    from engine.tools.desktop import limits

    reached = limits.refusal(chat, chat_desktop._section(context))      # DESK-13: the chat's time / cost limit
    if reached:
        return ToolResult.failure(chat_desktop.NO_SESSION.format(why=reached))
    try:
        session = await chat_desktop.session_for(context)
        session.check_alive()
    except (desk.SessionRefused, desk.SessionEnded) as exc:
        return ToolResult.failure(chat_desktop.NO_SESSION.format(why=str(exc)))
    from engine.tools.desktop import privacy

    masker = _Masker(window=bool(arguments.get("window")))
    seen = dataclasses.replace(context, services=_MaskedServices(context.services, masker))
    try:
        result = await _own_capture(tool, arguments, seen)
        for path in result.files or ():
            await asyncio.to_thread(masker.mask, path)
    except privacy.CaptureRefused as exc:
        for name in masker.done:                      # the unmasked frame is never kept
            try:
                os.unlink(name)
            except OSError:
                pass
        session.journal.write("capture_refused", reason=str(exc)[:160])
        return ToolResult.failure(f"NO FRAME: {exc}. Tell the owner.")
    session.journal.write("observe", what=str(arguments.get("action") or "screenshot"), masked=masker.masked)
    _drop_frames(result)
    if result.ok:
        notes = [f"{masker.masked} secret field(s) or private window(s) blacked out"] if masker.masked else []
        if masker.note:
            notes.append(masker.note)
        result.output = _fenced(chat, session, result.output, arguments) + (f"\n({'; '.join(notes)})" if notes else "")
        from engine.tools.desktop import app_context

        app = str(arguments.get("app") or "") or masker.front_app
        services: SettingsView = context.services          # only the settings (engine/core/service_views)
        result = app_context.attach(chat, result, app, services.settings)
    return result


def _drop_frames(result: ToolResult) -> None:
    """DESK-13: the frames read are deleted, never attached nor kept (the analysis stays)."""
    from engine.tools.framework.base import shell_path

    for path in list(result.files or ()):
        try:
            os.unlink(path)
        except OSError:
            pass
        for shown in (shell_path(str(path)), str(path)):
            result.output = (result.output or "").replace(shown, "(frame not kept)")
    result.files = []
