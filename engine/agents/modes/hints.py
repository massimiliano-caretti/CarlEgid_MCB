"""
"Explain my choices" mode (hints): a per-chat switch of the toolbar.

When it is on, the model is asked to add now and then a short blockquote
starting with "> **Hint:**" that explains a programming choice, grounded in the
code it just examined (the interface shows these blockquotes as hint callouts).

Prompt cache: the instruction is NOT part of the system prompt (that would change the
prompt prefix of the whole chat every time the switch moves). It travels in the turn
note, which is appended to the user message of its turn and saved with it, so the
earlier turns keep rendering byte-identical:
  - the turn where the switch is turned on gets the full instruction,
  - the following turns, while it stays on, a one-line reminder (the full note of an
    old turn may be dropped by a compaction of the context),
  - the turn where it is turned off says to stop; nothing at all while it stays off.
The state is remembered with the chat (conversations.hints_mode).
"""

from __future__ import annotations

from engine.agents.prompts.prompts import PromptParts

HINTS_ON_NOTE = (
    "## \"Explain my choices\" mode: ON\n"
    "The user wants to learn from your work. When you make a programming choice (design, library, algorithm, data "
    "structure, how you fixed a bug), add now and then ONE short blockquote that starts exactly with `> **Hint:**` "
    "and explains WHY, grounded in the code you just examined (name the file or function). At most one or two per "
    "answer, 1-3 sentences each, placed right after the choice it explains; never about code you did not read. Keep "
    "the label `Hint:` in English and write the explanation in the language of the answer."
)
HINTS_REMINDER = ("\"Explain my choices\" mode is still ON: add an occasional short `> **Hint:**` blockquote explaining "
                  "a programming choice, grounded in the code you examined.")
HINTS_OFF_NOTE = ("\"Explain my choices\" mode is now OFF: do not add `> **Hint:**` blockquotes any more "
                  "(unless the user asks).")


def hints_turn_note(previous: bool, enabled: bool) -> str:
    """Text added to the turn note for this turn ("" = nothing to add)."""
    if enabled:
        return HINTS_REMINDER if previous else HINTS_ON_NOTE
    return HINTS_OFF_NOTE if previous else ""


def update_hints_mode(conversations, conversation: dict, enabled: bool) -> str:
    """Remembers the switch with the chat and returns the note of this turn (full instruction only on a change)."""
    previous = bool(conversation.get("hints_mode"))
    if previous != bool(enabled) and conversations is not None:
        conversations.update_conversation(conversation["id"], hints_mode=bool(enabled))
    return hints_turn_note(previous, bool(enabled))


def with_hints_note(parts: PromptParts, note: str) -> PromptParts:
    """Same stable part (prefix untouched), the hints note appended to the dynamic note of the turn."""
    if not note:
        return parts
    return PromptParts(parts.stable, f"{parts.dynamic}\n\n{note}" if parts.dynamic else note)
