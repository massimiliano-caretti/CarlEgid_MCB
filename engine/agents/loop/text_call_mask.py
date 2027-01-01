"""
Tool calls written as text never reach the chat while the answer streams (2026-11-27; a weakness reported for Unsloth
Studio too: tool-call tokens leaking into the visible answer).

A small model sometimes writes its call in the answer (<tool_call>{...}, <function=...>, [TOOL_CALLS]...) instead of
the native format; tool_call_repair recovers it after the stream, but the tokens were already shown and stayed in the
live answer. The mask lets the prose before a call marker through and holds everything from the marker on (a piece
ending with the start of a marker is held until the next piece decides). After the stream:
  - a call was recovered: the held text is dropped (the call shows as a tool step);
  - none was: release() gives the held text back, so prose that only mentions a marker is never lost.

  mask = TextCallMask(); shown = mask.feed(piece) ... ; rest = mask.release()
"""

from __future__ import annotations

MARKERS = (
    "<tool_call>", "<function=", "<|tool_call", "<|python_tag|>", "[TOOL_CALLS]", "<TOOLCALL>", "<minimax:tool_call>",
    "<invoke name=", "<|tool_calls_section_begin|>", "<｜tool▁calls▁begin｜>", "<｜tool▁call▁begin｜>",
    "<|channel|>", "functools[",
)
LONGEST = max(len(marker) for marker in MARKERS)


class TextCallMask:
    def __init__(self) -> None:
        self._pending = ""          # text not shown yet: a possible marker start, or everything after a marker
        self.held = False           # a marker was seen: the rest of the answer is held

    def feed(self, piece: str) -> str:
        """The part of the stream that can be shown now."""
        if self.held:
            self._pending += piece
            return ""
        text = self._pending + piece
        found = [index for index in (text.find(marker) for marker in MARKERS) if index >= 0]
        if found:
            cut = min(found)
            self.held, self._pending = True, text[cut:]
            return text[:cut]
        keep = _partial_marker_tail(text)
        self._pending = text[len(text) - keep:] if keep else ""
        return text[:len(text) - keep] if keep else text

    def release(self) -> str:
        """The held text, when no call was recovered from it."""
        rest, self._pending = self._pending, ""
        return rest


def _partial_marker_tail(text: str) -> int:
    """Length of the longest end of text that is the start of a marker (0 = none)."""
    for size in range(min(LONGEST - 1, len(text)), 0, -1):
        tail = text[-size:]
        if any(marker.startswith(tail) for marker in MARKERS):
            return size
    return 0


__all__ = ["MARKERS", "TextCallMask"]
