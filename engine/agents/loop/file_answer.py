"""
A turn that made a file always ends with a short answer (agent.files_answer, on by default; false = as before).

THE REAL CASE (2026-10-16, qwen3-vl:8b at 47-54% on the GPU): generate_music started ComfyUI, which
unloaded the chat model to free the GPU; the music file was made (266 s) and the loop asked the model for its
answer, but the model had to be loaded again and re-read the whole 14,500-token prompt mostly on the CPU (the step
before had waited 852 s for its first token). After 6 minutes with nothing on screen the owner pressed stop: the
model call was cancelled with no text, nothing was saved after the tool result, and the turn ended with NO answer
-- the file was only an attachment of the tool card.

  stopped   the turn is cancelled (stop, a closing interface) after a tool made files in this turn and before any
            answer text was saved after them: one short assistant message, written by the system and saved (never a
            model call), names the files ("Stopped before the answer was written. Made in this turn: x.mp3.");
            a partial answer already saved by the model call (the "*[answer interrupted]*" copy) is left as it is
  empty     the loop ends with an empty final answer (the one reminder of EMPTY_ANSWER_NUDGE did not help) after a
            tool made files: the same short message, as a system-written final answer

  silent    the loop ends with an empty final answer and NO file was made (the same agent.files_answer): never an
            empty message on screen. Live 2026-11-17 (messages 13715 and 13720):
            the chat's "Plan first" switch was on, qwen3.5:9b (5% in GPU memory, 3 tokens/s) called install_package
            and edit_file, both refused by plan mode, and after 4 and 8 minutes the turn saved an EMPTY answer twice.
            Now a system-written answer says what happened from the facts of the turn: the tools plan mode refused
            and how to let the changes run, or else that the model wrote nothing and which tools it used.

Only the main loop streamed to the person (never a sub-agent run); the text is localized in the turn's language.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.i18n import localized, mark, msg

logger = logging.getLogger(__name__)

STOPPED = mark("Stopped before the answer was written. Made in this turn: {files}.")
MADE = mark("Here is what I made in this turn: {files}.")
PLAN_REFUSED = mark("Nothing was changed: \"Plan first\" is on for this chat, so these tools were refused: {tools}. "
                    "Turn \"Plan first\" off to let me make the changes, or ask me for the plan.")
SILENT_TOOLS = mark("The model ended this step without writing an answer. Tools used in this turn: {tools}. "
                    "Send the request again, or tell me how to proceed.")
SILENT = mark("The model ended this step without writing an answer. Send the request again, or tell me how to proceed.")
PLAN_REFUSAL_MARK = "is not available in PLAN MODE"
MAX_TOOL_NAMES = 6
MAX_NAMES = 5
TOLD = "_files_told"           # loop attribute: how many produced files an answer text already followed


def enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "files_answer", True)) and bool(getattr(getattr(loop, "_config", None),
                                                                       "stream_to_user", False))


def told(loop: Any) -> None:
    """An answer text was saved: the files made so far are accounted for."""
    setattr(loop, TOLD, len(getattr(loop, "produced_files", None) or []))


def untold(loop: Any) -> list[dict]:
    """The files made in this turn after the last saved answer text."""
    return list(getattr(loop, "produced_files", None) or [])[int(getattr(loop, TOLD, 0) or 0):]


def text(loop: Any, template: str) -> str:
    files = untold(loop)
    names = [str(info.get("name") or info.get("path") or "file") for info in files[-MAX_NAMES:]]
    if len(files) > MAX_NAMES:
        names.insert(0, f"... (+{len(files) - MAX_NAMES})")
    return localized(msg(template, files=", ".join(names)), getattr(getattr(loop, "_ctx", None), "language", "") or "")


def empty_answer(loop: Any, content: str) -> str:
    """The text of an empty final answer ("" = nothing to add: the answer as it is)."""
    desk = getattr(loop, "desk_turn", None)
    if desk is not None and desk.closing:                 # a desktop request's plan went through: told from its steps
        return desk.closing
    if (content or "").strip():
        return ""
    if desk is not None and (unanswered := desk.unanswered(loop)):   # its steps named as not done, no round
        return unanswered
    if enabled(loop) and untold(loop):
        logger.info("Final answer empty after a tool made files: a short answer names them")
        return text(loop, MADE)
    if not _fallback_enabled(loop):
        return ""
    language = getattr(getattr(loop, "_ctx", None), "language", "") or ""
    log = list(getattr(loop, "tool_log", None) or [])
    outputs = list(getattr(loop, "tool_outputs", None) or [])
    refused = _unique(name for (name, ok), output in zip(log, outputs)
                      if not ok and PLAN_REFUSAL_MARK in str(output or ""))
    if refused:
        logger.info("Final answer empty after plan mode refused %s: a short answer says so", ", ".join(refused))
        return localized(msg(PLAN_REFUSED, tools=", ".join(refused)), language)
    used = _unique(name for name, _ in log)
    logger.info("Final answer empty with no file made: a short answer says so")
    if used:
        return localized(msg(SILENT_TOOLS, tools=", ".join(used)), language)
    return localized(msg(SILENT), language)


def _fallback_enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "files_answer", True)) and bool(getattr(getattr(loop, "_config", None),
                                                                                "stream_to_user", False))


def _unique(names) -> list[str]:
    seen: list[str] = []
    for name in names:
        if name and name not in seen:
            seen.append(name)
    return seen[:MAX_TOOL_NAMES]


def on_stop(loop: Any) -> None:
    """The turn was cancelled: a short saved answer when files were made and no answer text followed. Never raises."""
    try:
        if not enabled(loop) or not untold(loop) or getattr(loop, "_interrupted_text_saved", False):
            return
        from engine.core.ids import new_id

        loop._transcript.add_assistant(text(loop, STOPPED), "", [], loop._config.model.name, new_id())
        told(loop)
        logger.info("Turn stopped after a tool made files: a short answer names them")
    except Exception as exc:
        logger.warning("Short answer of a stopped turn not saved: %s", exc)


__all__ = ["STOPPED", "MADE", "PLAN_REFUSED", "SILENT", "SILENT_TOOLS", "enabled", "told", "untold", "text", "empty_answer", "on_stop"]
