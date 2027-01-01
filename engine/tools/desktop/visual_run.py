"""
DESK-16's visual check, the desktop agent's side: it looks at the window of the app the coding agent started and
answers with a verdict and its evidence (visual_check.py). Imported on use only (the visual handoff of a coding turn,
engine/coding/verification/visual_handoff.py, with desktop_agent.visual_handoff on), never at start-up.

  read only     the accessibility tree of ONE window (atspi_reader "windows" and "dump": a reader that refuses every
                other request, "act" first) and ONE frame of that window's rectangle held in memory (x11_image.py on
                X11). No input of any kind is sent in any mode: no Executor, no backend, no deskd; the window is never
                raised, focused or moved
  modes         simulation (the default) or background, the modes that never touch the owner's pointer, keyboard or
                front window; direct and guide are refused before anything is read. A covered window gives no frame
                (background never raises it): its readability is not verified, never guessed
  the side      everything runs as sides.DESKTOP: a shell command, a program started through the engine's spawn or a
                tool that runs commands or writes files is refused while it runs
  privacy       a program of privacy.EXCLUDED_APPS is never read; a stopped desktop (DESK-03) is not read until the
                owner resumes it; frames stay in memory (VisualVerdict.frames), never written
  journal       visual_check_start / visual_check_end in the desktop agent's journal (data/desktop_agent/journal)
"""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable

from engine.tools.desktop import sides
from engine.tools.desktop import visual_check as vc

READ_OPS = frozenset({"windows", "dump"})
POLL_S = 0.2
MAX_WAIT_S = 60.0
NOT_IN_MODE = ("a visual check runs in simulation or background mode only: direct control (and guide) are never used "
               "for it, nothing was read")


class ReadOnlyReader:
    """The AT-SPI reader of a visual check: windows and dump only. Anything else (an element's action, a text set)
    is refused here, before it reaches the reading program."""

    def __init__(self, reader):
        self._reader = reader
        self.refused: list[str] = []

    def call(self, request: dict) -> dict:
        operation = str(request.get("op") or "")
        if operation not in READ_OPS:
            self.refused.append(operation)
            raise sides.SideRefused(f"refused: the visual check only reads ({operation!r} is not a read)")
        return self._reader.call(request)


Locate = Callable[[str, int | None], tuple | None]
Grab = Callable[[int, int, int, int], object]


def x11_locate(title: str, pid: int | None) -> tuple | None:
    """(x, y, width, height, screen width, screen height, programs covering it) of the one X11 top-level window with
    this title (the pid narrows several), None when there is no X11 or not exactly one."""
    import os

    if not os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        from engine.tools.desktop import x11_image, x11_screen

        windows = [info for info in x11_screen.top_levels() if info.title == title]
        if len(windows) > 1 and pid is not None:
            windows = [info for info in windows if info.pid == pid] or windows
        if len(windows) != 1:
            return None
        info = windows[0]
        located = x11_screen.locate_window(info.window)
        covering = located[1] if located is not None else ()
        return (info.x, info.y, info.width, info.height, *x11_image.screen_size(), tuple(covering))
    except Exception:                                     # no libX11, a window that vanished
        return None


def x11_grab(x: int, y: int, width: int, height: int):
    from engine.tools.desktop import x11_image

    return x11_image.grab(x, y, width, height)


def _journal(settings, folder: Path | None):
    from engine.tools.desktop.session_journal import Journal

    base = folder if folder is not None else Path(settings.paths.data_dir) / "desktop_agent" / "journal"
    return Journal(base, f"visual-{uuid.uuid4().hex[:12]}")


def _window_size(nodes: list[dict]) -> tuple[int, int]:
    """Without X11: the extent of the window's own top-level children (window coordinates)."""
    tops = [node["bounds"] for node in nodes if node.get("bounds") and len(node.get("path") or []) == 3]
    return (max((b[0] + b[2] for b in tops), default=0), max((b[1] + b[3] for b in tops), default=0))


async def _window(reader: ReadOnlyReader, request: vc.VisualRequest, clock) -> tuple[dict | None, str]:
    """The one window whose title holds request.window (the started pid only narrows several), waited for up to
    wait_s."""
    deadline = clock() + min(max(0.0, request.wait_s), MAX_WAIT_S)
    wanted = request.window.casefold()
    while True:
        answer = await asyncio.to_thread(reader.call, {"op": "windows"})
        found = [window for window in answer.get("windows") or [] if wanted in str(window.get("title", "")).casefold()]
        if len(found) > 1 and request.pid is not None:  # the started process narrows it (its children may own it)
            found = [window for window in found if window.get("pid") == request.pid] or found
        if len(found) == 1:
            return found[0], ""
        if len(found) > 1:
            return None, f"{len(found)} windows match \"{request.window}\": never guessed"
        if answer.get("error") and clock() >= deadline:
            return None, f"the accessibility tree cannot be read: {answer.get('detail') or answer['error']}"
        if clock() >= deadline:
            return None, f"no window \"{request.window}\" appeared within {request.wait_s:g} s"
        await asyncio.sleep(POLL_S)


async def run_visual_check(settings, request: vc.VisualRequest, *, reader=None, locate: Locate | None = None,
                           grab: Grab | None = None, env: dict | None = None, journal_folder: Path | None = None,
                           clock: Callable[[], float] = time.perf_counter) -> vc.VisualVerdict:
    """The desktop agent's check of one window: never raises for what it finds, never sends input."""
    with sides.as_side(sides.DESKTOP):
        return await _run(settings, request, reader, locate, grab, env, journal_folder, clock)


async def _run(settings, request, reader, locate, grab, env, journal_folder, clock) -> vc.VisualVerdict:
    started = clock()
    verdict = vc.VisualVerdict(vc.REFUSED, request.mode, request.window)
    if request.mode not in (vc.SIMULATION, vc.BACKGROUND):
        verdict.why = NOT_IN_MODE
        return verdict
    if not getattr(getattr(settings, "desktop_agent", None), "enabled", False):
        verdict.why = "the desktop agent is off (desktop_agent.enabled)"
        return verdict
    from engine.tools.desktop import privacy
    from engine.tools.desktop import stop as desktop_stop
    from engine.tools.desktop.session_claim import desktop_identity

    if desktop_stop.switch_for(desktop_identity(env)).tripped is not None:
        verdict.why = "this desktop was stopped: the owner resumes it from a chat's Desktop chip"
        return verdict
    journal = _journal(settings, journal_folder)
    journal.write("visual_check_start", mode=request.mode, window=request.window[:120], checks=len(request.checks),
                  task=request.task[:200])
    own_reader = reader is None
    if own_reader:
        from engine.tools.desktop.target_reading import ReaderClient

        reader = ReaderClient()
    guarded = ReadOnlyReader(reader)
    try:
        await _look(verdict, request, guarded, locate or x11_locate, grab or x11_grab, privacy, clock)
    except sides.SideRefused as exc:
        verdict.status, verdict.why = vc.REFUSED, str(exc)
    except Exception as exc:                              # a reader or a capture that broke: no verdict, never a pass
        verdict.status, verdict.why = vc.NOT_VERIFIED, f"the check could not finish: {type(exc).__name__}: {exc}"
    finally:
        if own_reader:
            close = getattr(reader, "close", None)
            if close is not None:
                close()
        verdict.ms["total"] = round((clock() - started) * 1000, 1)
        journal.write("visual_check_end", verdict=verdict.status, findings=len(verdict.findings),
                      checked=verdict.checked, ms=verdict.ms.get("total"), why=verdict.why[:200])
        journal.write("session_end", reason=f"visual check {verdict.status}")
    return verdict


async def _look(verdict, request, reader: ReadOnlyReader, locate, grab, privacy, clock) -> None:
    mark = clock()
    window, why = await _window(reader, request, clock)
    verdict.ms["window"] = round((clock() - mark) * 1000, 1)
    if window is None:
        verdict.status, verdict.why = vc.NOT_VERIFIED, why
        return
    verdict.window = title = str(window.get("title") or "")
    if privacy.excluded(str(window.get("app") or ""), title):
        verdict.status, verdict.why = vc.REFUSED, "a private program (privacy.EXCLUDED_APPS) is never read"
        return
    mark = clock()
    dumped = await asyncio.to_thread(reader.call, {"op": "dump", "path": window["path"], "title": title,
                                                   "bounds": True, "max_text": 20000})
    verdict.ms["tree"] = round((clock() - mark) * 1000, 1)
    if dumped.get("error"):
        verdict.status, verdict.why = vc.NOT_VERIFIED, f"the window's elements cannot be read: {dumped['error']}"
        return
    nodes = list(dumped.get("nodes") or [])
    mark = clock()
    placed = await asyncio.to_thread(locate, title, request.pid or window.get("pid") or None)
    frame, screen_box, undecided = None, None, []
    if placed is not None:
        x, y, width, height, screen_w, screen_h, covering = placed
        size, screen_box = (width, height), (x, y, screen_w, screen_h)
        if covering:
            undecided.append(f"the window is covered by {', '.join(covering[:3])}: a check never raises it")
        else:
            frame = await asyncio.to_thread(grab, x, y, width, height)
    else:
        size = _window_size(nodes)
    verdict.ms["frame"] = round((clock() - mark) * 1000, 1)
    if frame is not None:
        verdict.frames.append(frame)                      # memory only
    mark = clock()
    findings, decided, more = vc.evaluate(request.checks, nodes, size, frame, screen_box)
    verdict.ms["analysis"] = round((clock() - mark) * 1000, 1)
    verdict.findings, verdict.checked = findings, decided
    undecided += more if not findings else []
    verdict.status = vc.verdict_status(findings, undecided)
    verdict.why = "; ".join(undecided)[:600] if verdict.status == vc.NOT_VERIFIED else ""


def port(settings, **options) -> Callable[[vc.VisualRequest], Awaitable[vc.VisualVerdict]]:
    """What the coding side holds: one callable that takes a request (data) and returns a verdict (data)."""
    async def check(request: vc.VisualRequest) -> vc.VisualVerdict:
        return await run_visual_check(settings, request, **options)
    return check
