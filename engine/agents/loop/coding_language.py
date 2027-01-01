"""
The final report of a coding turn in another language than the person's (agent.coding_answer_language, T10).

Measured 2026-10-25 (m03): a follow-up in an Italian coding chat was answered in English. A conversation turn is asked
again (language_check.py), but asking a coding turn again could redo the work: here the PROSE of the final report is
translated instead, by one call to the model already loaded, with no chat history. What must never change is kept
out of the translation: fenced code, inline code (identifiers, `path:line` references), URLs. They become markers that
come back verbatim; a translation that loses or duplicates one is not used (the report stays as it was).

One check per turn, only for the main coding agent at the window (never plan, delegated or network-user turns).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.agents.loop.language_check import NAMES, wrong_language

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# What the translation never touches
# --------------------------------------------------------------------------- #

PROTECTED = re.compile(r"```.*?(?:```|$)|~~~.*?(?:~~~|$)|`[^`\n]+`|https?://\S+", re.DOTALL)
MARKER = "⟦{n}⟧"                        # ⟦n⟧: never written by a model on its own
MARKERS = re.compile("⟦(\\d+)⟧")
TRANSLATE = ("You are a translator. Translate the text you receive into {language}, faithfully, keeping its person, "
             "its names and its Markdown. Every marker like ⟦0⟧ stays exactly as it is, in its place. "
             "Write only the translation.")


def protect(text: str) -> tuple[str, list[str]]:
    """The text with each protected part replaced by its marker, and the parts in order."""
    parts: list[str] = []

    def keep(match: re.Match) -> str:
        parts.append(match.group(0))
        return MARKER.format(n=len(parts) - 1)
    return PROTECTED.sub(keep, text or ""), parts


def restore(masked: str, parts: list[str]) -> str:
    """The parts back in place; "" when a marker is missing, repeated or unknown (the translation is not trusted)."""
    found = [int(n) for n in MARKERS.findall(masked or "")]
    if sorted(found) != list(range(len(parts))):
        return ""
    return MARKERS.sub(lambda match: parts[int(match.group(1))], masked)


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "coding_answer_language", True))


def applies(loop: Any) -> bool:
    """The main coding agent's turn at the window."""
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if config is None or context is None or not getattr(config, "coding", False):
        return False
    return bool(getattr(config, "stream_to_user", False)) and not (
        getattr(context, "plan_mode", False) or getattr(context, "restricted", False)
        or getattr(context, "delegation_depth", 0))


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The final report in the person's language (its id may change); unchanged when it already is, or on doubt."""
    if getattr(loop, "_coding_language_done", False) or not applies(loop) \
            or not enabled(getattr(getattr(loop, "_services", None), "settings", None)):
        return message_id
    loop._coding_language_done = True
    text = turn.content or ""
    masked, parts = protect(text)
    request = str(getattr(loop, "echo_request", "") or "")
    interface = str(getattr(loop._ctx, "language", "") or "").lower()[:2]
    found = wrong_language(request, masked, interface)
    if found is None:
        return message_id
    translated = await _translate(loop, masked, NAMES.get(found[0], found[0]))
    result = restore(translated, parts) if translated else ""
    if not result or wrong_language(request, protect(result)[0], interface) is not None:
        return message_id
    from engine.agents.loop.answer_rewrite import replace_streamed

    logger.info("Coding report in %s, the person wrote in %s: translated", found[1], found[0])
    loop._trace.event("final_rewrite", "coding report translated into the person's language", problem=True)
    message_id = await replace_streamed(loop, turn, message_id, result)
    turn.content = result
    return message_id


async def _translate(loop: Any, masked: str, language: str) -> str:
    try:
        reply = await loop._services.ollama.chat(
            loop._config.model.name, [{"role": "system", "content": TRANSLATE.format(language=language)},
                                      {"role": "user", "content": masked}],
            think=False, options={"temperature": 0.2, "num_predict": max(400, len(masked))})
    except Exception:                                    # a help: the report stays as it is
        return ""
    return re.sub(r"<think>.*?</think>", "", str((reply or {}).get("content") or ""), flags=re.DOTALL).strip()
