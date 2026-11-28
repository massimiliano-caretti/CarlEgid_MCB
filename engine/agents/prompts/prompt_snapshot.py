"""
Per-chat snapshot of the stable system prompt (D85, I206).

The stable part of the orchestrator prompt is the start of every request: when it changes between two turns of
the same chat, the backend re-reads the whole prompt (system, tool definitions and the entire history) instead
of only the new messages. Some of its inputs change often without changing what kind of prompt it is:

  - the long-term memory index (the memory extractor saves memories after most turns),
  - the default reply language (the interface language of the request),
  - the project notes of a coding chat (decisions added to .carlegid/knowledge.md, CarlEgid.md edited by the agent),
  - the local models offered to ask_model (a model pulled or removed while the chat is open),
  - the conversation summary (rewritten after a turn; a new text is adopted at a cut, see below).
The complex-task section is the router's per-request judgement: it is not in the stable part at all, but in the note of
the turn it applies to (prompts.build_orchestrator_prompt).

These "volatile" inputs are frozen at the chat's first turn (per chat AND model: the window decisions of the
context builder are per chat and model too). A later change goes in the TURN NOTE of the turn where it appears, as
a short "updates since the start of this chat" block: the note is saved with its user message and rendered the
same way afterwards, so the prefix only grows. The delta is cumulative (every change since the snapshot), so the
latest note alone is always complete, even after a compaction dropped the older notes.

A new snapshot is taken (the system prompt changes once, as before this module) when:
  - anything else in the stable part changes: mode of the turn (conversation <-> coding, plan, lean), standing
    instructions, CarlEgid.chat.md, the agent of the turn... The comparison is
    exact: the prompt built with the frozen values must be byte-identical to the snapshot, otherwise it is rebuilt
    from the live values. The instruction files therefore reach exactly the turns they reached before (I128/D40b):
    whether the project notes are present at all is part of the snapshot's key, never a delta;
  - a line of the project notes was removed or rewritten (only ADDED lines, e.g. a decision appended to
    .carlegid/knowledge.md, travel as a delta: the instruction files are never contradicted by a note);
  - a compaction dropped old turn notes since the snapshot and there is something to deliver (the summary/trim
    already broke the prefix there);
  - the window was cut (a deliberate cut: the history breaks there anyway) and the summary has a new text. Between
    cuts a rewritten summary waits: of 19 traced rewrites, the ones without a cut re-read a prompt that had no other
    reason to change. Until the next cut the messages it adds are reachable with recall_context, and not summarised
    in the prompt. A summary gone (the chat was rewound) is adopted at once;
  - the delta grew larger than MAX_DELTA_CHARS (folded back into the system prompt).
Snapshots survive a restart of the engine when the store is set (prompt_state.py): a restart is not a cut.

The model is in the key: "Active model" and the prompt it opens never move inside a key, and another model has its own
cached prompt (a switch re-reads whatever msg0 says). The key's reason to exist is the window, which is per model too.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from typing import Callable

from engine.agents.prompts.prompts import LANGUAGE_NAMES, PromptContext, PromptParts

# Inputs of the stable part that are frozen per chat (their later changes go in the turn note)
VOLATILE_FIELDS = ("memory_index", "reply_language", "project_notes", "available_models", "conversation_summary")
# A larger delta is folded back into the system prompt (one re-read instead of an ever longer note)
MAX_DELTA_CHARS = 2400
MAX_SNAPSHOTS = 256
UPDATES_TITLE = "## Updates since the start of this chat (they take precedence over the system prompt)"
MEMORY_ENTRY = re.compile(r"^- \[(?P<type>[^\]]*)\] (?P<name>.+?) - ")


@dataclass
class Snapshot:
    stable: str                  # the stable part sent at the snapshot
    values: dict                 # the frozen volatile inputs
    flags: tuple                 # what must match outside the prompt text (memory switches, project notes present)
    note_frontier: float         # the window's turn-note frontier when it was taken
    window_cut: float = 0        # the window's cut when it was taken


@dataclass
class Resolution:
    """What a turn sends: the context to build the stable part from, and the delta for its turn note."""
    context: PromptContext
    updates: str
    refreshed: bool              # True = a new snapshot was taken (the system prompt changed)


def _lines(text: str) -> list[str]:
    return [line for line in (text or "").splitlines() if line.strip()]


def _memory_updates(frozen: str, live: str) -> list[str]:
    """New / updated entries of the memory index, and the names no longer listed in it."""
    if frozen == live:
        return []
    old, new = _lines(frozen), _lines(live)
    old_set, new_set = set(old), set(new)
    added = [line for line in new if line not in old_set]
    names_now = {m.group("name") for m in map(MEMORY_ENTRY.match, new) if m}
    gone = []
    for line in old:
        if line in new_set:
            continue
        match = MEMORY_ENTRY.match(line)
        name = match.group("name") if match else line
        if name not in names_now:                    # an updated entry is listed with the new ones
            gone.append(name)
    out = []
    if added:
        out.append("### Long-term memory index: new or updated entries\n" + "\n".join(added))
    if gone:
        out.append("### No longer in the long-term memory index (deleted, changed or replaced by newer ones)\n"
                   + "\n".join(f"- {name}" for name in gone))
    return out


def notes_lines_removed(frozen: str, live: str) -> bool:
    """
    A line of the project notes is gone (a rule or warning removed, an instruction rewritten): the instruction files
    must then reach the model exactly as they are now, so the snapshot is taken again (never "ignore line X").
    """
    return frozen != live and bool(set(_lines(frozen)) - set(_lines(live)))


def _notes_updates(frozen: str, live: str) -> list[str]:
    """Lines added to the project notes (a decision in .carlegid/knowledge.md, a new rule) since the snapshot."""
    if frozen == live:
        return []
    old_set = set(_lines(frozen))
    added = [line for line in _lines(live) if line not in old_set]
    if not added:
        return []
    return ["### Project notes: lines added since the start of this chat (follow them)\n" + "\n".join(added)]


def context_updates(frozen: PromptContext, live: PromptContext) -> str:
    """The delta block of the turn note between the frozen and the live inputs ("" = nothing changed)."""
    parts: list[str] = []
    if live.model_has_tools and frozen.reply_language != live.reply_language:
        language = LANGUAGE_NAMES.get(live.reply_language, LANGUAGE_NAMES["en"])
        parts.append(f"### Default reply language\nAnswer in the user's language (by default {language}).")
    if list(frozen.available_models or ()) != list(live.available_models or ()):
        parts.append("### Local models available for ask_model now\n" + (", ".join(live.available_models) or "none"))
    if not (live.coding_task and live.no_personal_context):      # no index in this prompt: no delta of it either
        parts += _memory_updates(frozen.memory_index, live.memory_index)
    parts += _notes_updates(frozen.project_notes, live.project_notes)
    return f"{UPDATES_TITLE}\n\n" + "\n\n".join(parts) if parts else ""


class PromptSnapshots:
    """Snapshots of the stable prompt of the most recent chats (in memory, like the window decisions)."""

    def __init__(self, max_items: int = MAX_SNAPSHOTS, store=None):
        self._items: OrderedDict[tuple, Snapshot] = OrderedDict()
        self._max = max_items
        self._store = store            # prompt_state.PromptStateStore (None = in memory only)

    def get(self, key: tuple) -> Snapshot | None:
        snapshot = self._items.get(key)
        if snapshot is None and self._store is not None:
            saved = self._store.load_snapshot(key)
            if saved:
                snapshot = self._items[key] = Snapshot(**{**saved, "flags": tuple(saved.get("flags") or ())})
        return snapshot

    def _save(self, key: tuple, snapshot: Snapshot) -> None:
        if self._store is not None:
            self._store.save_snapshot(key, asdict(snapshot))

    def forget(self, key: tuple) -> None:
        self._items.pop(key, None)

    def resolve(self, key: tuple, live: PromptContext, build: Callable[[PromptContext], PromptParts], *,
                flags: tuple = (), note_frontier: float = 0, window_cut: float = 0, commit: bool = True) -> Resolution:
        """
        The context the turn builds its stable part from (the frozen inputs when nothing structural changed) and
        the delta for its turn note. commit=False: a preview (sizing before the turn), nothing is stored.
        """
        snapshot = self.get(key)
        if snapshot is not None and snapshot.flags == flags:
            frozen = replace(live, **snapshot.values)
            new_summary = frozen.conversation_summary != live.conversation_summary and (
                window_cut != snapshot.window_cut or not live.conversation_summary)
            if (not new_summary
                    and build(frozen).stable == snapshot.stable           # same kind of prompt: only volatile inputs moved
                    and not notes_lines_removed(frozen.project_notes, live.project_notes)):
                updates = context_updates(frozen, live)
                compacted = note_frontier != snapshot.note_frontier
                if not updates or (len(updates) <= MAX_DELTA_CHARS and not compacted):
                    if commit:
                        before = (snapshot.note_frontier, snapshot.window_cut)
                        if not updates:
                            snapshot.note_frontier = note_frontier   # nothing to carry: the frontier is current
                        if frozen.conversation_summary == live.conversation_summary:
                            snapshot.window_cut = window_cut         # this cut needed no new summary
                        if before != (snapshot.note_frontier, snapshot.window_cut):
                            self._save(key, snapshot)
                        self._items.move_to_end(key)
                    return Resolution(frozen, updates, False)
        if commit:
            self._items[key] = Snapshot(build(live).stable, {name: getattr(live, name) for name in VOLATILE_FIELDS},
                                        flags, note_frontier, window_cut)
            self._items.move_to_end(key)
            self._save(key, self._items[key])
            while len(self._items) > self._max:
                self._items.popitem(last=False)
        return Resolution(live, "", True)
