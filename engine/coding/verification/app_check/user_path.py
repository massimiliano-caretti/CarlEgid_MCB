"""
PC-8.14: a user path followed in the headless browser of the app check (browser.inspect_page, Chrome DevTools
protocol): a few steps, each with its outcome, then the screenshot.

A step is {"action", "target", "text"} (normalize() also takes the short forms {"click": "#save"},
{"type": "#name", "text": "Ada"}, {"expect_text": "Saved"}):

  open         go to a path of the app ("/settings") or an address on the same origin
  click        click the element of a CSS selector
  type         put `text` into the field of a CSS selector (input / change events, as a user would trigger)
  press        press a key (Enter, Tab, Escape...) on the focused element
  expect_text  the page shows `text` (waited for up to EXPECT_S)
  expect       the element of a CSS selector is visible (waited for up to EXPECT_S)
  wait         wait `text` milliseconds (at most MAX_WAIT_MS)

play() runs them in order and stops at the first one that fails (the rest are "skipped"); derive() proposes a path
from the lines a turn added to its frontend files (a new button is clicked, new ids and texts are expected).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

ACTIONS = ("open", "click", "type", "press", "expect_text", "expect", "wait")
MAX_STEPS = 8
EXPECT_S = 3.0
SETTLE_S = 0.3
MAX_WAIT_MS = 3000
TEXT_CHARS = 200
ADDED_ID = re.compile(r"<\s*(\w+)[^>]*\bid\s*=\s*[\"']([\w-]+)[\"']", re.IGNORECASE)
ADDED_TEXT = re.compile(r">\s*([^<>{}\n]*[A-Za-z][^<>{}\n]{2,60}?)\s*<")
CLICKABLE = {"button", "a", "summary", "select"}
KEYS = {"Enter": ("Enter", "\r", 13), "Tab": ("Tab", "", 9), "Escape": ("Escape", "", 27),
        "ArrowDown": ("ArrowDown", "", 40), "ArrowUp": ("ArrowUp", "", 38), "Space": (" ", " ", 32)}


def normalize(steps: Any) -> list[dict[str, str]]:
    """The valid steps of a path (unknown actions dropped), at most MAX_STEPS."""
    found: list[dict[str, str]] = []
    for item in steps if isinstance(steps, list) else []:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or next((k for k in ACTIONS if k in item), "")).strip()
        if action not in ACTIONS:
            continue
        target = str(item.get("target") or (item.get(action) if action in item else "") or "").strip()
        text = str(item.get("text") or "").strip()
        if action in ("expect_text", "press", "wait") and not text:
            text, target = target, ""
        if action in ("click", "type", "expect") and not target or action in ("expect_text", "press") and not text:
            continue
        found.append({"action": action, "target": target[:TEXT_CHARS], "text": text[:TEXT_CHARS]})
    return found[:MAX_STEPS]


def describe(steps: list[dict[str, str]]) -> str:
    """One line: open / -> click #save -> expect "Saved"."""
    parts = []
    for step in steps:
        what = step["target"] or ""
        if step["text"]:
            what = f"{what} \"{step['text']}\"".strip()
        parts.append(f"{step['action'].replace('_', ' ')} {what}".strip())
    return " → ".join(parts)


def derive(changes: dict[str, tuple[str | None, str]]) -> list[dict[str, str]]:
    """A path from the added lines of the changed frontend files ({path: (original, current)}): open the app, click
    the first new clickable element, expect the first new ids and texts. Only "open" when nothing is recognisable."""
    steps: list[dict[str, str]] = [{"action": "open", "target": "/", "text": ""}]
    clicks: list[str] = []
    expects: list[dict[str, str]] = []
    for _path, (original, current) in sorted(changes.items()):
        old = set((original or "").splitlines())
        for line in (current or "").splitlines():
            if line in old:
                continue
            for tag, element_id in ADDED_ID.findall(line):
                if tag.lower() in CLICKABLE and not clicks:
                    clicks.append(f"#{element_id}")
                else:
                    expects.append({"action": "expect", "target": f"#{element_id}", "text": ""})
            for text in ADDED_TEXT.findall(line):
                if text.strip():
                    expects.append({"action": "expect_text", "target": "", "text": text.strip()})
    steps += [{"action": "click", "target": selector, "text": ""} for selector in clicks]
    return steps + expects[:MAX_STEPS - len(steps)]


def interactive(steps: list[dict[str, str]]) -> bool:
    return any(step["action"] != "open" for step in steps)


# --------------------------------------------------------------------------- #
# Playing a path through CDP
# --------------------------------------------------------------------------- #

CLICK_JS = ("(() => {{ const e = document.querySelector({sel}); if (!e) return 'not found: ' + {sel}; "
            "e.scrollIntoView({{block: 'center'}}); e.click(); return 'ok'; }})()")
TYPE_JS = ("(() => {{ const e = document.querySelector({sel}); if (!e) return 'not found: ' + {sel}; e.focus(); "
           "const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value'); "
           "if (d && d.set) d.set.call(e, {text}); else e.value = {text}; "
           "e.dispatchEvent(new Event('input', {{bubbles: true}})); "
           "e.dispatchEvent(new Event('change', {{bubbles: true}})); return 'ok'; }})()")
TEXT_JS = "(document.body && document.body.innerText || '').includes({text})"
VISIBLE_JS = ("(() => {{ const e = document.querySelector({sel}); "
              "return !!e && e.getClientRects().length > 0; }})()")
READY_JS = "document.readyState"


async def _evaluate(cdp, session: str, expression: str) -> Any:
    reply = await cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True}, session)
    if reply.get("exceptionDetails"):
        raise RuntimeError(str((reply["exceptionDetails"].get("exception") or {}).get("description") or "error"))
    return (reply.get("result") or {}).get("value")


async def _until(cdp, session: str, expression: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if await _evaluate(cdp, session, expression):
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.2)


def _same_origin(address: str, base: str) -> bool:
    a, b = urlsplit(address), urlsplit(base)
    return (a.scheme, a.hostname, a.port) == (b.scheme, b.hostname, b.port)


async def _step(cdp, session: str, step: dict[str, str], base: str) -> str:
    """"" when the step worked, else what went wrong."""
    action, target, text = step["action"], step["target"], step["text"]
    selector, value = json.dumps(target), json.dumps(text)
    if action == "open":
        address = urljoin(base, target or "/")
        if not _same_origin(address, base):
            return f"{address} is not on the app's origin"
        navigation = await cdp.call("Page.navigate", {"url": address}, session)
        if navigation.get("errorText"):
            return str(navigation["errorText"])
        return "" if await _until(cdp, session, f"{READY_JS} === 'complete'", EXPECT_S * 2) else "the page did not load"
    if action in ("click", "type"):
        done = await _evaluate(cdp, session, (CLICK_JS if action == "click" else TYPE_JS).format(sel=selector,
                                                                                                 text=value))
        return "" if done == "ok" else str(done)
    if action == "press":
        key, typed, code = KEYS.get(text, (text, text if len(text) == 1 else "", 0))
        for kind in ("keyDown", "keyUp"):
            params = {"type": kind, "key": key, "windowsVirtualKeyCode": code}
            if kind == "keyDown" and typed:
                params["text"] = typed
            await cdp.call("Input.dispatchKeyEvent", params, session)
        return ""
    if action == "expect_text":
        return "" if await _until(cdp, session, TEXT_JS.format(text=value), EXPECT_S) else f"no text \"{text}\""
    if action == "expect":
        return "" if await _until(cdp, session, VISIBLE_JS.format(sel=selector), EXPECT_S) else f"{target} not visible"
    await asyncio.sleep(min(MAX_WAIT_MS, int(text) if text.isdigit() else 500) / 1000)
    return ""


async def play(cdp, session: str, steps: list[dict[str, str]], base: str) -> list[dict[str, Any]]:
    """Each step with "ok" and "detail"; after a failure the rest are skipped."""
    results: list[dict[str, Any]] = []
    failed = False
    for step in steps:
        if failed:
            results.append({**step, "ok": False, "detail": "skipped"})
            continue
        try:
            problem = await _step(cdp, session, step, base)
        except (RuntimeError, asyncio.TimeoutError, OSError) as exc:
            problem = str(exc) or type(exc).__name__
        await asyncio.sleep(SETTLE_S)
        failed = bool(problem)
        results.append({**step, "ok": not problem, "detail": problem[:TEXT_CHARS]})
    return results


__all__ = ["ACTIONS", "derive", "describe", "interactive", "normalize", "play"]
