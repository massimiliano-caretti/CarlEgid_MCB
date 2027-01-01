"""
The domain tool kit: what the domain agents' own tools share instead of a private copy per agent.

  DomainTool                    the base of a domain agent's tools (a Tool: group, owner_only, path_scope... as
                                usual); `offline_only = True` marks a tool that must never reach the network at
                                run time: its ensure_online() refuses, and offline_environment() is the environment
                                for the programs it starts
  finish(context, text, files)  the result card: the text cut to agent.max_tool_output_chars, the produced files
  to_json(data, ...)            the JSON text of a result (compact for the model; optionally cut to `limit`)
  megabytes(value)              a "<section>.max_file_mb" setting in bytes
  readable_file(raw, context, max_bytes=, too_large=, ...)
                                a user file named by the model: resolved as run_python / read_file resolve it, it
                                must exist (or be a folder when folder_ok), and a file may not exceed max_bytes; the
                                error classes and texts are the caller's (each agent keeps its own wording)
  has_sensitive_path(arguments, context, keys)
                                True when one of the path arguments names a protected file (~/.ssh, secrets...):
                                the call then needs the user's confirmation (requires_confirmation)
  text_argument / int_argument  a required / typed argument, with the caller's error class
  offline_environment(base, extra)
                                a program's environment with the network closed (dead proxies, git local only)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView

DEAD_PROXY = "http://127.0.0.1:9"          # the discard port: nothing answers, so a fetch fails at once
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
OFFLINE_REFUSAL = "{tool} works offline only: it does not contact {service} (nothing was sent or fetched)."


class DomainTool(Tool):
    """Base of a domain agent's own tools (engine/domains/<family>/<agent>/tools...)."""

    offline_only: bool = False           # True: never reaches the network at run time (ensure_online refuses)

    async def ensure_online(self, context: ToolContext, service: Any, purpose: str = "") -> str:
        """online.ensure_online for this tool: "" = the call may go on, else the refusal text for the model."""
        if self.offline_only:
            return OFFLINE_REFUSAL.format(tool=self.name or type(self).__name__,
                                          service=getattr(service, "label", None) or "the network")
        from engine.domains.framework import online

        return await online.ensure_online(context, service, purpose)


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

def output_limit(context: ToolContext) -> int:
    services: SettingsView = context.services
    return services.settings.agent.max_tool_output_chars


def finish(context: ToolContext, text: str, files: list[Path] | None = None, *, limit: int | None = None) -> ToolResult:
    """The result card: `text` cut to agent.max_tool_output_chars (or `limit`), with the files it produced."""
    return ToolResult(truncate(text, output_limit(context) if limit is None else limit), files=files or [])


def to_json(data: Any, *, indent: int | None = 1, default: Callable[[Any], Any] | None = str,
            separators: tuple[str, str] | None = None, limit: int | None = None) -> str:
    """JSON text (non-ASCII kept), by default indented by one space with str() for other values; cut to `limit`."""
    text = json.dumps(data, ensure_ascii=False, indent=indent, default=default, separators=separators)
    return text if limit is None else truncate(text, limit)


# --------------------------------------------------------------------------- #
# Arguments and files
# --------------------------------------------------------------------------- #

def megabytes(value: Any) -> int:
    """A "max_file_mb" setting in bytes."""
    return int(value) * 1024 * 1024


def readable_file(raw: Any, context: ToolContext, *, max_bytes: int, too_large: str,
                  error: type[Exception] = ValueError, missing: str = "file not found: {path}",
                  missing_error: type[Exception] = FileNotFoundError, folder_ok: bool = False) -> Path:
    """
    The user file `raw` names (resolved like run_python / read_file do). It must exist (a folder too when folder_ok),
    else missing_error(missing); a file over max_bytes raises error(too_large). Both texts take {path} and {name}.
    """
    from engine.coding.workspace.paths import resolve_code_path

    path = resolve_code_path(str(raw or ""), context)
    if not (path.is_file() or (folder_ok and path.is_dir())):
        raise missing_error(missing.format(path=path, name=path.name))
    if path.is_file() and path.stat().st_size > max_bytes:
        raise error(too_large.format(path=path, name=path.name))
    return path


def has_sensitive_path(arguments: dict, context: ToolContext, keys: tuple[str, ...] = ("path", "paths")) -> bool:
    """True when a non-empty string (or list item) of these arguments is a protected path (files.is_sensitive_path)."""
    from engine.tools.files.files import is_sensitive_path

    for key in keys:
        values = arguments.get(key)
        for value in values if isinstance(values, list) else [values]:
            if isinstance(value, str) and value.strip() and is_sensitive_path(value, context):
                return True
    return False


def text_argument(arguments: dict, key: str, *, error: type[Exception] = ValueError, message: str = "") -> str:
    """The stripped text of a required argument; error(message or "<key> is required") when it is missing or empty."""
    value = str(arguments.get(key) or "").strip()
    if not value:
        raise error(message or f"{key} is required")
    return value


def int_argument(arguments: dict, key: str, default: int, *, low: int | None = None, high: int | None = None,
                 error: type[Exception] = ValueError) -> int:
    """An integer argument (default when absent), clamped to [low, high]; error when it is not a whole number."""
    value = arguments.get(key)
    if value is None or value == "":
        number = default
    else:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise error(f"{key} must be a whole number, not {value!r}") from None
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return number


# --------------------------------------------------------------------------- #
# Offline only
# --------------------------------------------------------------------------- #

def offline_environment(base: dict[str, str] | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    """
    The environment of a program that must not reach the network: every proxy variable set to a port that accepts
    nothing, no proxy exception, git limited to local repositories, then `extra` (the program's own switches).
    """
    env = dict(os.environ if base is None else base)
    for name in PROXY_VARIABLES:
        env[name] = DEAD_PROXY
    env["NO_PROXY"] = env["no_proxy"] = ""
    env["GIT_ALLOW_PROTOCOL"] = "file"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.update(extra or {})
    return env
