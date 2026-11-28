"""
Internal memory names out of the final answer (memory.strip_names, off by default; the real case of 2026-10-16,
qwen3-vl:8b): the answer of a personal chat turn cited the memories it was given like sources, "...e voci cantanti
[user-interest-orchestral-compositions]" and "come nel progetto FTIR [project] carlegid-ftir-tumor-segmentation-project",
copying a heading of the memories section ("### <name> [about the user] [memory, ...]") and a line of the long-term
memory index ("- [project] <name> - <description>").

A deterministic post-process of the FINAL answer (never a tool call's text): it removes ONLY exact matches of what THIS
turn's prompt gave the model -- the names of the memories in its system prompt's index and in its turn note, with their
[type] labels and the [memory, saved ...] label -- and never any other bracketed text (a web citation [1], a markdown
link, a checkbox [x]) nor anything inside a code block. A bare name is removed only when it is kebab-case (it has a
hyphen and BARE_MIN characters: "user-name", never an ordinary word). When the answer changes, the streamed copy is replaced
(engine/agents/loop/answer_rewrite.py) and the saved history holds only the cleaned text.

  given(*texts)        -> (names, labels)      what the prompt texts carry
  clean(text, names, labels) -> text           the answer without them (unchanged when nothing matches)
  review(loop, turn, message_id) -> message_id the loop hook (off / not a personal turn / nothing found: unchanged)
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

INDEX_LINE = re.compile(r"^- \[(?P<type>[^\]\n]{1,40})\] (?P<name>[\w][\w.-]{1,80}) - ", re.MULTILINE)
HEADING = re.compile(r"^### (?P<name>[\w][\w.-]{1,80}) \[(?P<type>[^\]\n]{1,40})\] \[memory\b", re.MULTILINE)
MEMORY_LABEL = r"\[memory(?:, [^\]\n]{0,60})?\]"
FENCE = re.compile(r"(```.*?```|`[^`\n]*`)", re.DOTALL)
CUT = "\x00"                  # where a name was removed (the text around it is never touched)
BARE_MIN = 9                 # a bare name this long at least ("user-name"; never "e-mail" or a short word)


def given(*texts: str) -> tuple[set[str], set[str]]:
    """The memory names and type labels of the prompt texts (the index lines and the memories' headings)."""
    names, labels = set(), set()
    for text in texts:
        for pattern in (INDEX_LINE, HEADING):
            for match in pattern.finditer(text or ""):
                names.add(match.group("name"))
                labels.add(match.group("type"))
    return names, labels


def _mark_prose(text: str, names: list[str], labels: str) -> str:
    """Every exact name / label replaced by CUT (with the blanks before it): the text around is never touched."""
    for name in names:
        quoted = re.escape(name)
        label = rf"(?:\[(?:{labels})\]\s*)?" if labels else ""
        text = re.sub(rf"[ \t]*{label}\[{{1,2}}{quoted}\]{{1,2}}", CUT, text)            # [name], [[name]]
        if labels:
            text = re.sub(rf"[ \t]*\[(?:{labels})\]\s*{quoted}(?![\w-])", CUT, text)      # [project] name
        if "-" in name and len(name) >= BARE_MIN:
            text = re.sub(rf"[ \t]*(?<![\w/.-]){quoted}(?![\w/-])", CUT, text)           # a bare kebab-case name
    if labels:
        text = re.sub(rf"[ \t]*\[(?:{labels})\](?=[\s.,;:!?)\x00]|$)", CUT, text)          # a type label left alone
    return re.sub(rf"[ \t]*{MEMORY_LABEL}", CUT, text)


def _tidy(text: str) -> str:
    """The cuts closed up: "(CUT)" goes, a cut before punctuation or a line end leaves nothing, else one blank."""
    text = re.sub(r"[ \t]+\x00", CUT, text)                 # an inline `name` cut: the blanks before it too
    text = re.sub(r"[ \t]*\(\s*(?:\x00\s*)+\)", CUT, text)
    text = re.sub(r"\x00+[ \t]*(?=[.,;:!?)\n]|$)", "", text)
    text = re.sub(r"\x00+(?=\s)", "", text)
    return re.sub(r"\x00+", " ", text)


def clean(text: str, names: set[str], labels: set[str]) -> str:
    """The answer without the exact memory names and labels given (code blocks and inline code kept as they are)."""
    if not text or not (names or labels):
        return text
    ordered = sorted(names, key=len, reverse=True)
    alternatives = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
    parts = FENCE.split(text)
    out = []
    for index, part in enumerate(parts):
        if index % 2 == 0:
            out.append(_mark_prose(part, ordered, alternatives))
        else:                                                # code is never touched; an inline `name` alone is a cut
            out.append(CUT if part.strip("`") in names else part)
    marked = "".join(out)
    return _tidy(marked).strip() if CUT in marked else text


def enabled(services: SettingsView) -> bool:
    return bool(getattr(getattr(getattr(services, "settings", None), "memory", None), "strip_names", False))


def personal_turn(loop: Any) -> bool:
    """The main chat loop streamed to the person: not coding, not plan mode, not a delegated run."""
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if config is None or context is None or not getattr(config, "stream_to_user", False) or getattr(config, "coding", False):
        return False
    return not (getattr(context, "plan_mode", False) or getattr(context, "delegation_depth", 0))


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for a final answer before it is saved: the message id to save it under. Never raises."""
    try:
        if not enabled(getattr(loop, "_services", None)) or not personal_turn(loop):
            return message_id
        names, labels = given(str(getattr(loop, "_stable_prompt", "") or ""), str(getattr(loop, "_turn_note", "") or ""))
        text = clean(turn.content or "", names, labels)
        if text == (turn.content or "") or not text.strip():
            return message_id
        from engine.agents.loop.answer_rewrite import replace_streamed

        logger.info("Memory names removed from the final answer")
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("memory_names", "internal memory names removed from the answer", problem=True)
        return await replace_streamed(loop, turn, message_id, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Memory-name cleaning skipped: %s", exc)
        return message_id


__all__ = ["given", "clean", "enabled", "personal_turn", "review"]
