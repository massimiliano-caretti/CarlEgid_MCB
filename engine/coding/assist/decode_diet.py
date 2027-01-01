"""
Decode diet of a coding turn (agent.decode_diet: off | auto = size class small | on; off until a GPU run).

On a 9B at about 30 tokens/s every generated token is time out of the turn's budget. The night trial ca0-new3arm-r1
(docs/research/2026-12-22-decode-diet.md, measured by scripts/bench/decode_diet.py) spent 1,998 s of its 2,892 s
decoding. On its 12 tuning tasks, 7,099 generated tokens (225 s) were edit lines written twice: old_text copied from
the file and the same lines again in new_text, beyond one anchor line on each side of each change; the changes
themselves, with their anchors, were 5,220. One edit (v2/06) re-sent a 198-line test file to change 48 characters:
3,212 tokens, 91 s. A further 1,071 tokens were one-line narration next to a tool call ("Now let me run the tests").
The model's own reasoning (thinking, plans, hypotheses) is NOT touched: thinking is already off on mechanical steps
(adaptive_thinking.py), and the prose plans feed the debugging protocol.

With the setting on for the turn's model, two things change, and the tool schemas do not:

  prompt_note()   one sentence added to the model's editing tip (edit_format.py, sticky per chat: the prefix stays
                  stable): old_text holds only the lines that change plus one unique line next to them, never the
                  whole file, and new_text the same lines as they must become; no narration before a tool call.
  after_call()    after an edit_file / multi_edit that re-sent at least UNCHANGED_LINES lines it did not change (beyond
                  one anchor line on each side of each change) and at least EXCESS_TOKENS tokens for them, a short
                  note says how many, at most NOTES_PER_TURN times per turn. The edit itself is never refused nor
                  changed.

edit_cost() is the measure both use, and the replay of scripts/bench/decode_diet.py uses it too.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

EDIT_TOOLS = frozenset({"edit_file", "multi_edit"})
UPTO_MARKER = "[upto]"                  # an anchored edit (engine/tools/files/edit.py): already lean, never counted
ANCHOR_LINES = 1                        # unchanged lines kept on each side of a change (to place it uniquely)
UNCHANGED_LINES = 8                     # unchanged lines re-sent by one edit call before the note ...
EXCESS_TOKENS = 150                     # ... and tokens written for nothing (about 5 s at 30 tokens/s)
NOTES_PER_TURN = 2
CODE_TOKENS_PER_CHAR = 0.252            # fitted on the trial's 155 calls (scripts/bench/decode_diet.py)

# The anchored form HEAD[upto]TAIL is NOT suggested here: it replaces the whole span with new_text, so a short new_text
# would delete the rest of the span. new_text always repeats the anchor lines (else they would be deleted).
PROMPT_NOTE = ("Every token you write costs time: in edit_file / multi_edit, old_text = only the lines that change plus "
               "one unique line next to them, never a whole file, and new_text = those same lines as they must become; "
               "do not narrate a tool call before making it (\"Now let me run the tests\").")
EDIT_NOTE = ("[Edit size] Your last edit re-sent {lines} unchanged lines (about {tokens} tokens written twice, in "
             "old_text and again in new_text). Next edits: old_text = only the lines that change plus one unique line "
             "next to them, new_text = those same lines as they must become.")


@dataclass(frozen=True)
class EditCost:
    """What one edit call wrote, against what it needed (characters; lines re-sent unchanged)."""
    sent_chars: int = 0                 # old_text + new_text of every edit of the call
    needed_chars: int = 0               # the changed lines on both sides plus ANCHOR_LINES on each side of a change
    unchanged_lines: int = 0            # lines re-sent unchanged beyond the anchors (each written twice)

    @property
    def excess_chars(self) -> int:
        return max(0, self.sent_chars - self.needed_chars)

    @property
    def excess_tokens(self) -> int:
        return round(self.excess_chars * CODE_TOKENS_PER_CHAR)

    def __add__(self, other: "EditCost") -> "EditCost":
        return EditCost(self.sent_chars + other.sent_chars, self.needed_chars + other.needed_chars,
                        self.unchanged_lines + other.unchanged_lines)


def edit_cost(old_text: str, new_text: str, anchors: int = ANCHOR_LINES) -> EditCost:
    """The cost of one old_text -> new_text: a line diff; every unchanged run keeps `anchors` lines next to each change
    it touches (on both sides of the edit), the rest of it is re-sent context."""
    import difflib

    old, new = str(old_text or ""), str(new_text or "")
    sent = len(old) + len(new)
    if UPTO_MARKER in old:
        return EditCost(sent, sent, 0)
    old_lines, new_lines = old.splitlines(True), new.splitlines(True)
    opcodes = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False).get_opcodes()
    if all(tag == "equal" for tag, *_ in opcodes):
        return EditCost(sent, sent, 0)                     # no change at all: nothing to say about its size
    needed, unchanged = 0, 0
    for index, (tag, a0, a1, b0, b1) in enumerate(opcodes):
        if tag != "equal":
            needed += sum(map(len, old_lines[a0:a1])) + sum(map(len, new_lines[b0:b1]))
            continue
        run = old_lines[a0:a1]
        before = anchors if index > 0 else 0                # lines after the previous change
        after = anchors if index < len(opcodes) - 1 else 0  # lines before the next change
        keep = set(range(min(before, len(run)))) | set(range(max(0, len(run) - after), len(run)))
        needed += 2 * sum(len(run[i]) for i in keep)
        unchanged += len(run) - len(keep)
    return EditCost(sent, needed, unchanged)


def edits_of(name: str, arguments: dict) -> list[tuple[str, str]]:
    """(old_text, new_text) of every edit of an edit_file / multi_edit call ([] for other tools)."""
    if name not in EDIT_TOOLS or not isinstance(arguments, dict):
        return []
    items = arguments.get("edits") if name == "multi_edit" else [arguments]
    return [(str(item.get("old_text") or ""), str(item.get("new_text") or ""))
            for item in (items if isinstance(items, list) else []) if isinstance(item, dict)]


def call_cost(name: str, arguments: dict, anchors: int = ANCHOR_LINES) -> EditCost:
    total = EditCost()
    for old, new in edits_of(name, arguments):
        total = total + edit_cost(old, new, anchors)
    return total


def worth_a_note(cost: EditCost) -> bool:
    """The edit re-sent enough unchanged text to be told (lines and tokens: a few long lines, or many short ones)."""
    return cost.unchanged_lines >= UNCHANGED_LINES and cost.excess_tokens >= EXCESS_TOKENS


# --------------------------------------------------------------------------- #
# The setting
# --------------------------------------------------------------------------- #

def wanted_for_profile(profile, settings) -> bool:
    """agent.decode_diet for a model profile (the editing tip, decided once per chat): auto = size class small."""
    try:
        from engine.llm.catalogue.model_profile import AUTO, ON, SMALL, mode_setting
        mode = mode_setting(settings, "decode_diet", "off")
        return mode == ON or (mode == AUTO and getattr(profile, "size_class", "") == SMALL)
    except Exception:                                      # a help: never breaks the tool choice
        return False


def prompt_note(profile, settings) -> str:
    """The sentence of the editing tip ("" when the setting is off for the model)."""
    return PROMPT_NOTE if wanted_for_profile(profile, settings) else ""


@dataclass
class _TurnState:
    notes: int = 0


def _state(loop) -> _TurnState | None:
    """The turn's state when the setting is on for its coding turn (decided once per loop); None when off."""
    cached = loop.__dict__.get("_decode_diet") if hasattr(loop, "__dict__") else None
    if cached is not None:
        return cached or None
    state: _TurnState | bool = False
    config = getattr(loop, "_config", None)
    try:
        if config is not None and getattr(config, "coding", False):
            from engine.llm.catalogue.model_profile import on_for_size
            agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
            if on_for_size(agent, "decode_diet", getattr(config, "model", None), "off"):
                state = _TurnState()
    except Exception as exc:                               # a help: off on any doubt
        logger.debug("decode_diet not read: %s", exc)
    try:
        loop._decode_diet = state
    except Exception:
        pass
    return state or None


def after_call(loop, call: dict, result, denied: bool) -> str:
    """After a tool call ran: the note on an edit that re-sent many unchanged lines ("" = none). The edit itself, its
    result and the turn's progress are unchanged."""
    name = str((call or {}).get("name") or "")
    if denied or name not in EDIT_TOOLS:
        return ""
    state = _state(loop)
    if state is None or state.notes >= NOTES_PER_TURN:
        return ""
    cost = call_cost(name, (call or {}).get("arguments") or {})
    if not worth_a_note(cost):
        return ""
    state.notes += 1
    note = EDIT_NOTE.format(lines=cost.unchanged_lines, tokens=f"{cost.excess_tokens:,}")
    loop.add_note(note)
    loop._trace.event("decode_diet", f"edit re-sent {cost.unchanged_lines} unchanged lines "
                                     f"(~{cost.excess_tokens} tokens)", problem=False)
    return note


__all__ = ["EDIT_NOTE", "EXCESS_TOKENS", "EditCost", "PROMPT_NOTE", "UNCHANGED_LINES", "after_call", "call_cost",
           "edit_cost", "edits_of", "prompt_note", "wanted_for_profile", "worth_a_note"]
