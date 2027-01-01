"""run_app_check: detect, launch, inspect and report."""

from __future__ import annotations

import asyncio
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from engine.coding.verification.app_check.common import (
    LOG_TAIL_CHARS,
    MIN_APP_BUDGET_S,
    PAGE_TIMEOUT_S,
    START_TIMEOUT_S,
)
from engine.coding.verification.app_check.launch import _answers, free_port, launch_local, wait_until_ready
from engine.coding.verification.app_check.browser import BrowserUnavailable, inspect_page
from engine.coding.verification.app_check.detect import detect_app
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.app_check.launch import Launcher, RunningApp
    from engine.coding.verification.app_check.browser import PageReport
    from engine.coding.verification.app_check.detect import AppSpec


# --------------------------------------------------------------------------- #
# The whole check
# --------------------------------------------------------------------------- #

@dataclass
class AppCheckResult:
    applicable: bool = True          # False: no web app recognised (nothing to report)
    kind: str = ""
    command: str = ""
    url: str = ""
    started: bool = False
    page: PageReport | None = None
    not_run: str = ""                # the check could not run here (no browser, dependencies missing, budget)
    failure: str = ""                # the app did not start / the page did not open
    log_tail: str = ""
    duration_s: float = 0.0
    screenshot_file: dict | None = None    # registered file info of the screenshot (set by the caller)

    @property
    def screenshot(self) -> Path | None:
        return self.page.screenshot if self.page else None

    def findings(self) -> list:
        from engine.coding.verification import findings as F

        if not self.applicable:
            return []
        if self.not_run:
            return [F.not_run(self.not_run, "app")]
        if self.failure:
            details = self.failure + (f"\nLast output of the app ({self.command}):\n{self.log_tail}" if self.log_tail else "")
            return [F.app_not_started(self.failure, details)]
        page = self.page
        if page is None:
            return []
        result = []
        if page.exceptions:
            result.append(F.app_uncaught(page.exceptions, self.url))
        if page.blank:
            hint = "Uncaught errors may have stopped the rendering." if page.exceptions else ""
            result.append(F.app_blank(self.url, hint))
        if page.console_errors or page.failed_requests:
            result.append(F.app_warning(page.console_errors, page.failed_requests, self.url))
        return result

    def to_card(self) -> dict:
        page = self.page
        data = {"kind": self.kind, "command": self.command, "url": self.url, "started": self.started,
                "not_run": self.not_run, "failure": self.failure, "duration_s": round(self.duration_s, 1),
                "screenshot": self.screenshot_file}
        data.update(page.to_dict() if page else {"exceptions": [], "console_errors": [], "failed_requests": [],
                                                 "blank": False, "title": "", "error": ""})
        data["url"] = self.url
        data["ok"] = bool(page) and not self.failure and not self.not_run and not any(f.blocking for f in self.findings())
        return data

    def text_for_model(self) -> str:
        if not self.applicable:
            return "No web app recognised in the project."
        if self.not_run:
            return f"App check not run: {self.not_run}"
        if self.failure:
            return f"The app did not start ({self.command}): {self.failure}\n{self.log_tail}".strip()
        page = self.page
        lines = [f"App check of {self.url}" + (f" (started with: {self.command})" if self.command else "")]
        if page is None:
            return lines[0]
        lines.append(f"Page title: {page.title or '(none)'}; blank page: {'YES' if page.blank else 'no'}")
        for label, values in (("Uncaught JavaScript errors", page.exceptions), ("Console errors", page.console_errors),
                              ("Failed same-origin requests", page.failed_requests)):
            lines.append(f"{label}: {len(values)}" + "".join(f"\n- {v}" for v in values[:10]))
        if page.screenshot:
            lines.append(f"Screenshot: {page.screenshot}")
        return "\n".join(lines)


async def run_app_check(root: Path, *, python: str = "", screenshot_path: Path | None = None, budget_s: float = 90.0,
                        launcher: Launcher | None = None, spec: AppSpec | None = None, url: str = "",
                        log_dir: Path | None = None,
                        status: Callable[[str], Awaitable[None]] | None = None,
                        steps: list[dict] | None = None) -> AppCheckResult:
    """
    Starts the app (or only opens `url` when given), renders its page, stops it. Never raises for the app's own
    problems: they are in the result. budget_s bounds the whole check. steps: a user path followed after the page
    rendered (PC-8.14, user_path.py), each step's outcome in result.page.steps.
    """
    started = time.monotonic()
    result = AppCheckResult()
    from engine.tools.web.headless_browser import find_browser

    if url:
        result.kind, result.url = "url", url
    else:
        spec = spec or await asyncio.to_thread(detect_app, Path(root), python)
        if spec is None:
            result.applicable = False
            return result
        result.kind = spec.kind
        if spec.reason:
            result.not_run = spec.reason
            return result
    if budget_s < MIN_APP_BUDGET_S:
        result.not_run = f"no time left in the verification budget ({budget_s:.0f} s)"
        return result
    if not find_browser():
        result.not_run = "no Chrome/Chromium browser installed for the headless check"
        return result
    app: RunningApp | None = None
    try:
        if not url:
            fixed = urlsplit(spec.url).port if spec.url and "{port}" not in spec.url else None
            port = fixed or free_port()
            command, target, env = spec.resolved(port)
            result.command, result.url = command, target
            if command and await asyncio.to_thread(_answers, target):
                # something else already serves this port: it would be inspected instead of the launched app
                result.not_run = f"{target} is already in use by another process: the app cannot be started there"
                return result
            if command:
                log_path = (log_dir or Path(tempfile.gettempdir())) / f"app-check-{secrets.token_hex(4)}.log"
                app = await (launcher or launch_local)(command, spec.cwd, env, log_path)
                answering, reason = await wait_until_ready(app, target, min(START_TIMEOUT_S, budget_s * 0.6), spec.ready_text)
                if answering is None:
                    result.failure = reason
                    result.log_tail = app.log_text()[-LOG_TAIL_CHARS:]
                    return result
                result.url = answering
            elif not await asyncio.to_thread(_answers, target):
                result.failure = f"nothing answers at {target} (configured url without a command)"
                return result
        result.started = True
        if status is not None:
            await status(result.url)
        remaining = budget_s - (time.monotonic() - started)
        try:
            result.page = await inspect_page(result.url, screenshot_path, min(PAGE_TIMEOUT_S, max(8.0, remaining)),
                                             steps=steps)
        except BrowserUnavailable as exc:
            result.not_run = str(exc)
            return result
        except (asyncio.TimeoutError, RuntimeError, OSError) as exc:
            result.failure = f"the page could not be observed: {exc or type(exc).__name__}"
            return result
        if result.page.error:
            result.failure = f"the page did not open: {result.page.error}"
            if app is not None:
                result.log_tail = app.log_text()[-LOG_TAIL_CHARS:]
    finally:
        if app is not None:
            await app.stop()
            if not result.log_tail and (result.page is None or result.page.exceptions or result.failure):
                result.log_tail = app.log_text()[-LOG_TAIL_CHARS:]
            try:
                app.log_path.unlink(missing_ok=True)
            except OSError:
                pass
        result.duration_s = time.monotonic() - started
    return result
