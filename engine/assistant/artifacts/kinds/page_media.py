"""
Pictures and videos of a rendered artifact page, for the png and mp4 exports (the infographic's picture, the
"Animation" video of a page or an SVG), taken by the headless Chrome / Chromium already on this computer (never
installed here; the browser pdf.py and slides_png.py use) through Playwright.

  missing_browser()                        None, or why no picture can be made
  page_png(files, filename, width, widen)  ExportResult: the whole page as one PNG (widened until the `widen` box
                                           needs no sideways scroll: a timeline's axis)
  page_png_framed(files, filename, w, h)   ExportResult: the whole page in a w x h PNG (a square or a story for
                                           social posts): scaled down with CSS zoom until it fits, centred
  page_png_top(files, filename, w, max_h)  ExportResult: the top of the page, what a reader sees first (a look)
  page_mp4(files, filename, seconds, fps)  ExportResult: the page's animation as an H.264 MP4 (ffmpeg encodes it)
  with_audio(video, wav)                   (the MP4 with the WAV as its sound track, None) or (None, why not): ffmpeg
                                           copies the picture and encodes the sound as AAC (MP3 when AAC fails)

`files` {path: bytes} are written to a private temporary folder and the browser opens its index.html: no network
(every request outside that folder is refused, the context is offline), a throw-away profile, a time limit.

The video is made frame by frame on a virtual clock, so it is smooth whatever the computer's speed: the page's timers,
requestAnimationFrame and Date run on Playwright's clock, its CSS animations and transitions (document.getAnimations)
and SVG animations (pauseAnimations / setCurrentTime) are set to each frame's time. The length is the longest finite
animation (one cycle of an endless one), DEFAULT_SECONDS when only scripts move, at most MAX_SECONDS. A page where
nothing moves gives a clear message (the png export suits it) instead of a still video. With tour=True (a page longer
than the video, the infographic) the entrance is followed by a steady scroll to the bottom and a still end, so the
video shows the whole page (at most MAX_TOUR_SECONDS; a short page still holds its end for HOLD_SECONDS). With
relative=True (a page whose script starts animations later, the explanation's steps) each animation runs from the
frame it first appears in rather than from the page's start; `limit` lets such a page record longer than
MAX_SECONDS (the explanation: every step, kinds/explainer.py). The AI-generated mark is written by the export route
(engine/storage/ai_mark.py), like every exported media file.
"""

from __future__ import annotations

import asyncio
import hashlib
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from engine.assistant.artifacts.kinds.base import ExportResult

WIDTH, HEIGHT = 1280, 720
FPS = 24
DEFAULT_SECONDS = 4.0
MAX_SECONDS = 12.0
MAX_TOUR_SECONDS = 30.0
SCROLL_PX_PER_SECOND = 320
PAUSE_SECONDS, HOLD_SECONDS = 0.6, 1.5
MAX_PNG_HEIGHT = 12_000
MAX_PNG_WIDTH = 12_000
TIMEOUT_S = 150


def time_budget(seconds: float | None) -> float:
    """The time allowed to record or encode a video this long: TIMEOUT_S, or 1.5 s per second of video plus 30 s
    (a capture runs at about 0.9 s per second of video: 9.7 s for 10 s, 17.6 s for 20 s, measured 2026-12-16)."""
    return max(float(TIMEOUT_S), 1.5 * float(seconds or 0) + 30.0)
MAX_FILES_BYTES = 64 * 1024 * 1024
NO_BROWSER = ("Pictures and videos of a page need Chrome or Chromium, which is not installed here (CarlEgid never "
              "installs it by itself); the HTML export works without it.")
NO_PLAYWRIGHT = "Pictures and videos of a page need the Python package playwright, which is not installed."
NO_FFMPEG = ("The video export needs ffmpeg, which is not installed here (CarlEgid never installs it by itself): "
             "install ffmpeg from your system's packages, then export again.")
STILL = ("Nothing moves on this page in its first {seconds:g} seconds, so there is no animation to record: the PNG "
         "export gives its picture.")

# the longest animation, in ms: CSS / Web Animations (one cycle of an endless one) and SVG <animate...> elements
_LENGTH = """() => {
  let end = 0;
  for (const animation of document.getAnimations()) {
    const timing = animation.effect && animation.effect.getComputedTiming();
    if (!timing) continue;
    const once = (Number(timing.delay) || 0) + (Number(timing.duration) || 0);
    end = Math.max(end, Number.isFinite(timing.endTime) ? timing.endTime : once);
  }
  for (const element of document.querySelectorAll("animate, animateTransform, animateMotion, set")) {
    try { end = Math.max(end, 1000 * element.getSimpleDuration()); } catch (error) { /* indefinite */ }
  }
  return end;
}"""
# every animation set to the frame's time (ms)
_SEEK = """(at) => {
  for (const animation of document.getAnimations()) {
    try { animation.pause(); animation.currentTime = at; } catch (error) { /* a finished one */ }
  }
  for (const svg of document.querySelectorAll("svg")) {
    if (svg.ownerSVGElement) continue;
    try { svg.pauseAnimations(); svg.setCurrentTime(at / 1000); } catch (error) { /* not animatable */ }
  }
}"""


# the same, each animation from the frame it was first seen in (an animation a script starts later runs whole)
_SEEK_RELATIVE = """(at) => {
  const seen = window.__carlegidSeen || (window.__carlegidSeen = new WeakMap());
  for (const animation of document.getAnimations()) {
    if (!seen.has(animation)) seen.set(animation, at);
    try { animation.pause(); animation.currentTime = at - seen.get(animation); } catch (error) { /* a finished one */ }
  }
  for (const svg of document.querySelectorAll("svg")) {
    if (svg.ownerSVGElement) continue;
    try { svg.pauseAnimations(); svg.setCurrentTime(at / 1000); } catch (error) { /* not animatable */ }
  }
}"""


def _browser() -> str | None:
    from engine.tools.web.headless_browser import find_browser     # lazy: the web tools are a heavy import
    return find_browser()


def _ffmpeg() -> str | None:
    from engine.core.platform.program_paths import which
    return which("ffmpeg")


def missing_browser() -> str | None:
    return None if _browser() else NO_BROWSER


def _written(files: dict[str, bytes], folder: Path) -> Path:
    total = 0
    for path, data in files.items():
        total += len(data)
        target = (folder / path).resolve()
        if total > MAX_FILES_BYTES or not target.is_relative_to(folder.resolve()):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return folder / "index.html"


async def _open(playwright, browser_path: str, page_file: Path, width: int, height: int):
    browser = await playwright.chromium.launch(headless=True, executable_path=browser_path,
                                               args=["--no-first-run", "--disable-extensions", "--disable-gpu",
                                                     "--proxy-server=127.0.0.1:9"])
    context = await browser.new_context(offline=True, service_workers="block", accept_downloads=False,
                                        viewport={"width": width, "height": height}, device_scale_factor=1)
    folder = page_file.parent.resolve().as_uri() + "/"

    async def gate(route):                       # the page's own files only
        if route.request.url.startswith(folder):
            await route.continue_()
        else:
            await route.abort("blockedbyclient")

    await context.route("**/*", gate)
    return browser, context


def _in_thread(factory, timeout: float):
    """The coroutine run in its own thread and event loop: an export may be called from inside a running loop."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(lambda: asyncio.run(asyncio.wait_for(factory(), timeout))).result(timeout=timeout + 10)


def _playwright():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return None
    return async_playwright


def _picture(files: dict[str, bytes], filename: str, width: int, height: int, finish) -> ExportResult:
    """A PNG of the page opened at width x height, every animation at its end; `finish(page)` takes the shot."""
    browser_path, start = _browser(), _playwright()
    if not browser_path:
        return ExportResult(False, message=NO_BROWSER)
    if start is None:
        return ExportResult(False, message=NO_PLAYWRIGHT)

    async def shoot(page_file: Path) -> bytes:
        async with start() as playwright:
            browser, context = await _open(playwright, browser_path, page_file, width, height)
            try:
                page = await context.new_page()
                await page.goto(page_file.as_uri(), wait_until="load")
                await page.evaluate(_SEEK, 10_000_000)             # every animation at its end state
                return await finish(page)
            finally:
                await browser.close()

    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-png-") as name:
        page_file = _written(files, Path(name) / "page")
        try:
            data = _in_thread(lambda: shoot(page_file), TIMEOUT_S)
        except Exception as error:                                 # a browser that would not start or crashed
            return ExportResult(False, message=f"PNG export failed: {str(error).splitlines()[0][:200]}")
    return ExportResult(True, filename, "image/png", data)


def page_png(files: dict[str, bytes], filename: str, width: int = WIDTH, widen: str = "") -> ExportResult:
    """`widen`: a selector of a box that scrolls sideways (a timeline's axis): the page is made wider until the box
    shows all of it (at most MAX_PNG_WIDTH), so the picture holds the whole drawing."""
    async def whole(page) -> bytes:
        wide = width
        for _ in range(4 if widen else 0):
            extra = int(await page.evaluate(_OVERFLOW, widen))
            if extra <= 1 or wide >= MAX_PNG_WIDTH:
                break
            wide = min(MAX_PNG_WIDTH, wide + extra)
            await page.set_viewport_size({"width": wide, "height": HEIGHT})
            await page.evaluate(_SETTLED)
        height = min(MAX_PNG_HEIGHT, int(await page.evaluate("document.documentElement.scrollHeight")))
        await page.set_viewport_size({"width": wide, "height": max(200, height)})
        return await page.screenshot(full_page=True, type="png")

    return _picture(files, filename, width, HEIGHT, whole)


def page_png_top(files: dict[str, bytes], filename: str, width: int = WIDTH, max_height: int = 1600) -> ExportResult:
    """The top of the page (at most `max_height` px of it) as one PNG: what a reader sees first (the visual check of
    a page a turn made, engine/agents/loop/visual_sheet.py)."""
    async def top(page) -> bytes:
        height = min(max_height, int(await page.evaluate("document.documentElement.scrollHeight")))
        await page.set_viewport_size({"width": width, "height": max(200, height)})
        return await page.screenshot(type="png")

    return _picture(files, filename, width, HEIGHT, top)


# how far a box scrolls sideways (0 when it is not there); two frames, for a page that draws again when it widens
_OVERFLOW = "(selector) => { const box = document.querySelector(selector); return box ? box.scrollWidth - box.clientWidth : 0; }"
_SETTLED = "() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())))"


# Fits the page into the viewport: the root marked data-frame="square" or "tall" (a page may lay itself out for it,
# assets/infographic.css), the body zoomed down (its layout reflows at the wider width, so a few rounds), then centred
# on the page's own background; returns the zoom used.
_FIT = """async (height) => {
  const body = document.body, root = document.documentElement;
  root.dataset.frame = height > innerWidth * 1.3 ? "tall" : "square";
  await new Promise((done) => requestAnimationFrame(() => done()));
  let zoom = 1;
  for (let round = 0; round < 6 && root.scrollHeight > height + 1; round++) {
    zoom *= height / root.scrollHeight;
    body.style.zoom = String(zoom);
    await new Promise((done) => requestAnimationFrame(() => done()));
  }
  root.style.background = getComputedStyle(body).backgroundColor;
  Object.assign(body.style, { minHeight: (height / zoom) + "px", display: "flex", flexDirection: "column",
                              justifyContent: "center", margin: "0" });
  return zoom;
}"""


def page_png_framed(files: dict[str, bytes], filename: str, width: int, height: int) -> ExportResult:
    async def framed(page) -> bytes:
        await page.evaluate(_FIT, height)
        return await page.screenshot(type="png")

    return _picture(files, filename, width, height, framed)


def tour_plan(entrance: float, distance: float) -> tuple[float, float, float]:
    """(when the scroll starts, how long it lasts, the video's length) in seconds, for a page `distance` pixels
    longer than the view whose entrance lasts `entrance` seconds."""
    begin = entrance + PAUSE_SECONDS if distance > 0 else entrance
    scroll = distance / SCROLL_PX_PER_SECOND if distance > 0 else 0.0
    scroll = min(scroll, max(1.0, MAX_TOUR_SECONDS - begin - HOLD_SECONDS))
    return begin, scroll, min(MAX_TOUR_SECONDS, begin + scroll + HOLD_SECONDS)


def _scrolled(at: float, begin: float, scroll: float, distance: float) -> float:
    """How far down the page is at `at` seconds (eased in and out)."""
    if distance <= 0 or at <= begin:
        return 0.0
    done = min(1.0, (at - begin) / scroll) if scroll else 1.0
    return round(distance * (done * done * (3 - 2 * done)))


async def _frames(start, browser_path: str, page_file: Path, folder: Path, seconds: float | None, fps: int,
                  width: int, height: int, tour: bool = False, limit: float = MAX_SECONDS,
                  relative: bool = False) -> tuple[int, float, bool]:
    """(frames written, seconds, whether anything moved)."""
    async with start() as playwright:
        browser, context = await _open(playwright, browser_path, page_file, width, height)
        try:
            await context.clock.install(time=0)
            page = await context.new_page()
            await page.goto(page_file.as_uri(), wait_until="load")
            if relative:                       # the page's timers on frame time only (a screenshot takes real time)
                await page.clock.pause_at(int(await page.evaluate("Date.now()")))
            if seconds is None:
                found = float(await page.evaluate(_LENGTH)) / 1000
                seconds = found if found > 0.2 else DEFAULT_SECONDS
            seconds = max(0.5, min(limit, seconds))
            begin = scroll = distance = 0.0
            if tour:
                distance = float(await page.evaluate(
                    "() => Math.max(0, document.documentElement.scrollHeight - window.innerHeight)"))
                begin, scroll, seconds = tour_plan(seconds, distance)
            count = max(2, round(seconds * fps))
            step = 1000 / fps
            seen: set[str] = set()
            for number in range(count):
                if number:
                    await page.clock.run_for(round(step))
                await page.evaluate(_SEEK_RELATIVE if relative else _SEEK, number * step)
                if distance:
                    await page.evaluate("(y) => window.scrollTo({top: y, behavior: 'instant'})",
                                        _scrolled(number / fps, begin, scroll, distance))
                data = await page.screenshot(type="png")
                seen.add(hashlib.sha1(data).hexdigest())
                (folder / f"frame-{number:05d}.png").write_bytes(data)
            return count, seconds, len(seen) > 1
        finally:
            await browser.close()


def _encode(ffmpeg: str, folder: Path, fps: int, target: Path, runner=subprocess.run,
            timeout: float = TIMEOUT_S) -> str | None:
    """None when the MP4 was written, else ffmpeg's last line (H.264 first, MPEG-4 Part 2 when x264 is missing)."""
    base = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(fps), "-i",
            str(folder / "frame-%05d.png"), "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", "-an"]
    last = ""
    for codec in (["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"], ["-c:v", "mpeg4", "-q:v", "3"]):
        try:
            done = runner(base + codec + [str(target)], capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            return str(error)
        if done.returncode == 0 and target.is_file() and target.stat().st_size:
            return None
        last = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["ffmpeg failed"]
        last = last[0][:200]
    return last


def with_audio(video: bytes, wav: bytes, runner=subprocess.run, seconds: float | None = None) -> tuple[bytes | None, str]:
    """(the video with the sound track, "") or (None, why it could not be mixed)."""
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        return None, NO_FFMPEG
    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-mix-") as name:
        root = Path(name)
        (root / "video.mp4").write_bytes(video)
        (root / "sound.wav").write_bytes(wav)
        target = root / "mixed.mp4"
        last = "ffmpeg failed"
        for codec in (["-c:a", "aac", "-b:a", "128k"], ["-c:a", "libmp3lame", "-q:a", "3"]):
            command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(root / "video.mp4"), "-i",
                       str(root / "sound.wav"), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *codec,
                       "-movflags", "+faststart", str(target)]
            try:
                done = runner(command, capture_output=True, timeout=time_budget(seconds), check=False)
            except (OSError, subprocess.SubprocessError) as error:
                return None, str(error)[:200]
            if done.returncode == 0 and target.is_file() and target.stat().st_size:
                return target.read_bytes(), ""
            last = ((done.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or [last])[0][:200]
        return None, last


def page_mp4(files: dict[str, bytes], filename: str, seconds: float | None = None, fps: int = FPS,
             width: int = WIDTH, height: int = HEIGHT, runner=subprocess.run, tour: bool = False,
             limit: float = MAX_SECONDS, relative: bool = False) -> ExportResult:
    browser_path, start, ffmpeg = _browser(), _playwright(), _ffmpeg()
    if not browser_path:
        return ExportResult(False, message=NO_BROWSER)
    if start is None:
        return ExportResult(False, message=NO_PLAYWRIGHT)
    if not ffmpeg:
        return ExportResult(False, message=NO_FFMPEG)
    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-mp4-") as name:
        root = Path(name)
        page_file = _written(files, root / "page")
        frames = root / "frames"
        frames.mkdir()
        try:
            _, length, moved = _in_thread(
                lambda: _frames(start, browser_path, page_file, frames, seconds, fps, width, height, tour, limit,
                                relative), time_budget(min(float(seconds or limit), float(limit))))
        except Exception as error:                                 # a browser that would not start or crashed
            return ExportResult(False, message=f"Video export failed: {str(error).splitlines()[0][:200]}")
        if not moved:
            return ExportResult(False, message=STILL.format(seconds=round(length, 1)))
        target = root / "animation.mp4"
        problem = _encode(ffmpeg, frames, fps, target, runner, time_budget(length))
        if problem is not None:
            return ExportResult(False, message=f"Video export failed (ffmpeg): {problem}")
        return ExportResult(True, filename, "video/mp4", target.read_bytes())
