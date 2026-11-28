"""
Todo list of a chat (the update_todos tool, engine/tools/personal/todos.py), like Claude Code's TodoWrite.

The model keeps a short checklist for multi-step tasks: items {id, text, status} with status
pending | in_progress | done | cancelled. Every update replaces the whole list. The list lives per chat
(in memory) and is shown live under the turn as a compact checklist (an attachment of kind "todos" on the
tool result, so it reappears when the chat is reloaded).

At the start of a turn the finished items (done, cancelled) are dropped; at the end of a turn that updated the
list, unfinished items are flagged to the model ONCE (one reminder) and in the verification card.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field

PENDING, IN_PROGRESS, DONE, CANCELLED = "pending", "in_progress", "done", "cancelled"
STATUSES = (PENDING, IN_PROGRESS, DONE, CANCELLED)
STATUS_ALIASES = {"todo": PENDING, "open": PENDING, "not_started": PENDING, "in progress": IN_PROGRESS,
                  "doing": IN_PROGRESS, "active": IN_PROGRESS, "completed": DONE, "complete": DONE, "finished": DONE,
                  "canceled": CANCELLED, "skipped": CANCELLED, "dropped": CANCELLED}
UNFINISHED = {PENDING, IN_PROGRESS}
MAX_ITEMS = 30
MAX_TEXT_CHARS = 200

REMINDER_NOTE = (
    "[Todo list check] These items of your todo list are not finished:\n{items}\n"
    "Complete them now, or mark them cancelled with update_todos and say why in the final answer."
)


@dataclass
class TodoItem:
    id: str
    text: str
    status: str = PENDING

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TodoBoard:
    items: list[TodoItem] = field(default_factory=list)
    updated_in_turn: bool = False
    reminded: bool = False
    version: int = 0
    carried: bool = False          # open items left by an earlier turn (begin_turn): the model's own, unfinished

    def unfinished(self) -> list[TodoItem]:
        return [item for item in self.items if item.status in UNFINISHED]

    def tracked(self) -> bool:
        """The model's list counts this turn: written in it, or carried open from an earlier one (not the debug
        protocol's items alone: debug_mode/sessions.py keeps updated_in_turn as it was)."""
        return self.updated_in_turn or self.carried


def normalize_status(value) -> str | None:
    text = str(value or "").strip().lower().replace("-", "_")
    if text in STATUSES:
        return text
    return STATUS_ALIASES.get(text.replace("_", " ")) or STATUS_ALIASES.get(text)


def parse_items(raw, previous: dict[str, str] | None = None) -> tuple[list[TodoItem], list[str]]:
    """
    Validated items and the problems found (the tool reports them to the model). `previous` (id -> text of the chat's
    current list): an item that names a known id without its text keeps that text (live 2026-11-20, qwen3.5:9b sent
    [{"id": "1", "status": "done"}, ...] to tick a step and the whole list lost its texts).
    """
    problems: list[str] = []
    if not isinstance(raw, list):
        return [], ["'items' must be a list of {id, text, status}"]
    items: list[TodoItem] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw[:MAX_ITEMS], 1):
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict):
            problems.append(f"item {index} ignored: not an object")
            continue
        text = str(entry.get("text") or entry.get("content") or entry.get("title") or "").strip()
        if not text and previous and str(entry.get("id") or "").strip() in previous:
            text = previous[str(entry.get("id")).strip()]
        if not text:
            problems.append(f"item {index} ignored: empty text")
            continue
        status = normalize_status(entry.get("status") or PENDING)
        if status is None:
            problems.append(f"item {index}: unknown status {entry.get('status')!r}, set to pending")
            status = PENDING
        item_id = str(entry.get("id") or index).strip()[:40] or str(index)
        while item_id in seen:
            item_id += "'"
        seen.add(item_id)
        items.append(TodoItem(item_id, text[:MAX_TEXT_CHARS], status))
    if len(raw) > MAX_ITEMS:
        problems.append(f"only the first {MAX_ITEMS} items are kept")
    if sum(1 for item in items if item.status == IN_PROGRESS) > 1:
        problems.append("more than one item is in_progress: keep exactly one in progress at a time")
    return items, problems


class TodoStore:
    """Todo boards per chat (thread-safe: tools may run in parallel)."""

    def __init__(self):
        self._boards: dict[str, TodoBoard] = {}
        self._lock = threading.Lock()

    def board(self, conversation_id: str) -> TodoBoard:
        """The chat's board (read-only use; an empty one, not stored, for a chat without a list: reading the board at
        every step of every turn must not keep a board for every chat ever opened)."""
        with self._lock:
            return self._boards.get(conversation_id) or TodoBoard()

    def update(self, conversation_id: str, items: list[TodoItem]) -> TodoBoard:
        with self._lock:
            board = self._boards.setdefault(conversation_id, TodoBoard())
            board.items = list(items)
            board.updated_in_turn = True
            board.version += 1
            return board

    def begin_turn(self, conversation_id: str) -> None:
        """New turn: finished items are dropped, the reminder is available again."""
        with self._lock:
            board = self._boards.get(conversation_id)
            if board is None:
                return
            board.items = [item for item in board.items if item.status in UNFINISHED]
            board.carried = bool(board.items)
            board.updated_in_turn = False
            board.reminded = False

    def unfinished(self, conversation_id: str) -> list[TodoItem]:
        return self.board(conversation_id).unfinished()

    def take_reminder(self, conversation_id: str, worked: bool = False) -> str | None:
        """
        The end-of-turn reminder (once per turn, when items remain open and the turn used the list, or worked on the
        project with the list carried over from an earlier turn: a "continua" turn that changed files and never
        touched the list ended "the project is ready" with 6 items open, live 2026-11-20). A turn that only answered
        a question is not reminded.
        """
        with self._lock:
            board = self._boards.get(conversation_id)
            if board is None or not (board.updated_in_turn or (worked and board.carried)) or board.reminded:
                return None
            unfinished = board.unfinished()
            if not unfinished:
                return None
            board.reminded = True
        return REMINDER_NOTE.format(items="\n".join(f"- [{item.status}] {item.id}: {item.text}" for item in unfinished))

    def restore(self, conversation_id: str, items: list[TodoItem]) -> bool:
        """The open items of an earlier turn back on an EMPTY board (the board lives in memory: a restart empties it)."""
        items = [item for item in items if item.status in UNFINISHED]
        with self._lock:
            board = self._boards.get(conversation_id)
            if not items or (board is not None and board.items):
                return False
            board = self._boards.setdefault(conversation_id, TodoBoard())
            board.items, board.carried, board.updated_in_turn = list(items), True, False
            board.version += 1
            return True

    def forget(self, conversation_id: str) -> None:
        with self._lock:
            self._boards.pop(conversation_id, None)


TODO_STORE = TodoStore()

# A restart empties the boards: the list recorded by the chat's latest run that kept one comes back (its open items),
# when that run is recent (live 2026-11-20: after a restart "hai finito ?" was answered "Sì, ho finito!" with 6 of
# 11 steps of the spec still open in the last recorded list)
RESTORE_MAX_RUNS = 12
RESTORE_MAX_AGE_S = 3 * 86400


def restore_from_runs(store, conversation_id: str, now: float | None = None) -> bool:
    """Refill an empty board from the task runs' snapshots (engine/agents/runs/task_store/recorder.py "todos")."""
    import time
    from datetime import datetime

    if store is None or not conversation_id or TODO_STORE.board(conversation_id).items:
        return False
    now = time.time() if now is None else now
    for run in reversed(store.runs(conversation_id)[-RESTORE_MAX_RUNS:]):
        try:
            started = datetime.fromisoformat(str(run.get("started_at") or "")).timestamp()
        except ValueError:
            continue
        if now - started > RESTORE_MAX_AGE_S:
            return False
        recorded = store.state(run["id"]).get("todos")
        if recorded:                                      # the latest list: its open items, or nothing if it was done
            return TODO_STORE.restore(conversation_id, [
                TodoItem(str(t.get("id")), str(t.get("text")), normalize_status(t.get("status")) or PENDING)
                for t in recorded if isinstance(t, dict) and t.get("id") is not None])
    return False


def todos_card(conversation_id: str, board: TodoBoard) -> dict:
    """Attachment shown live under the turn (the interface keeps one checklist per turn and updates it)."""
    return {"id": f"todos-{conversation_id[:12]}-{board.version}", "kind": "todos", "name": "todos",
            "items": [item.to_dict() for item in board.items]}
