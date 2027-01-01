"""
The capture stream's backends on X11 and in the browser, and the secret fields read from the accessibility tree
(DESK-06; capture_stream.py has the stream, screen_portal.py the GNOME Wayland backend). Imported on use only.

  DeskdBackend       the session's carlegid-deskd: MIT-SHM of the scope's rectangle into the shared ring, DAMAGE for
                     "unchanged", the helper's own layout generation (a resolution change is seen on the grab's trip)
  X11Backend         X11 without the helper: mss (XGetImage) of the rectangle, else ImageMagick's import; changes
                     found by comparing with the previous grab of the same rectangle
  BrowserBackend     frames the web interface's screen sharing pushes (never actionable)
  AccessibleSecrets  secrets(box) for privacy.PrivateCapture: the password / PIN / one-time-code / card fields of
                     every accessible window overlapping the box, placed on the screen with X11
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from types import SimpleNamespace

from engine.tools.desktop.capture_stream import (BROWSER, DESKD, STALE_GEN, X11, Backend, Generations, Grab, Layout,
                                                 Monitor)
from engine.tools.desktop.privacy import Box, CaptureRefused, CaptureScope, Located, SecretUnplaced


def x11_layout(generations: Generations, extra=()) -> Layout:
    """The X11 screen's layout now (x11_screen.screen_layout): scale 1 everywhere (X11 coordinates are pixels)."""
    from engine.tools.desktop import x11_screen

    (width, height), found = x11_screen.screen_layout()
    monitors = tuple(Monitor(item.name, Box(item.x, item.y, item.width, item.height), 1.0,
                             round(item.width / (item.mm_width / 25.4), 1) if item.mm_width > 0 else 0.0, item.primary)
                     for item in found)
    return Layout(generations.of(((width, height), monitors, tuple(extra))), Box(0, 0, width, height), monitors)



def _x11_window(scope: CaptureScope) -> Located | None:
    from engine.tools.desktop import x11_screen

    found = x11_screen.locate_window(int(scope.window or 0))
    if found is None:
        return None
    info, covering = found
    if scope.pid and info.pid and info.pid != scope.pid:
        return None                                   # the id was reused by another program: not the chosen window
    return Located(Box(info.x, info.y, info.width, info.height), app=info.app, title=info.title, covered_by=covering)


class DeskdBackend(Backend):
    """The session's carlegid-deskd: MIT-SHM straight into the shared ring, DAMAGE for "unchanged"."""

    name = DESKD

    def __init__(self, client):
        self.client = client
        self.generations = Generations()
        self._helper_gen = 0

    async def layout(self) -> Layout:
        return await asyncio.to_thread(x11_layout, self.generations)

    def locate_window(self, scope: CaptureScope) -> Located | None:
        return _x11_window(scope)

    def paused(self) -> bool:
        return bool(self.client.paused)

    async def grab(self, box: Box, force: bool, layout: Layout) -> Grab | None:
        from engine.tools.desktop import frame_encode

        started = time.perf_counter_ns()
        result = await self.client.capture(force=force, region=(box.x, box.y, box.width, box.height))
        if not hasattr(result, "slot"):
            if hasattr(result, "status"):             # refused (off the screen, larger than the ring) or failed
                return await self._stale_or_raise(layout, box,
                                                  f"the desktop helper refused the capture: {result.describe()}")
            return None                               # UNCHANGED
        try:
            image = frame_encode.to_image(self.client.frame_view(result), result.width, result.height, result.stride)
        finally:
            await self.client.frame_done(result)
        generation = layout.generation
        if result.layout_gen != self._helper_gen:     # the helper saw the screen change: this frame is not trusted
            first = self._helper_gen == 0
            self._helper_gen = result.layout_gen
            if not first:
                self.generations.bump()
                generation = STALE_GEN
        dx, dy, dw, dh = result.dirty
        return Grab(image, Box(result.x, result.y, result.width, result.height), 1.0, generation,
                    Box(dx, dy, dw, dh), (time.perf_counter_ns() - started) / 1e6)


def _changed(previous, current) -> tuple[int, int, int, int] | None:
    """(x, y, width, height) of what differs between two same-sized pictures (picture pixels); None = identical."""
    import numpy

    if previous is None or previous.size != current.size:
        return (0, 0, current.size[0], current.size[1])
    a, b = numpy.asarray(previous), numpy.asarray(current)
    diff = numpy.any(a != b, axis=2)
    rows, cols = numpy.flatnonzero(diff.any(axis=1)), numpy.flatnonzero(diff.any(axis=0))
    if rows.size == 0:
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1] - cols[0] + 1), int(rows[-1] - rows[0] + 1)


class X11Backend(Backend):
    """X11 without the helper: mss (XGetImage) of the rectangle, else ImageMagick's import; changes found by
    comparing with the previous grab of the same rectangle."""

    name = X11

    def __init__(self):
        self.generations = Generations()
        self._last: dict[Box, object] = {}

    async def layout(self) -> Layout:
        return await asyncio.to_thread(x11_layout, self.generations)

    def locate_window(self, scope: CaptureScope) -> Located | None:
        return _x11_window(scope)

    @staticmethod
    def _grab_now(box: Box):
        from PIL import Image

        try:
            import mss
        except ImportError:
            mss = None
        if mss is not None:
            with mss.mss() as grabber:
                shot = grabber.grab({"left": box.x, "top": box.y, "width": box.width, "height": box.height})
                return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if not shutil.which("import"):
            raise CaptureRefused("no X11 capture here: install mss in CarlEgid's environment or ImageMagick")
        import io

        done = subprocess.run(["import", "-silent", "-window", "root", "-crop",
                               f"{box.width}x{box.height}+{box.x}+{box.y}", "+repage", "png:-"],
                              capture_output=True, timeout=15)
        if done.returncode != 0:
            raise CaptureRefused(f"import failed: {done.stderr.decode(errors='replace')[:200]}")
        return Image.open(io.BytesIO(done.stdout)).convert("RGB")

    async def grab(self, box: Box, force: bool, layout: Layout) -> Grab | None:
        started = time.perf_counter_ns()
        try:
            image = await asyncio.to_thread(self._grab_now, box)
        except CaptureRefused:
            raise
        except Exception as exc:                      # XGetImage outside a screen that just shrank, a lost display
            return await self._stale_or_raise(layout, box, f"the X11 capture failed: {type(exc).__name__}: {exc}")
        changed = await asyncio.to_thread(_changed, None if force else self._last.get(box), image)
        self._last = {box: image}                     # one rectangle kept: memory stays bounded
        if changed is None:
            return None
        x, y, width, height = changed
        return Grab(image, box, 1.0, layout.generation, Box(box.x + x, box.y + y, width, height),
                    (time.perf_counter_ns() - started) / 1e6)


class BrowserBackend(Backend):
    """Frames the web interface's screen sharing pushes (getDisplayMedia): the universal fallback. Their coordinates
    are the shared surface's (a window, a tab, a screen the owner picked in the browser), so they are never actionable."""

    name = BROWSER
    actionable = False

    def __init__(self):
        self.generations = Generations()
        self._image = None
        self._fed = 0
        self._taken = 0

    def feed(self, image) -> None:
        self._image = image
        self._fed += 1

    async def layout(self) -> Layout:
        if self._image is None:
            raise CaptureRefused("no shared screen yet: start screen sharing in the web interface")
        width, height = self._image.size
        surface = Box(0, 0, width, height)
        return Layout(self.generations.of((width, height)), surface, (Monitor("shared", surface),))

    def locate_window(self, scope: CaptureScope) -> Located | None:
        return None if self._image is None else Located(Box(0, 0, *self._image.size), title="shared surface")

    async def grab(self, box: Box, force: bool, layout: Layout) -> Grab | None:
        if self._image is None or (self._fed == self._taken and not force):
            return None
        self._taken = self._fed
        image = self._image.crop((box.x, box.y, box.x + box.width, box.y + box.height))
        return Grab(image, box, 1.0, layout.generation, box)


class AccessibleSecrets:
    """secrets(box) for PrivateCapture: the password / PIN / one-time-code / card fields of every accessible window
    overlapping the box, in screen coordinates (window-relative AT-SPI boxes placed with the X11 window's origin).
    A secret field in a window that cannot be placed raises SecretUnplaced: no frame. Without an accessibility reader
    nothing is known, and nothing is masked (said in docs/DESKD.md)."""

    def __init__(self, reader=None):
        if reader is None:
            from engine.tools.desktop.target_reading import ReaderClient

            reader = ReaderClient()
        self.reader = reader

    def close(self) -> None:
        closing = getattr(self.reader, "close", None)
        if closing is not None:
            closing()

    def __call__(self, box: Box) -> list[Box]:
        from engine.tools.desktop import privacy, x11_screen

        if not self.reader.where():
            return []
        answer = self.reader.call({"op": "windows"})
        if answer.get("error"):
            return []
        placed = x11_screen.top_levels()
        rects: list[Box] = []
        for window in answer.get("windows") or []:
            if not window.get("showing"):
                continue
            same = [info for info in placed if info.title == window.get("title")
                    and (not window.get("pid") or not info.pid or info.pid == window.get("pid"))]
            if len(same) == 1 and Box(same[0].x, same[0].y, same[0].width, same[0].height).intersect(box) is None:
                continue                              # wholly outside the scope: nothing of it is in the frame
            dump = self.reader.call({"op": "dump", "path": window["path"], "title": window.get("title", ""),
                                     "bounds": True, "max_text": 1})
            nodes = [SimpleNamespace(role=node.get("role", ""), name=node.get("name", ""), bounds=node.get("bounds"))
                     for node in dump.get("nodes") or []]
            secret = privacy.secret_boxes([node for node in nodes if node.bounds]) if nodes else []
            unplaced = [node for node in nodes if not node.bounds]
            if unplaced:
                privacy.secret_boxes(unplaced)        # raises SecretUnplaced if one of them is a secret field
            if not secret:
                continue
            if len(same) != 1:
                raise SecretUnplaced(f"the window \"{window.get('title', '')[:40]}\" cannot be placed on the screen")
            rects += [Box(same[0].x + rect.x, same[0].y + rect.y, rect.width, rect.height) for rect in secret]
        return rects
