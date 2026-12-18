"""
The away desk (SG-9): per chat, whether its user is away and what waits for his return, kept in data/away/away.json.

  enter / leave       the mode, from the phrase detector (turn.py), a message he writes, or the interface's toggle
  hold_question       an ask_user question the model wanted to ask: question, options, the recommended one, why it
                      matters, what waits for it
  hold_permission     a permission dialog nobody can answer (security/permissions/away_hold.py): the call does not run
  state / settle      the return card: everything held, then his answers and decisions in one batch; an action he
                      allows is approved once for exactly that call, and the answers become one message to the chat

Nothing is decided for the user: a held question gets no answer and a held action never runs until he says so.
The file is written only when something changes (entering, leaving, holding, settling): a chat that never goes away
costs nothing. Its readers: the same engine version and the one before (a missing field is a default).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from engine.core.atomic_write import atomic_write
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import PermissionsSandbox

logger = logging.getLogger(__name__)

FILE_VERSION = 1
MAX_ITEMS = 40                       # held per chat: past it the model is told the list is full (nothing runs)
QUESTION_CHARS, OPTION_CHARS, NOTE_CHARS = 600, 160, 300
VIA_PHRASE, VIA_TOGGLE = "phrase", "toggle"
QUESTION, PERMISSION, DESTRUCTIVE = "question", "permission", "destructive"
ALLOWED, REFUSED = "✓", "✗"


# --------------------------------------------------------------------------- #
# The desk
# --------------------------------------------------------------------------- #

class AwayDesk:
    def __init__(self, path: Path, hold: Any):
        self._path = Path(path)
        self._hold = hold                                  # the permission manager's AwayHold
        self._lock = threading.Lock()
        self._chats: dict[str, dict] = {}
        self._returned: set[str] = set()                   # chats whose answers the next turn reads (return_note)
        self._load()

    # ------------------------------------------------------------------ #
    # The mode
    # ------------------------------------------------------------------ #

    def is_away(self, conversation_id: str) -> bool:
        return bool(self._chats.get(conversation_id, {}).get("away"))

    def enter(self, conversation_id: str, user_id: str | None, via: str) -> bool:
        """The user is away from now on; False when he already was (nothing written)."""
        with self._lock:
            chat = self._chats.setdefault(conversation_id, {"items": []})
            if chat.get("away"):
                return False
            chat.update(away=True, since=utc_now_iso(), via=via, user_id=user_id, handed=via == VIA_PHRASE)
            self._returned.discard(conversation_id)
            self._save()
        self._hold.set(conversation_id, True)
        return True

    def leave(self, conversation_id: str) -> bool:
        """The user is back; False when he was not away. What was held stays for the return card."""
        with self._lock:
            chat = self._chats.get(conversation_id)
            if not chat or not chat.get("away"):
                return False
            chat["away"] = False
            if not chat.get("items"):
                self._chats.pop(conversation_id, None)
            self._save()
        self._hold.set(conversation_id, False)
        return True

    def hand_over(self, conversation_id: str) -> bool:
        """
        A message while away: the first one after the interface's toggle hands the work over (it keeps the mode);
        True for that one, False when the user is writing again (he is back).
        """
        with self._lock:
            chat = self._chats.get(conversation_id) or {}
            if chat.get("away") and chat.get("via") == VIA_TOGGLE and not chat.get("handed"):
                chat["handed"] = True
                self._save()
                return True
        return False

    # ------------------------------------------------------------------ #
    # Holding
    # ------------------------------------------------------------------ #

    def hold_question(self, conversation_id: str, question: dict, why: str = "", blocks: str = "",
                      agent: str = "") -> dict | None:
        """The question queued (the same question twice: the first one); None when the chat's list is full."""
        text = str(question.get("question") or "").strip()[:QUESTION_CHARS]
        options = [{"label": str(o.get("label") or "")[:OPTION_CHARS],
                    "description": str(o.get("description") or "")[:OPTION_CHARS]}
                   for o in (question.get("options") or []) if isinstance(o, dict) and o.get("label")]
        recommended = question.get("recommended")
        item = {"kind": QUESTION, "question": text, "options": options,
                "recommended": recommended if isinstance(recommended, int) and 0 <= recommended < len(options) else None,
                "multi": bool(question.get("multi")), "why": str(why or "").strip()[:NOTE_CHARS],
                "blocks": str(blocks or "").strip()[:NOTE_CHARS], "agent": str(agent or "")}
        return self._add(conversation_id, item, lambda old: old.get("kind") == QUESTION and old.get("question") == text)

    def hold_permission(self, conversation_id: str, item: dict) -> dict | None:
        """A held call (away_hold.held_item + its "call" name); the same call twice: the first one."""
        call = item.get("call")
        return self._add(conversation_id, dict(item), lambda old: bool(call) and old.get("call") == call)

    def _add(self, conversation_id: str, item: dict, same) -> dict | None:
        with self._lock:
            chat = self._chats.setdefault(conversation_id, {"items": [], "away": self._hold.of(conversation_id)})
            items = chat.setdefault("items", [])
            earlier = next((old for old in items if same(old)), None)
            if earlier is not None:
                return earlier
            if len(items) >= MAX_ITEMS:
                return None
            item.update(id=new_id()[:12], asked_at=utc_now_iso())
            items.append(item)
            self._save()
            return item

    # ------------------------------------------------------------------ #
    # The return
    # ------------------------------------------------------------------ #

    def state(self, conversation_id: str) -> dict:
        chat = self._chats.get(conversation_id) or {}
        return {"away": bool(chat.get("away")), "since": chat.get("since"), "via": chat.get("via"),
                "items": [dict(item) for item in chat.get("items") or []]}

    def count(self, conversation_id: str) -> int:
        return len((self._chats.get(conversation_id) or {}).get("items") or [])

    def unnotified(self, conversation_id: str) -> int:
        """Items held since the last notice (and marks them told)."""
        with self._lock:
            chat = self._chats.get(conversation_id)
            if not chat:
                return 0
            new = len(chat.get("items") or []) - int(chat.get("notified") or 0)
            if new <= 0:
                return 0
            chat["notified"] = len(chat["items"])
            self._save()
            return new

    def settle(self, conversation_id: str, answers: dict[str, Any], decisions: dict[str, bool],
               discard: bool = False) -> dict:
        """
        The return card sent: the user is back; an allowed action is approved once for exactly its call; the held
        items go. {"message": the chat's next message ("" when discarded or nothing was answered), "approved": n}.
        """
        with self._lock:
            chat = self._chats.pop(conversation_id, None) or {}
            self._save()
        self._hold.set(conversation_id, False)
        items = chat.get("items") or []
        if discard or not items:
            return {"message": "", "approved": 0, "cleared": len(items)}
        lines, approved = [], 0
        for item in sorted(items, key=lambda held: held.get("kind") != QUESTION):   # the answers first, then actions
            if item.get("kind") == QUESTION:
                answer = answers.get(item["id"])
                answer = ", ".join(str(a) for a in answer) if isinstance(answer, list) else str(answer or "").strip()
                if answer:
                    lines.append(f"{item['question']} → {answer}")
                continue
            decision = decisions.get(item["id"])
            if decision is None:
                continue                                   # not decided: it stays undone (the model is not told yes)
            if decision and item.get("kind") == PERMISSION and item.get("call"):
                self._hold.approve(item["call"])
                approved += 1
            lines.append(f"{ALLOWED if decision else REFUSED} {item.get('summary') or item.get('tool')}")
        if lines:
            self._returned.add(conversation_id)
        return {"message": "\n".join(lines), "approved": approved, "cleared": len(items)}

    def take_return(self, conversation_id: str) -> bool:
        """True (once) for the first turn after the user answered the return card."""
        if conversation_id in self._returned:
            self._returned.discard(conversation_id)
            return True
        return False

    def chats(self) -> list[str]:
        return [cid for cid, chat in self._chats.items() if chat.get("away")]

    # ------------------------------------------------------------------ #
    # The file
    # ------------------------------------------------------------------ #

    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Away state not read (%s): starting with none", exc)
            return
        chats = data.get("chats") if isinstance(data, dict) else None
        for conversation_id, chat in (chats or {}).items():
            if isinstance(chat, dict):
                chat["items"] = [item for item in chat.get("items") or [] if isinstance(item, dict) and item.get("id")]
                self._chats[str(conversation_id)] = chat
                if chat.get("away"):
                    self._hold.set(str(conversation_id), True)

    def _save(self) -> None:
        """Called with the lock held. A failed write is logged: the mode still works in memory."""
        try:
            if not self._chats and not self._path.exists():
                return
            self._path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._path, json.dumps({"version": FILE_VERSION, "chats": self._chats}, ensure_ascii=False))
            os.chmod(self._path, 0o600)                     # questions and commands of the user's chats: his only
        except OSError as exc:
            logger.warning("Away state not saved: %s", exc)


# --------------------------------------------------------------------------- #
# The desk of the engine (made at its first use, or at start-up when the file exists)
# --------------------------------------------------------------------------- #

def file_of(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "away" / "away.json"


def desk_of(services: PermissionsSandbox, create: bool = True) -> AwayDesk | None:
    """The engine's desk, hung on the permission manager's AwayHold; None without one (or not made and not asked)."""
    hold = getattr(getattr(services, "permissions", None), "away", None)
    if hold is None:
        return None
    if hold.desk is None and create:
        hold.desk = AwayDesk(file_of(services.settings), hold)
    return hold.desk


def restore(services: PermissionsSandbox) -> None:
    """At start-up: the chats left away (and their held items) come back; nothing is read when there is no file."""
    try:
        if file_of(services.settings).is_file():
            desk_of(services)
    except Exception as exc:                               # the mode is a help: the engine starts anyway
        logger.warning("Away state not restored: %s", exc)
