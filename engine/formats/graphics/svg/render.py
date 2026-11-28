"""PNG rendering of an SVG: the headless browser, else the built-in rasterizer."""

from __future__ import annotations

import asyncio
import base64
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError

from engine.formats.graphics.svg.parse import natural_size, parse_svg
from engine.formats.graphics.svg.sanitize import sanitized
from engine.formats.graphics.svg.rasterize import rasterize


BROWSER_TIMEOUT_S = 45


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

@dataclass
class Rendered:
    path: Path
    renderer: str
    width: int
    height: int
    notes: list[str] = field(default_factory=list)


def output_size(root, max_px: int, scale: float | None = None) -> tuple[int, int]:
    """Pixel size of the PNG: the natural size (times scale; small icons enlarged to 512 px), at most max_px."""
    width, height = natural_size(root)
    longest = max(width, height)
    factor = float(scale) if scale else (512 / longest if longest < 512 else 1.0)
    factor = min(factor, max_px / longest) if longest * factor > max_px else factor
    return max(1, round(width * factor)), max(1, round(height * factor))


def browser_executable() -> tuple[bool, str | None, str]:
    """(usable, executable or None for Playwright's own Chromium, reason when not usable)."""
    from engine.integrations.browser.backend import detect_backend

    availability = detect_backend()
    return availability.ok, availability.executable, availability.reason


async def render_with_browser(svg_text: str, target: Path, width: int, height: int, background: str | None) -> None:
    """The sanitised SVG drawn by headless Chromium as an <img>: JavaScript off, offline, every request aborted."""
    from playwright.async_api import async_playwright

    ok, executable, reason = browser_executable()
    if not ok:
        raise GraphicsError(reason)
    encoded = base64.b64encode(svg_text.encode("utf-8")).decode("ascii")
    colour = background if background and re.match(r"^#?[\w(),.% -]{1,40}$", background) else "transparent"
    page_html = (f"<!doctype html><html><head><style>html,body{{margin:0;padding:0;background:{colour};}}"
                 f"img{{display:block;width:{width}px;height:{height}px}}</style></head><body>"
                 f"<img src=\"data:image/svg+xml;base64,{encoded}\" width=\"{width}\" height=\"{height}\"></body></html>")

    async def refuse(route):
        if route.request.url.startswith(("data:", "about:")):
            await route.continue_()
        else:
            await route.abort("blockedbyclient")

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, executable_path=executable,
                                                   args=["--no-first-run", "--disable-extensions", "--disable-gpu"])
        try:
            context = await browser.new_context(java_script_enabled=False, offline=True, service_workers="block",
                                                accept_downloads=False, viewport={"width": width, "height": height})
            await context.route("**/*", refuse)
            page = await context.new_page()
            await page.set_content(page_html, wait_until="load")
            await page.screenshot(path=str(target), omit_background=colour == "transparent",
                                  clip={"x": 0, "y": 0, "width": width, "height": height})
        finally:
            await browser.close()


async def render_png(data: bytes | str, target: Path, *, renderer: str = "auto", max_px: int = 4000,
                     scale: float | None = None, background: str | None = None) -> Rendered:
    """The SVG as a PNG in target: the headless browser (renderer auto, when installed) or the built-in rasterizer."""
    root = parse_svg(data)
    width, height = output_size(root, max_px, scale)
    safe, removed = sanitized(data, width, height)
    notes = [f"{removed} scripts / external references removed before drawing"] if removed else []
    target.parent.mkdir(parents=True, exist_ok=True)
    if str(renderer).lower() != "builtin":
        try:
            await asyncio.wait_for(render_with_browser(safe, target, width, height, background), BROWSER_TIMEOUT_S)
            if target.is_file():
                return Rendered(target, "the headless browser (Chromium)", width, height, notes)
        except (ImportError, GraphicsError, OSError, asyncio.TimeoutError, RuntimeError) as exc:
            notes.append(f"headless browser not used ({str(exc)[:160] or type(exc).__name__}): CarlEgid's "
                         "built-in rasterizer drew it")
        except Exception as exc:                  # Playwright's own errors: never fatal, the fallback draws
            notes.append(f"headless browser failed ({type(exc).__name__}: {str(exc)[:160]}): CarlEgid's built-in "
                         "rasterizer drew it")
    image, skipped = await asyncio.to_thread(rasterize, safe, width, height, background)
    image.save(target, "PNG")
    if skipped:
        notes.append("not drawn by the built-in rasterizer: " + ", ".join(sorted(skipped)[:12]))
    return Rendered(target, "CarlEgid's built-in rasterizer (basic shapes)", width, height, notes)
