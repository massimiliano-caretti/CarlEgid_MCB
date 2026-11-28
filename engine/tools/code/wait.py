"""
wait_for: waits INSIDE the engine until a condition holds (no model steps burned while a server boots,
a file appears or a background job finishes).

Conditions:
  port      host:port accepts TCP connections (e.g. "127.0.0.1:8000"; "8000" = localhost)
  http      the URL answers (any status below 500, or exactly `status`) and optionally contains `contains`
  file      the file exists and optionally contains `contains` / matches `regex`
  log       the log of a background process of the chat terminal (shell_session start) contains `contains` /
            matches `regex`; fails at once if the process exits without it
  exited    a background process of the chat terminal has exited (returns its exit code and the log tail)

Waiting on a sensitive file (~/.ssh/..., *.env: the matching line is returned) or on a host other than this computer
(port / http: the URL itself can carry data out) asks for confirmation.

Polling with backoff (0.2 s growing to 2 s); the timeout is capped by agent.wait_for_max_s; progress goes to
the activity line every few seconds. Returns what happened and the elapsed time.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Awaitable, Callable

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

CONDITIONS = ("port", "http", "file", "log", "exited")
DEFAULT_TIMEOUT_S = 60
DEFAULT_MAX_S = 300
FIRST_DELAY_S, MAX_DELAY_S, BACKOFF = 0.2, 2.0, 1.5
PROGRESS_EVERY_S = 2.0
READ_LIMIT = 1_000_000

Probe = Callable[[], Awaitable[tuple[bool, str, bool]]]      # (met, description of the current state, final)


def _host_port(target: str) -> tuple[str, int]:
    text = target.strip()
    if "://" in text:
        from urllib.parse import urlparse
        parsed = urlparse(text)
        return parsed.hostname or "127.0.0.1", parsed.port or (443 if parsed.scheme == "https" else 80)
    if text.isdigit():
        return "127.0.0.1", int(text)
    host, _, port = text.rpartition(":")
    return (host.strip("[]") or "127.0.0.1"), int(port)


def _is_loopback(host: str) -> bool:
    host = (host or "").strip().strip("[]").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _remote_host(condition: str, target: str) -> bool:
    """True when a port / http condition points at another machine (or cannot be parsed)."""
    try:
        if condition == "http":
            from urllib.parse import urlparse
            return not _is_loopback(urlparse(target if "://" in target else f"http://{target}").hostname or "")
        return not _is_loopback(_host_port(target)[0])
    except ValueError:
        return True


def _matches(text: str, contains: str, pattern: re.Pattern | None) -> str | None:
    """The matching line ("" when there is no condition on the text), None when it does not match."""
    if not contains and pattern is None:
        return ""
    for line in text.splitlines():
        if (contains and contains in line) or (pattern is not None and pattern.search(line)):
            return line.strip()[:300]
    if contains and contains in text:
        return contains
    return None


def _read_tail(path: Path) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > READ_LIMIT:
                handle.seek(size - READ_LIMIT)
            return handle.read().decode(errors="replace")
    except OSError:
        return ""


class WaitForTool(Tool):
    name = "wait_for"
    group = "code"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("target",)
    description = (
        "Waits (without using steps) until a condition holds, after starting a server or long job (shell_session "
        "start), instead of polling: port ('host:port' accepts), http (URL answers below 500 or with status), file "
        "(exists), log (a background process's log contains/matches), exited (that process ended)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "condition": {"type": "string", "enum": list(CONDITIONS), "description": "What to wait for"},
            "target": {"type": "string", "description": "host:port, URL, file or process name"},
            "contains": {"type": "string", "description": "Text that must appear"},
            "regex": {"type": "string", "description": "Must match a line (file, log)"},
            "status": {"type": "integer", "description": "Expected HTTP status"},
            "timeout": {"type": "number", "default": DEFAULT_TIMEOUT_S, "description": "Seconds, capped"},
        },
        "required": ["condition", "target"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=True)

    @staticmethod
    def _condition(arguments: dict) -> str:
        return str(arguments.get("condition") or "").strip().lower()      # the same normalisation as run()

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        if self._condition(arguments) != "file" or not str(arguments.get("target") or "").strip():
            return []
        return [resolve_target(str(arguments["target"]).strip(), context.code_root)]

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.tools.files.files import is_sensitive_path
        condition, target = self._condition(arguments), str(arguments.get("target") or "").strip()
        if condition == "file":
            return any(is_sensitive_path(str(path)) for path in self.target_paths(arguments, context)) or \
                is_sensitive_path(target, context)
        if condition in ("port", "http"):
            return _remote_host(condition, target)
        return False

    def permission_summary(self, arguments: dict) -> str:
        return msg("Wait until {condition} {target}", condition=arguments.get("condition", ""),
                   target=arguments.get("target", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        condition = str(arguments.get("condition") or "").strip().lower()
        target = str(arguments.get("target") or "").strip()
        if condition not in CONDITIONS:
            return ToolResult.failure(f"unknown condition '{condition}': use one of {', '.join(CONDITIONS)}")
        if not target:
            return ToolResult.failure("target is required")
        if context.restricted or not context.computer_access:
            return ToolResult.failure("wait_for needs access to this computer")
        services: SettingsView = context.services
        settings = services.settings.agent
        cap = float(getattr(settings, "wait_for_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)
        try:
            timeout = float(arguments.get("timeout") or DEFAULT_TIMEOUT_S)
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT_S
        timeout = max(0.5, min(timeout, cap))
        contains = str(arguments.get("contains") or "")
        try:
            pattern = re.compile(str(arguments["regex"])) if arguments.get("regex") else None
        except re.error as exc:
            return ToolResult.failure(f"invalid regex: {exc}")
        try:
            probe, what = self._probe(condition, target, contains, pattern, arguments.get("status"), context)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        return await poll(probe, what, timeout, context)

    def _probe(self, condition: str, target: str, contains: str, pattern: re.Pattern | None, status,
               context: ToolContext) -> tuple[Probe, str]:
        if condition == "port":
            try:
                host, port = _host_port(target)
            except ValueError:
                raise ValueError(f"invalid host:port '{target}'")

            async def port_probe() -> tuple[bool, str, bool]:
                try:
                    _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=1.5)
                except (OSError, asyncio.TimeoutError) as exc:
                    return False, f"{type(exc).__name__}: {exc}"[:200] if str(exc) else type(exc).__name__, False
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
                return True, f"{host}:{port} accepts connections", False
            return port_probe, f"port {host}:{port}"

        if condition == "http":
            url = target if "://" in target else f"http://{target}"
            if not url.lower().startswith(("http://", "https://")):
                raise ValueError("http needs an http(s) URL")
            expected = int(status) if str(status or "").strip().isdigit() else None

            def fetch() -> tuple[int, str]:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                try:
                    with opener.open(urllib.request.Request(url, method="GET"), timeout=3) as response:
                        return response.status, response.read(READ_LIMIT).decode(errors="replace")
                except urllib.error.HTTPError as error:
                    return error.code, (error.read(READ_LIMIT) or b"").decode(errors="replace")

            async def http_probe() -> tuple[bool, str, bool]:
                try:
                    code, body = await asyncio.to_thread(fetch)
                except Exception as exc:
                    return False, f"{type(exc).__name__}: {exc}"[:200], False
                status_ok = code == expected if expected is not None else code < 500
                line = _matches(body, contains, None)
                if status_ok and line is not None:
                    return True, f"{url} answered {code}" + (f", body contains {contains!r}" if contains else ""), False
                return False, f"{url} answered {code}" + (f" (waiting for {expected})" if not status_ok and expected else "") + \
                    (f", body does not contain {contains!r} yet" if line is None else ""), False
            return http_probe, f"HTTP {url}"

        if condition == "file":
            path = resolve_target(target, context.code_root)

            async def file_probe() -> tuple[bool, str, bool]:
                if not path.exists():
                    return False, f"{path} does not exist yet", False
                line = _matches(await asyncio.to_thread(_read_tail, path), contains, pattern) if path.is_file() else ""
                if line is None:
                    return False, f"{path} exists but does not match yet", False
                return True, f"{path} exists" + (f"; matching line: {line}" if line else ""), False
            return file_probe, f"file {path}"

        shells = getattr(context.services, "shells", None)
        name = re.sub(r"[^\w-]+", "_", target).strip("_")
        if shells is None or name not in shells.background(context.conversation_id):
            running = ", ".join(shells.background(context.conversation_id)) if shells is not None else ""
            raise ValueError(f"no background process named '{target}' in this chat"
                             + (f" (running: {running})" if running else " (start one with shell_session action=start)"))
        process = shells.background(context.conversation_id)[name]

        if condition == "exited":
            async def exited_probe() -> tuple[bool, str, bool]:
                code = process.process.returncode
                if code is None:
                    return False, f"{name} is still running", False
                tail = "\n".join(_read_tail(process.log_path).strip().splitlines()[-15:])
                return True, f"{name} exited with code {code}\n--- log tail ---\n{tail}", False
            return exited_probe, f"process {name} to exit"

        if not contains and pattern is None:
            raise ValueError("log needs 'contains' or 'regex'")

        async def log_probe() -> tuple[bool, str, bool]:
            text = await asyncio.to_thread(_read_tail, process.log_path)
            line = _matches(text, contains, pattern)
            if line is not None:
                return True, f"log of {name} matched: {line}", False
            code = process.process.returncode
            if code is not None:
                tail = "\n".join(text.strip().splitlines()[-15:])
                return False, f"{name} exited with code {code} before the log matched\n--- log tail ---\n{tail}", True
            return False, f"log of {name} does not match yet ({process.log_path})", False
        return log_probe, f"log of {name}"


async def poll(probe: Probe, what: str, timeout: float, context: ToolContext | None = None) -> ToolResult:
    """Polls with backoff until the probe is met, final, or the time is up."""
    started = time.monotonic()
    delay = FIRST_DELAY_S
    last_progress = started
    state = ""
    while True:
        met, state, final = await probe()
        elapsed = time.monotonic() - started
        if met:
            return ToolResult(f"Condition met after {elapsed:.1f} s: {state}")
        if final:
            return ToolResult(f"Condition can no longer be met (after {elapsed:.1f} s): {state}", ok=False)
        if elapsed >= timeout:
            return ToolResult(f"Timed out after {elapsed:.1f} s waiting for {what}. Last state: {state}", ok=False)
        if context is not None and time.monotonic() - last_progress >= PROGRESS_EVERY_S:
            last_progress = time.monotonic()
            await context.status(msg("Waiting for {what} ({seconds} s)", what=what, seconds=int(elapsed)))
        await asyncio.sleep(min(delay, max(0.05, timeout - elapsed)))
        delay = min(delay * BACKOFF, MAX_DELAY_S)
