"""
What the browser pane (UNS-26) asks of a Playwright page, through Chromium's DevTools protocol (imported on the
pane's first use: nothing at start-up).

  frame(page, quality, width)   one JPEG of the visible part of the page, scaled down to at most `width` pixels
                                (Page.captureScreenshot with a clip; Playwright's own screenshot when that fails)
  live(page, on_frame)          Page.startScreencast: Chromium sends a picture only when the page repaints, so a still
                                page costs nothing; each one is acknowledged at once (Chromium waits for it) and the
                                pane's feed throttles what it passes on. Returns the stopper.
  user_input(page, kind, values)  the user's own click (x, y as fractions of the picture), text, key, scroll, back,
                                forward or reload, while they hold the page; the page's request filter (the address
                                rules, the WEB button) applies to whatever it opens, exactly as for the agent
  describe_target(page, kind, values)  what a click or a typed text acts on: the element's role and accessible name,
                                and whether it is a secret field (password, card, one-time code) - never its value;
                                {} when nothing can be said (GRK-07: the steps of a demonstration)
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any, Callable

from engine.integrations.browser.backend import VIEWPORT, BrowserError

logger = logging.getLogger(__name__)

LIVE_QUALITY = 50
LIVE_WIDTH = 960
LIVE_HEIGHT = 720
EVERY_NTH_FRAME = 2                     # Chromium skips every other repaint: animations do not flood the feed
MAX_TEXT = 2000
MAX_SCROLL = 3000
KEYS = {"Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "PageUp",
        "PageDown", "Home", "End", "Space", "Shift+Tab"}
INPUT_KINDS = ("click", "text", "key", "scroll", "back", "forward", "reload")
_ACKS: set[asyncio.Task] = set()        # acknowledgement tasks, kept referenced until they end


def target_of(page: Any) -> Any:
    """The Playwright page shown now (it changes when a click opens a new tab), None when closed."""
    return getattr(page, "page", None)


async def _cdp(page: Any):
    """The DevTools session of the page shown now (one per tab, kept on the BrowserPage)."""
    target = target_of(page)
    if target is None:
        raise BrowserError("the browser is closed")
    cached = page.__dict__.get("_pane_cdp")
    if cached and cached[0] is target:
        return cached[1]
    session = await target.context.new_cdp_session(target)
    page.__dict__["_pane_cdp"] = (target, session)
    return session


def _viewport(target: Any) -> tuple[float, float]:
    size = getattr(target, "viewport_size", None) or VIEWPORT
    return float(size.get("width") or VIEWPORT["width"]), float(size.get("height") or VIEWPORT["height"])


async def frame(page: Any, quality: int, width: int) -> bytes | None:
    target = target_of(page)
    if target is None:
        return None
    view_width, view_height = _viewport(target)
    scale = min(1.0, float(width) / view_width) if width else 1.0
    try:
        cdp = await _cdp(page)
        metrics = await cdp.send("Page.getLayoutMetrics")
        visual = metrics.get("cssVisualViewport") or {}
        clip = {"x": float(visual.get("pageX", 0)), "y": float(visual.get("pageY", 0)),
                "width": float(visual.get("clientWidth") or view_width),
                "height": float(visual.get("clientHeight") or view_height), "scale": scale}
        shot = await cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": int(quality), "clip": clip})
        return base64.b64decode(shot.get("data") or "")
    except BrowserError:
        raise
    except Exception as exc:                          # another engine than Chromium, a tab closing...
        logger.debug("Pane frame through DevTools not taken (%s): Playwright's screenshot", exc)
    try:
        return await target.screenshot(type="jpeg", quality=int(quality), timeout=5000)
    except Exception as exc:
        logger.debug("Pane frame not taken: %s", exc)
        return None


async def live(page: Any, on_frame: Callable[[bytes], None]):
    try:
        cdp = await _cdp(page)
    except Exception as exc:
        logger.debug("Pane live pictures not available: %s", exc)
        return None

    def received(params: dict) -> None:
        task = asyncio.ensure_future(_ack(cdp, params.get("sessionId")))
        _ACKS.add(task)
        task.add_done_callback(_ACKS.discard)
        try:
            on_frame(base64.b64decode(params.get("data") or ""))
        except Exception as exc:                       # a broken listener must not stop the pictures
            logger.debug("Pane frame not delivered: %s", exc)

    cdp.on("Page.screencastFrame", received)
    try:
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": LIVE_QUALITY, "maxWidth": LIVE_WIDTH,
                                                "maxHeight": LIVE_HEIGHT, "everyNthFrame": EVERY_NTH_FRAME})
    except Exception as exc:
        logger.debug("Pane screencast not started: %s", exc)
        cdp.remove_listener("Page.screencastFrame", received)
        return None

    async def stop() -> None:
        try:
            cdp.remove_listener("Page.screencastFrame", received)
            await cdp.send("Page.stopScreencast")
        except Exception as exc:                       # the tab or the browser already closed
            logger.debug("Pane screencast not stopped cleanly: %s", exc)
    return stop


async def _ack(cdp: Any, session_id: Any) -> None:
    try:
        await cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
    except Exception:
        pass                                           # the screencast stopped meanwhile


def _fraction(values: dict, name: str) -> float:
    try:
        value = float(values.get(name))
    except (TypeError, ValueError):
        raise BrowserError(f"{name} must be a number between 0 and 1") from None
    if not 0.0 <= value <= 1.0:
        raise BrowserError(f"{name} must be a number between 0 and 1")
    return value


# The element under the point (a click) or the focused one (a text): role, accessible name, secret field or not.
# Read in the page: its own value never leaves it.
_DESCRIBE_JS = """([x, y, focused]) => {
  let e = focused ? document.activeElement : document.elementFromPoint(x, y);
  if (!e || e === document.body) return {};
  const pick = e.closest('a,button,input,select,textarea,[role],label,summary') || e;
  const tag = pick.tagName.toLowerCase();
  const type = (pick.getAttribute('type') || '').toLowerCase();
  const role = pick.getAttribute('role') || ({a: 'link', button: 'button', select: 'list', textarea: 'text box',
    summary: 'button'}[tag]) || (tag === 'input' ? (['submit', 'button'].includes(type) ? 'button' :
    ['checkbox', 'radio'].includes(type) ? type : 'text box') : '');
  let name = pick.getAttribute('aria-label') || '';
  if (!name && pick.labels && pick.labels.length) name = pick.labels[0].innerText;
  if (!name) name = pick.getAttribute('placeholder') || pick.getAttribute('title') || pick.getAttribute('alt') || '';
  if (!name && tag !== 'input' && tag !== 'textarea') name = pick.innerText || '';
  if (!name && type === 'submit') name = pick.value || '';
  const auto = (pick.getAttribute('autocomplete') || '').toLowerCase();
  const field = (pick.getAttribute('name') || pick.id || '').toLowerCase();
  const secret = type === 'password' || /^cc-|password|one-time-code/.test(auto) ||
    /pass|pwd|otp|cvv|cvc|card|iban|token|secret|pin/.test(field);
  return {role, name: name.replace(/\\s+/g, ' ').trim().slice(0, 80), secret};
}"""


async def describe_target(page: Any, kind: str, values: dict) -> dict:
    target = target_of(page)
    if target is None or kind not in ("click", "text"):
        return {}
    try:
        if kind == "click":
            width, height = _viewport(target)
            point = [_fraction(values, "x") * width, _fraction(values, "y") * height, False]
        else:
            point = [0, 0, True]
        found = await target.evaluate(_DESCRIBE_JS, point)
    except Exception as exc:                           # a page that refuses scripts, a closing tab: nothing to say
        logger.debug("No description of the pane's target: %s", exc)
        return {}
    if not isinstance(found, dict):
        return {}
    return {"role": str(found.get("role") or "")[:30], "name": str(found.get("name") or "")[:80],
            "secret": bool(found.get("secret"))}


async def user_input(page: Any, kind: str, values: dict) -> None:
    target = target_of(page)
    if target is None:
        raise BrowserError("the browser is closed")
    if kind == "click":
        width, height = _viewport(target)
        await target.mouse.click(_fraction(values, "x") * width, _fraction(values, "y") * height)
    elif kind == "text":
        await target.keyboard.type(str(values.get("text") or "")[:MAX_TEXT])
        return
    elif kind == "key":
        key = str(values.get("key") or "")
        if key not in KEYS:
            raise BrowserError(f"key {key!r} is not one the pane sends")
        await target.keyboard.press(" " if key == "Space" else key)
    elif kind == "scroll":
        try:
            delta = max(-MAX_SCROLL, min(MAX_SCROLL, int(values.get("dy") or 0)))
        except (TypeError, ValueError):
            raise BrowserError("dy must be a number of pixels") from None
        await target.mouse.wheel(0, delta)
        return
    elif kind == "back":
        await target.go_back(wait_until="domcontentloaded")
    elif kind == "forward":
        await target.go_forward(wait_until="domcontentloaded")
    elif kind == "reload":
        await target.reload(wait_until="domcontentloaded")
    else:
        raise BrowserError(f"unknown input {kind!r}: one of {', '.join(INPUT_KINDS)}")
    await page._settle()                               # a tab it opened becomes the page; a dropped page is reported
