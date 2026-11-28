"""The window of the history sent to the model: its state, its plan and its rare compactions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


from engine.llm.context.context_builder.tokens import estimate_text_tokens, estimate_tokens


# Cleaning of old tool results ("observation masking"): the last ones stay whole,
# the older and longer ones become a one-line placeholder. The model has already used that
# information (and its conclusions are in its messages); if it needs it again it runs the tool again.
KEEP_RECENT_TOOL_OUTPUTS = 8
MASK_MIN_CHARS = 600
MASK_PREVIEW_CHARS = 160
# Block policy (see the module docstring): masking happens in blocks, never one result per step
MASK_TRIGGER_TOOL_OUTPUTS = 2 * KEEP_RECENT_TOOL_OUTPUTS
# Turn notes (context of a turn saved with its user message): after a compaction only the latest stays
KEEP_RECENT_TURN_NOTES = 1
TURN_NOTES_MAX_SHARE = 0.15
# Trimming of the oldest messages: in one block, from above TRIM_HIGH_WATER down to TRIM_TARGET of the budget (the
# budget excludes the reply reserve). 0.90 uses the window (the old 0.75 left a quarter idle); 0.70 frees 20% per trim,
# several steps of tool results, so trims stay rare block boundaries of the prefix cache instead of one per step.
TRIM_HIGH_WATER = 0.90
TRIM_TARGET = 0.70
WHOLE_CACHE_TRIM_TARGET = 0.60    # whole-cache models trim deeper: one whole re-read buys more turns (I218 P1-8)
# Label of the turn note appended to the user message of the turn
TURN_NOTE_LABEL = "[Context provided by the system (not written by the user)]"
# Window decisions kept in memory (chats x models) and encoded images kept in memory
MAX_WINDOW_STATES = 256


def mask_tool_output(tool_name: str | None, content: str) -> str:
    """Deterministic placeholder (always the same for the same result: it does not disturb the prompt cache)."""
    preview = " ".join(content[:MASK_PREVIEW_CHARS].split())
    return (f"[Result of {tool_name or 'tool'} already used and omitted to save context ({len(content)} characters). "
            f"Start: {preview}... If you need it again, run the tool again.]")

def with_turn_note(content: str, note: str) -> str:
    """User message with the context note of its turn appended (always rendered the same way)."""
    return f"{content}\n\n{TURN_NOTE_LABEL}\n{note}" if note else content

# Virtual context (engine/agents/virtual_context): the session index (one line per trimmed block, rendered before
# the first kept message) has this much room at most, reserved from the history budget whenever an archive is given
SESSION_INDEX_MAX_TOKENS = 240
SESSION_INDEX_MAX_SHARE = 0.06


class WindowArchive(Protocol):
    """
    Where what leaves the window goes (engine/agents/virtual_context.SessionView). Pure for the builder: the same
    stored message always gets the same placeholder, so the rendering stays deterministic.
    """
    def placeholder(self, stored: dict, reason: str) -> str | None: ...      # reason: masked | superseded
    def file_key(self, stored: dict) -> str | None: ...                      # same key = same file read again
    def archive_trimmed(self, dropped: list[dict]) -> None: ...              # messages moved out by a block trim
    def archive_notes(self, notes: list[dict]) -> None: ...                  # step/turn notes dropped at a compaction
    def session_index(self, cut_seq: float, max_tokens: int) -> str: ...


def session_index_reserve(budget_tokens: int) -> int:
    return max(0, min(SESSION_INDEX_MAX_TOKENS, int(SESSION_INDEX_MAX_SHARE * budget_tokens)))


@dataclass
class ContextSplit:
    """Result of the conversion: messages in the window and messages left out."""
    kept: list[dict]                 # Ollama messages to send
    dropped_stored: list[dict]       # saved messages (store format) outside the window


@dataclass
class WindowState:
    """
    Sticky decisions about the window of one chat with one model (block policy).
    They change only at a compaction; in between, requests only grow at the end.
    """
    cut_seq: int = 0              # first message (seq) inside the window
    tool_frontier: int = 0        # long tool results with seq <= this are masked
    note_frontier: int = 0        # turn notes of user messages with seq <= this are dropped
    compactions: int = 0          # how many compactions happened (diagnostics, tests)
    initialized: bool = False
    # Mid-turn compaction (agents/task_state_compactor.py): summary of the trimmed task, rendered as one message
    # right before the first kept message while the cut stays at task_state_seq (dropped at the next trim)
    task_state: str = ""
    task_state_seq: int = 0
    trims: int = 0                # how many times the cut moved (the agent loop detects mid-turn trims with it)
    task_state_new: bool = False  # set with a new task state: the next plan makes room for it (see below)
    budget: int = 0               # budget of the last plan (caps the size of a task state)
    step_note_frontier: float = 0  # step notes with seq below this (notes of past turns) are dropped
    # Virtual context: older copies of a file read again (masked at a compaction) and the session index of the cut
    superseded: set = field(default_factory=set)
    session_index: str = ""
    index_cut: float = -1
    whole_cache: bool = False     # hybrid / recurrent model (ModelInfo.whole_cache): any compaction re-reads it WHOLE
    last_request_at: float = 0.0  # monotonic time of the last build for this chat and model (cold_notes)
    expire_step_notes: bool = False  # agent.step_note_expiry (coding turns): see expired_step_notes
    expired_notes: set = field(default_factory=set)      # step notes replaced by a later one of their kind
    newly_expired: set = field(default_factory=set)      # those of the last compaction, for the archive


# Step notes that restate a status: only the latest of a kind means anything. Recap and recitation share a slot.
STEP_NOTE_KINDS = (("[Recitation", "status"), ("[Recap", "status"), ("[Automatic static checks", "static"),
                   ("[Automatic tests after", "tests"), ("[Step back", "step_back"), ("[Reflect before", "reflect"),
                   ("[Recalled from earlier", "recalled"))


def expired_step_notes(window: list[tuple[dict, dict]]) -> set:
    """Seqs of the step notes a later note of the same kind replaces. Decided at a compaction: the prefix breaks there."""
    latest: dict[str, float] = {}
    expired: set = set()
    for stored, _ in window:
        if not stored.get("step_note"):
            continue
        text = stored.get("content") or ""
        kind = next((name for prefix, name in STEP_NOTE_KINDS if text.startswith(prefix)), None)
        if kind is not None:
            if kind in latest:
                expired.add(latest[kind])
            latest[kind] = stored["seq"]
    return expired


def restart_at(state: WindowState, seq: int | None, note: str) -> bool:
    """
    Fresh restart of the window (agents/fresh_restart.py): the cut moves to `seq` (the latest assistant message) and
    `note` becomes the task-state message rendered right before it. False when there is nothing to restart from.
    """
    if seq is None or not note or seq < state.cut_seq:
        return False
    state.cut_seq = state.task_state_seq = seq
    state.task_state = note
    state.task_state_new = False                 # the cut is already where it belongs: no room to make
    return True


def _apply_cut_floor(state: WindowState, floor: float) -> None:
    """The cut moves up to `floor` (an on-demand compaction) and never back: a block boundary like a trim."""
    if floor and state.cut_seq < floor:
        state.cut_seq = floor


def _task_state_pair(state: WindowState) -> tuple[dict, dict] | None:
    """The task-state message, if one belongs to the current cut (its seq sorts right before the cut)."""
    if not state.task_state or state.task_state_seq != state.cut_seq:
        return None
    message = {"role": "user", "content": state.task_state}
    return {"seq": state.cut_seq - 0.5, "role": "user", "task_state": True}, message


def _with_task_state(window: list[tuple[dict, dict]], state: WindowState) -> list[tuple[dict, dict]]:
    pair = _task_state_pair(state)
    return [pair, *window] if pair and window else window


def _task_state_tokens(state: WindowState) -> int:
    pair = _task_state_pair(state)
    return estimate_tokens(pair[1]) if pair else 0


def _make_room_for_task_state(window: list[tuple[dict, dict]], state: WindowState,
                              budget_tokens: int) -> list[tuple[dict, dict]]:
    """
    A new task state takes the place of the oldest kept messages (it summarizes them too): the cut moves on
    until window + task state are no larger than the trimmed window alone (and fit TRIM_TARGET).
    """
    state.task_state_new = False
    if not window or not _task_state_pair(state):
        return window
    costs = [estimate_tokens(m) for _, m in window]
    # Never larger than the plain trim: the following compactions come no earlier than without a task state
    room = min(TRIM_TARGET * budget_tokens, sum(costs)) - _task_state_tokens(state)
    start, remaining = 0, sum(costs)
    while start < len(window) - 1 and remaining > room:
        remaining -= costs[start]
        start += 1
    while start < len(window) - 1 and (window[start][1]["role"] == "tool" or window[start][0].get("step_note")):
        start += 1
    if start and window[start][1]["role"] != "tool":
        state.cut_seq = state.task_state_seq = window[start][0]["seq"]
        window = window[start:]
    return window


def _is_long_tool(stored: dict) -> bool:
    return stored["role"] == "tool" and len(stored.get("content") or "") >= MASK_MIN_CHARS


def render_window(pairs: list[tuple[dict, dict]], state: WindowState,
                  archive: WindowArchive | None = None) -> list[tuple[dict, dict]]:
    """
    Applies masking and turn notes as decided in the state (pure: same input, same output).
    archive: the virtual context of the chat (masked outputs become archive handles), None = plain placeholders.
    """
    rendered = []
    for stored, message in pairs:
        seq = stored["seq"]
        superseded = seq in state.superseded and archive is not None
        if _is_long_tool(stored) and (seq <= state.tool_frontier or superseded):
            reason = "masked" if seq <= state.tool_frontier else "superseded"
            masked = archive.placeholder(stored, reason) if archive is not None else None
            masked = masked or mask_tool_output(stored.get("tool_name"), stored.get("content") or "")
            if message["role"] == "user":                      # model without tools: result as text
                masked = f"[Result of the tool {stored.get('tool_name')}]\n{masked}"
            message = {**message, "content": masked}
        elif stored["role"] == "user" and stored.get("turn_note") and seq > state.note_frontier:
            message = {**message, "content": with_turn_note(message["content"], stored["turn_note"])}
        elif stored.get("step_note") and (seq < state.step_note_frontier or seq in state.expired_notes):
            continue                                           # past turn, or replaced: dropped at a compaction
        rendered.append((stored, message))
    return rendered


def drop_cold_notes(pairs: list[tuple[dict, dict]], state: WindowState) -> bool:
    """
    The model was unloaded since the last request of this chat (keep_alive passed): it re-reads the whole prompt
    anyway, so the turn notes and step notes of the past turns go now at no cost (the owner, 2026-10-27: every
    request carried a past turn's note with its old "Now:", her old state and memories since deleted). Only the
    notes of the latest request stay. True when something went (counted as a compaction: the archive keeps them).
    """
    requests = _request_seqs(pairs)
    if not requests:
        return False
    latest = requests[-1]
    noted = [s["seq"] for s, _ in pairs if s["role"] == "user" and s.get("turn_note")
             and state.note_frontier < s["seq"] < latest]
    changed = False
    if noted:
        state.note_frontier = noted[-1]
        changed = True
    if any(s.get("step_note") and state.step_note_frontier <= s["seq"] < latest for s, _ in pairs):
        state.step_note_frontier = latest
        changed = True
    if changed:
        state.compactions += 1
    return changed


def plan_window(pairs: list[tuple[dict, dict]], budget_tokens: int, state: WindowState,
                turn_start: bool = False, archive: WindowArchive | None = None) -> list[tuple[dict, dict]]:
    """
    Chooses the messages to send with the block policy and updates the state.
    pairs: (stored message with a "seq", converted message) in chronological order.
    archive: virtual context of the chat (handles in the placeholders, file working set), optional.
    Guarantee: the result fits the budget (unless the last message alone does not).
    """
    state.budget = budget_tokens
    rendered = render_window(pairs, state, archive)
    window = _window(rendered, state.cut_seq)
    if state.task_state_new:
        window = _make_room_for_task_state(window, state, budget_tokens)
    total = sum(estimate_tokens(m) for _, m in window) + _task_state_tokens(state)
    # A whole-cache model re-reads everything at ANY compaction: only when the room is needed (I218 P1-8, 2026-10-23)
    needs = (not state.initialized or total > budget_tokens
             or (turn_start and total > TRIM_HIGH_WATER * budget_tokens)
             or (not state.whole_cache and (_whole_tool_outputs(window, state) > MASK_TRIGGER_TOOL_OUTPUTS
                                            or (turn_start and _notes_need_room(window, state, total, budget_tokens)))))
    if not needs:
        return _with_task_state(window, state)
    # A compaction forced because the window no longer fits: trimmed to TRIM_TARGET whenever above it (the prefix
    # breaks here anyway; just under the high water would force the next compaction one or two steps later)
    overflow = state.initialized and total > budget_tokens
    state.initialized = True
    state.compactions += 1
    # 1. Old tool results masked and old turn notes dropped, together
    long_tools = [s["seq"] for s, _ in window if _is_long_tool(s) and s["seq"] > state.tool_frontier]
    if len(long_tools) > KEEP_RECENT_TOOL_OUTPUTS:
        state.tool_frontier = long_tools[-KEEP_RECENT_TOOL_OUTPUTS - 1]
    noted = [s["seq"] for s, _ in window if s["role"] == "user" and s.get("turn_note") and s["seq"] > state.note_frontier]
    if len(noted) > KEEP_RECENT_TURN_NOTES:
        state.note_frontier = noted[-KEEP_RECENT_TURN_NOTES - 1]
    requests = _request_seqs(window)
    if requests:                                   # step notes of the past turns go too (those of this turn stay)
        state.step_note_frontier = max(state.step_note_frontier, requests[-1])
    if state.expire_step_notes:
        state.newly_expired = expired_step_notes(window) - state.expired_notes
        state.expired_notes |= state.newly_expired
    if archive is not None:                        # file working set: only the latest copy of each file stays whole
        state.superseded |= _superseded_reads(window, state, archive)
    rendered = render_window(pairs, state, archive)
    window = _window(rendered, state.cut_seq)
    # 2. Trimming of the oldest messages, in one block
    costs = [estimate_tokens(m) for _, m in window]
    # (a task state counts only for the hard limit: the high-water mark stays the one of the messages)
    level = WHOLE_CACHE_TRIM_TARGET if state.whole_cache else (TRIM_TARGET if overflow else TRIM_HIGH_WATER)  # whole: always
    if window and (sum(costs) > level * budget_tokens or sum(costs) + _task_state_tokens(state) > budget_tokens):
        target = (WHOLE_CACHE_TRIM_TARGET if state.whole_cache else TRIM_TARGET) * budget_tokens
        start, remaining = 0, sum(costs)
        while start < len(window) - 1 and remaining > target:
            remaining -= costs[start]
            start += 1
        # The window cannot start with an orphan tool result (nor with a step note: the cut stays on a real message)
        while start < len(window) - 1 and (window[start][1]["role"] == "tool" or window[start][0].get("step_note")):
            start += 1
        if window[start][1]["role"] == "tool":
            # Only tool results left: the assistant message that asked for them comes in too, if it fits
            back = start
            while back > 0 and window[back][1]["role"] == "tool":
                back -= 1
            if sum(costs[back:]) <= budget_tokens:
                start = back
        if window[start][0]["seq"] != state.cut_seq:
            state.trims += 1                       # a task state of the old cut is no longer rendered
        state.cut_seq = window[start][0]["seq"]
        window = window[start:]
    return _with_task_state(window, state)


def _superseded_reads(window: list[tuple[dict, dict]], state: WindowState, archive: WindowArchive) -> set:
    """Whole older copies of a file that was read again later (same file, same range): decided at a compaction."""
    latest: dict[str, float] = {}
    keyed: list[tuple[float, str]] = []
    for stored, _ in window:
        if not _is_long_tool(stored) or stored["seq"] <= state.tool_frontier or stored["seq"] in state.superseded:
            continue
        key = archive.file_key(stored)
        if key:
            keyed.append((stored["seq"], key))
            latest[key] = max(latest.get(key, stored["seq"]), stored["seq"])
    return {seq for seq, key in keyed if seq < latest[key]}


def _window(rendered: list[tuple[dict, dict]], cut_seq: int) -> list[tuple[dict, dict]]:
    window = [pair for pair in rendered if pair[0]["seq"] >= cut_seq]
    while len(window) > 1 and window[0][1]["role"] == "tool":
        window.pop(0)
    return window


def _whole_tool_outputs(window: list[tuple[dict, dict]], state: WindowState) -> int:
    return sum(1 for s, _ in window if _is_long_tool(s) and s["seq"] > state.tool_frontier
               and s["seq"] not in state.superseded)


def _request_seqs(window: list[tuple[dict, dict]]) -> list:
    """Seqs of the real user messages of the window (not step notes, not the task state)."""
    return [s["seq"] for s, _ in window if s["role"] == "user" and not s.get("step_note") and not s.get("task_state")]


def _past_notes_tokens(window: list[tuple[dict, dict]], state: WindowState) -> int:
    """
    Tokens of the turn notes of past turns still rendered (all but the latest). Step notes of past turns do not
    trigger a compaction by themselves (that would break the prefix of the next turn): they go when one happens.
    """
    notes = [estimate_text_tokens(s["turn_note"]) for s, _ in window
             if s["role"] == "user" and s.get("turn_note") and s["seq"] > state.note_frontier]
    return sum(notes[:-KEEP_RECENT_TURN_NOTES]) if len(notes) > KEEP_RECENT_TURN_NOTES else 0


def _notes_need_room(window: list[tuple[dict, dict]], state: WindowState, total: int, budget_tokens: int) -> bool:
    """
    The turn notes of past turns force a compaction only when they are large (TURN_NOTES_MAX_SHARE of the budget)
    AND the room is needed (the window is above TRIM_TARGET, the level a trim cuts down to), and only at the start of
    a turn: mid-turn it would change the prefix between two steps of the same turn (seen 2026-11-20, a 100-token step
    note pushed turn 2 over TRIM_TARGET at its third step); a real overflow still compacts at any step. Dropping them earlier
    frees room nobody needs and breaks the prefix of the next turn: one turn note with a keyword-loaded instruction
    pack (~600-900 tokens) is above the share on its own even at num_ctx 20480, so the turn after it would always
    re-read the whole history and lose the notes of the turn before (requirements, analysis).
    """
    return (total > TRIM_TARGET * budget_tokens
            and _past_notes_tokens(window, state) > TURN_NOTES_MAX_SHARE * budget_tokens)


def _archive_compaction(pairs: list[tuple[dict, dict]], state: WindowState, before: tuple, archive: WindowArchive,
                        index_room: int) -> None:
    """
    A compaction (or a task state) just changed the window: what left it goes to the archive, and the session
    index is recomputed when the cut moved (only then: between two trims it stays byte-identical).
    """
    _, old_cut, old_step_frontier, old_note_frontier = before
    cut = state.cut_seq
    trimmed = [s for s, _ in pairs if s["seq"] < cut and (s["seq"] >= old_cut or old_cut <= 0)
               and not s.get("task_state")]
    if trimmed:
        archive.archive_trimmed(trimmed)
    notes = [s for s, _ in pairs if s["seq"] >= cut and (
        (s.get("step_note") and (old_step_frontier <= s["seq"] < state.step_note_frontier
                                 or s["seq"] in state.newly_expired))
        or (s["role"] == "user" and s.get("turn_note") and old_note_frontier < s["seq"] <= state.note_frontier))]
    if notes:
        archive.archive_notes(notes)
    if state.index_cut != cut:
        state.session_index = archive.session_index(cut, index_room) if index_room else ""
        state.index_cut = cut


def _with_session_index(window: list[tuple[dict, dict]], state: WindowState) -> list[tuple[dict, dict]]:
    """The session index of the current cut, right before the first kept message (after a task state)."""
    if not window or not state.session_index or state.index_cut != state.cut_seq:
        return window
    pair = ({"seq": state.cut_seq - 0.25, "role": "user", "session_index": True},
            {"role": "user", "content": state.session_index})
    position = 1 if window[0][0].get("task_state") else 0
    return [*window[:position], pair, *window[position:]]
