"""The page in a headless browser over CDP: console errors, exceptions, failed requests, a screenshot."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from engine.coding.verification.app_check.common import (
    BLANK_PROBE,
    LOOPBACK,
    MAX_ITEMS,
    PAGE_TIMEOUT_S,
    SETTLE_MAX_S,
    SETTLE_MIN_S,
    WINDOW,
)
from engine.coding.verification.app_check.launch import terminate
from engine.core.platform import spawn


# --------------------------------------------------------------------------- #
# Observing the page (Chrome DevTools protocol: rendering only)
# --------------------------------------------------------------------------- #

class BrowserUnavailable(RuntimeError):
    pass


@dataclass
class PageReport:
    url: str
    exceptions: list[str] = field(default_factory=list)          # uncaught JavaScript errors
    console_errors: list[str] = field(default_factory=list)
    failed_requests: list[str] = field(default_factory=list)     # "404 http://..." / "net::ERR_... http://..."
    blank: bool = False
    title: str = ""
    error: str = ""                                               # navigation error (the page did not open)
    screenshot: Path | None = None
    steps: list[dict] = field(default_factory=list)              # PC-8.14: the user path followed (user_path.py)

    def to_dict(self) -> dict:
        return {"url": self.url, "exceptions": self.exceptions[:MAX_ITEMS], "console_errors": self.console_errors[:MAX_ITEMS],
                "failed_requests": self.failed_requests[:MAX_ITEMS], "blank": self.blank, "title": self.title,
                "error": self.error, "steps": self.steps}


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    host = "loopback" if host in LOOPBACK or host.startswith("127.") else host
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.scheme, host, port


def same_origin(url: str, page: str) -> bool:
    return url.startswith(("http://", "https://")) and _origin(url) == _origin(page)


class _Cdp:
    def __init__(self, socket_):
        self.socket = socket_
        self.counter = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.listeners: list[Callable[[dict], None]] = []
        self.closed: str | None = None                    # why the connection ended (None while it is open)

    def _fail_pending(self, reason: str) -> None:
        self.closed = reason
        pending, self.pending = self.pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(RuntimeError(f"browser connection closed: {reason}"))

    async def read(self) -> None:
        reason = "the browser closed the connection"      # clean close: the loop simply ends
        try:
            async for raw in self.socket:
                data = json.loads(raw)
                if "id" in data:
                    future = self.pending.pop(data["id"], None)
                    if future is not None and not future.done():
                        future.set_result(data)
                else:
                    for listener in self.listeners:
                        listener(data)
        except Exception as exc:                          # connection broken
            reason = str(exc) or type(exc).__name__
        finally:                                          # either way pending calls fail now, not at their timeout
            self._fail_pending(reason)

    async def call(self, method: str, params: dict | None = None, session: str | None = None,
                   timeout: float = 15.0) -> dict:
        self.counter += 1
        message: dict[str, Any] = {"id": self.counter, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        if self.closed is not None:
            raise RuntimeError(f"browser connection closed: {self.closed}")
        future = asyncio.get_running_loop().create_future()
        self.pending[self.counter] = future
        await self.socket.send(json.dumps(message))
        data = await asyncio.wait_for(future, timeout=timeout)
        if "error" in data:
            raise RuntimeError(f"{method}: {data['error'].get('message')}")
        return data.get("result") or {}


async def _devtools_url(process: asyncio.subprocess.Process, profile: Path, timeout_s: float) -> str:
    """The browser's DevTools websocket (from the DevToolsActivePort file Chrome writes in its profile)."""
    marker = profile / "DevToolsActivePort"
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.returncode is not None:
            raise BrowserUnavailable(f"the headless browser exited (code {process.returncode})")
        try:
            lines = marker.read_text(encoding="utf-8").split()
            if len(lines) >= 2:
                return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
        except OSError:
            pass
        await asyncio.sleep(0.1)
    raise BrowserUnavailable("the headless browser did not open its DevTools port")


def _exception_text(details: dict) -> str:
    exception = details.get("exception") or {}
    text = (exception.get("description") or details.get("text") or "error").strip().splitlines()[0]
    where = details.get("url") or ""
    if where:
        text += f" ({where}:{int(details.get('lineNumber') or 0) + 1})"
    return text[:400]


def _console_text(params: dict) -> str:
    parts = []
    for argument in params.get("args") or []:
        value = argument.get("value")
        parts.append(str(value) if value is not None else str(argument.get("description") or argument.get("type") or ""))
    frames = (params.get("stackTrace") or {}).get("callFrames") or []
    text = " ".join(p for p in parts if p).strip() or params.get("type", "error")
    if frames:
        text += f" ({frames[0].get('url', '')}:{int(frames[0].get('lineNumber') or 0) + 1})"
    return text[:400]


async def inspect_page(url: str, screenshot: Path | None = None, timeout_s: float = PAGE_TIMEOUT_S,
                       steps: list[dict] | None = None) -> PageReport:
    """Opens the URL in the headless browser and reports what went wrong while it rendered; with `steps`, a user
    path is then followed (user_path.play) before the screenshot."""
    from engine.tools.web.headless_browser import browser_command, find_browser

    browser = find_browser()
    if not browser:
        raise BrowserUnavailable("no Chrome/Chromium browser installed")
    import websockets

    report = PageReport(url)
    started = time.monotonic()
    profile = Path(tempfile.mkdtemp(prefix="carlegid-appcheck-"))
    options: dict[str, Any] = {"start_new_session": True} if os.name != "nt" else {}
    # Chrome's own sandbox is off only inside bubblewrap (headless_browser.browser_command)
    command = browser_command(browser, [
        "--headless=new", "--disable-gpu", "--hide-scrollbars", "--mute-audio", "--no-first-run",
        "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-sync",
        "--disable-component-update", f"--user-data-dir={profile}", "--remote-debugging-port=0",
        f"--window-size={WINDOW[0]},{WINDOW[1]}"], [profile])
    process = await spawn.start(                    # off the loop (PERF1): no uvloop fork of the whole engine
        *command, "about:blank", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **options)
    reader: asyncio.Task | None = None
    try:
        endpoint = await _devtools_url(process, profile, min(20.0, timeout_s))
        async with websockets.connect(endpoint, max_size=None, open_timeout=10) as connection:
            cdp = _Cdp(connection)
            reader = asyncio.create_task(cdp.read())
            target = await cdp.call("Target.createTarget", {"url": "about:blank"})
            session = (await cdp.call("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True}))["sessionId"]
            loaded = asyncio.Event()
            requests: dict[str, str] = {}
            inflight: set[str] = set()
            last_activity = [time.monotonic()]

            def on_event(event: dict) -> None:
                if event.get("sessionId") != session:
                    return
                method, params = event.get("method", ""), event.get("params") or {}
                if method == "Page.loadEventFired":
                    loaded.set()
                elif method == "Runtime.exceptionThrown":
                    report.exceptions.append(_exception_text(params.get("exceptionDetails") or {}))
                elif method == "Runtime.consoleAPICalled" and params.get("type") in ("error", "assert"):
                    report.console_errors.append(_console_text(params))
                elif method == "Log.entryAdded":
                    entry = params.get("entry") or {}
                    if entry.get("level") == "error" and entry.get("source") not in ("network", "javascript"):
                        report.console_errors.append(str(entry.get("text") or "")[:400])
                elif method == "Network.requestWillBeSent":
                    request_id = params.get("requestId", "")
                    requests[request_id] = (params.get("request") or {}).get("url", "")
                    inflight.add(request_id)
                    last_activity[0] = time.monotonic()
                elif method == "Network.responseReceived":
                    response = params.get("response") or {}
                    address = response.get("url") or requests.get(params.get("requestId", ""), "")
                    status = int(response.get("status") or 0)
                    if status >= 400 and same_origin(address, url) and not address.split("?")[0].endswith("/favicon.ico"):
                        report.failed_requests.append(f"{status} {address}"[:400])
                elif method in ("Network.loadingFinished", "Network.loadingFailed"):
                    request_id = params.get("requestId", "")
                    inflight.discard(request_id)
                    last_activity[0] = time.monotonic()
                    address = requests.get(request_id, "")
                    if (method == "Network.loadingFailed" and not params.get("canceled")
                            and params.get("errorText") != "net::ERR_ABORTED" and same_origin(address, url)
                            and not address.split("?")[0].endswith("/favicon.ico")):
                        report.failed_requests.append(f"{params.get('errorText', 'failed')} {address}"[:400])

            cdp.listeners.append(on_event)
            for method in ("Page.enable", "Runtime.enable", "Log.enable", "Network.enable"):
                await cdp.call(method, session=session)
            await cdp.call("Emulation.setDeviceMetricsOverride", {"width": WINDOW[0], "height": WINDOW[1],
                                                                   "deviceScaleFactor": 1, "mobile": False}, session)
            navigation = await cdp.call("Page.navigate", {"url": url}, session, timeout=max(5.0, timeout_s / 2))
            if navigation.get("errorText"):
                report.error = str(navigation["errorText"])
            else:
                remaining = max(1.0, timeout_s - (time.monotonic() - started) - 5)
                try:
                    await asyncio.wait_for(loaded.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    report.console_errors.append(f"the page did not finish loading within {remaining:.0f} s")
                settle_start = time.monotonic()
                while time.monotonic() - settle_start < SETTLE_MAX_S:
                    await asyncio.sleep(0.2)
                    quiet = time.monotonic() - last_activity[0] > 0.5
                    if time.monotonic() - settle_start >= SETTLE_MIN_S and not inflight and quiet:
                        break
                probe = await cdp.call("Runtime.evaluate", {"expression": BLANK_PROBE, "returnByValue": True}, session)
                value = (probe.get("result") or {}).get("value") or {}
                report.title = str(value.get("title") or "")[:200]
                report.blank = int(value.get("text") or 0) == 0 and int(value.get("media") or 0) == 0
                if steps:
                    from engine.coding.verification.app_check.user_path import play
                    report.steps = await play(cdp, session, steps, url)
            if screenshot is not None:
                shot = await cdp.call("Page.captureScreenshot", {"format": "png"}, session, timeout=15)
                if shot.get("data"):
                    screenshot.parent.mkdir(parents=True, exist_ok=True)
                    screenshot.write_bytes(base64.b64decode(shot["data"]))
                    report.screenshot = screenshot
            try:
                await cdp.call("Browser.close", timeout=3)
            except Exception:
                pass
    finally:
        if reader is not None:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        await terminate(process)
        shutil.rmtree(profile, ignore_errors=True)
    for name in ("exceptions", "console_errors", "failed_requests"):
        values = getattr(report, name)
        setattr(report, name, list(dict.fromkeys(values))[:MAX_ITEMS])
    return report
