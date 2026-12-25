"""
How much of a file one read shows: the default lines and the byte cap follow the model's context window, and a range
written in start_line is read as the lines it means.
"""

from __future__ import annotations

import re

from engine.core.service_views import ModelAccess
from engine.tools.framework.base import ToolContext

READ_LINES_SMALL, READ_LINES_MEDIUM, READ_LINES_LARGE = 120, 240, 500
SMALL_CONTEXT_MAX, MEDIUM_CONTEXT_MAX = 8192, 16384
MIN_READ_BYTES = 4096
LINE_SPAN = re.compile(r"\[?\s*(\d+)\s*(?:,|-|–|:|\.\.)\s*(\d+)\s*\]?")


def planned_context_tokens(context: ToolContext) -> int:
    """Context window planned for the chat's model (memory planner decision), else the configured num_ctx."""
    services: ModelAccess = context.services
    planner = getattr(services, "memory_planner", None)
    decided = (getattr(planner, "_decisions", None) or {}).get(context.model_name) or {}
    try:
        return int(decided.get("num_ctx") or services.settings.ollama.num_ctx)
    except (AttributeError, TypeError, ValueError):
        return 0


def default_read_lines(context_tokens: int) -> int:
    if 0 < context_tokens <= SMALL_CONTEXT_MAX:
        return READ_LINES_SMALL
    if 0 < context_tokens <= MEDIUM_CONTEXT_MAX:
        return READ_LINES_MEDIUM
    return READ_LINES_LARGE


def read_byte_cap(setting: int, context_tokens: int) -> int:
    """Byte cap of one read: the setting, lowered to about a quarter of the window (~4 bytes per token) when small."""
    cap = max(int(setting or 65536), MIN_READ_BYTES)
    return min(cap, max(context_tokens, MIN_READ_BYTES)) if context_tokens > 0 else cap


def line_range(arguments: dict) -> dict:
    """
    A range in start_line ("115,200", "115-200") is the first line and the count it means: refused as "not an integer"
    it was sent again the same way (v2/13, 2026-12-24: three times in a row).
    """
    span = LINE_SPAN.fullmatch(str(arguments.get("start_line") or "").strip())
    if span is None:
        return arguments
    first, last = int(span.group(1)), int(span.group(2))
    if not 1 <= first <= last:
        return arguments
    return {**arguments, "start_line": first, "max_lines": arguments.get("max_lines") or last - first + 1}


__all__ = ["default_read_lines", "line_range", "planned_context_tokens", "read_byte_cap"]
