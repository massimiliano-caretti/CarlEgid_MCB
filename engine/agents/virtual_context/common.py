"""Virtual context: its settings, limits and the text of recall notes and hits (re-exported by the package)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from engine.agents.virtual_context.archive import WHEN, ArchivedItem, SessionArchive, estimate_tokens
from engine.agents.virtual_context.index import tokenize
from engine.agents.virtual_context.retrieval import (
    Hit,
)

logger = logging.getLogger("engine.agents.virtual_context")

RECALL_TOOL = "recall_context"
# The tool is offered when its definition takes at most this share of the history budget (else: callable by name)
RECALL_TOOL_MAX_SHARE = 0.05
RECALL_NOTE_PREFIX = "[Recalled from earlier in this session"
INDEX_HEADER = ("[Session index: older parts of this chat are archived. recall_context(id=N) shows item #N again, "
                "recall_context(query=...) searches them.]")
PREVIEW_CHARS = 120
FILE_READ_TOOLS = {"read_file"}
EMBED_TIMEOUT_S = 20.0
QUERY_EMBED_TIMEOUT_S = 4.0
MAX_EMBED_BATCHES_PER_RUN = 8
# Turn-start fallback (the request has no symbol/path to look for): plain words, stricter match
MIN_MATCHED_WORDS = 2
MAX_MATCHED_WORDS = 3                  # plain words: all its rare words up to this many ("capire"+"dietro" of 3: noise)
FALLBACK_MAX_WORDS = 60                # longer requests bring their own content: no plain-words recall
RARE_WORD_SHARE = 0.03                 # a "rare" word is in at most this share of the archived chunks (min 2)
PLAIN_MIN_COVERAGE = 0.5               # plain words: this share of the request's content words must be in the chunk
NOTE_KINDS = ("step_note", "turn_note")   # the system's own notes: never recalled by themselves (noise, live 10-27)
PLACEHOLDER_CACHE = 4096
MAX_TRACKED_CHATS = 256               # recall clocks kept for the most recent chats only


@dataclass
class VirtualContextConfig:
    enabled: bool = True
    auto_recall: bool = True
    auto_recall_share: float = 0.10       # of the history budget, per automatic recall note
    auto_recall_cooldown_steps: int = 8   # the same chunk is not recalled again within this many steps
    auto_recall_max_chunks: int = 3
    auto_recall_max_per_turn: int = 6
    recall_max_tokens: int = 2000         # default cap of a recall_context result
    file_working_set: bool = True
    embeddings: bool = True
    embed_batch: int = 16
    index_max_lines: int = 10


_DEFAULT_CONFIG = VirtualContextConfig()


def config_of(settings):
    """The live settings section (engine/core/settings.VirtualContextSettings), or the defaults without one."""
    raw = getattr(settings, "virtual_context", None)
    if raw is None:
        return _DEFAULT_CONFIG
    if isinstance(raw, dict):
        known = VirtualContextConfig.__dataclass_fields__
        return VirtualContextConfig(**{k: v for k, v in raw.items() if k in known})
    return raw


def _fmt_tokens(tokens: int) -> str:
    return f"{tokens:,}"


def _position(item: ArchivedItem) -> str:
    if item.step and item.turn:
        return f" at step {item.step} of turn {item.turn}"
    return f" in turn {item.turn}" if item.turn else ""


def describe_item(item: ArchivedItem) -> str:
    """One-line description of an item (headers of recall results, block lines)."""
    size = f", {_fmt_tokens(item.tokens)} tokens{item.written()}"      # written: its "tomorrow" is that day's
    if item.kind == "tool":
        target = f" {item.path}" if item.path else ""
        return f"output of {item.tool_name or 'a tool'}{target}{_position(item)}{size}"
    label = {"user": "user message", "assistant": "assistant message", "step_note": "system note",
             "turn_note": "turn context note"}.get(item.kind, item.kind)
    return f"{label}{_position(item)}{size}"


def format_recall_note(archive: SessionArchive, conversation_id: str, hits: list[Hit]) -> str:
    parts = [f"{RECALL_NOTE_PREFIX}: not the request, background only (archived, no longer in the window; "
             f"recall_context(id=N) shows a whole item){WHEN}]"]
    for hit in hits:
        item = archive.item(conversation_id, hit.number)
        what = describe_item(item) if item else "archived item"
        label = f" [{hit.label}]" if hit.label else ""
        parts.append(f"#{hit.number} ({what}){label}:\n{hit.text.strip()}")
    parts.append(RECALL_NOTE_END)
    return "\n\n".join(parts)


# The recalled items read as the latest words of the chat made a small model answer them, and tell the person what
# they once said of themselves as its own, or its own as theirs (live 2026-10-27): they are marked old and attributed.
RECALL_NOTE_END = ("[End of the recalled items: background only, not the request. OLD parts of this chat, each said by "
                   "whoever its label names (what the person said about themselves is about them, what you said about "
                   "yourself is about you). Answer the person's latest message, not these items.]")


def plain_relevance(request: str, text: str) -> float:
    """Share of the request's content words that the chunk also has (crude stems: multilingual, no model)."""
    from engine.agents.virtual_context.situation import content_words, stems

    asked = stems(content_words(request))
    return len(asked & stems(content_words(text))) / len(asked) if asked else 0.0


def excerpt(text: str, query: str, max_chars: int) -> str:
    """At most max_chars of text, centred on the first line that matches the query (whole lines)."""
    if len(text) <= max_chars:
        return text
    terms = [t for t in set(tokenize(query)) if len(t) > 2]
    lines = text.split("\n")
    # The line matching the most specific terms (whole identifiers weigh more than their parts)
    scores = [sum(len(t) for t in terms if t in line.lower()) for line in lines]
    target = max(range(len(lines)), key=lambda i: (scores[i], -i)) if any(scores) else 0
    start = end = target
    size = len(lines[target]) + 1
    while True:
        grown = False
        for candidate in (end + 1, start - 1):
            if 0 <= candidate < len(lines) and not (start <= candidate <= end):
                if size + len(lines[candidate]) + 1 > max_chars:
                    continue
                size += len(lines[candidate]) + 1
                start, end = min(start, candidate), max(end, candidate)
                grown = True
        if not grown:
            break
    body = "\n".join(lines[start:end + 1])[:max_chars]
    return ("[...]\n" if start > 0 else "") + body + ("\n[...]" if end < len(lines) - 1 else "")


def format_hits(archive: SessionArchive, conversation_id: str, hits: list[Hit], max_tokens: int,
                query: str = "") -> tuple[str, list[int]]:
    """Text of a recall_context(query) result within max_tokens; returns (text, chunk ids shown)."""
    parts, used, shown = [], 0, []
    for hit in hits:
        item = archive.item(conversation_id, hit.number)
        what = describe_item(item) if item else "archived item"
        label = f" [{hit.label}]" if hit.label else ""
        block = f"#{hit.number} ({what}){label}:\n{hit.text.strip()}"
        cost = estimate_tokens(block)
        if shown and used + cost > max_tokens:
            break
        if cost > max_tokens:
            header = f"#{hit.number} ({what}){label}:\n"
            block = header + excerpt(hit.text.strip(), query, max(80, int(max_tokens * 3.5) - len(header)))
            cost = max_tokens
        parts.append(block)
        used += cost
        shown.append(hit.chunk_id)
    return "\n\n".join(parts), shown


# --------------------------------------------------------------------------- #
# The view the context builder works with (one per build)
# --------------------------------------------------------------------------- #

def _never_raises(default):
    """The context builder calls the view while building a request: an archive problem must never break a turn."""
    def wrap(method):
        def safe(self, *args, **kwargs):
            try:
                return method(self, *args, **kwargs)
            except Exception as exc:
                logger.warning("Virtual context: %s failed: %s", method.__name__, exc)
                return default
        safe.__name__ = method.__name__
        safe.__doc__ = method.__doc__
        return safe
    return wrap
