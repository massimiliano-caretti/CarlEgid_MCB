"""
"Picking up where you left off": a short section of the morning briefing (memory.briefing_pick_up, off by default).

Up to MAX_CARDS cards, built WITHOUT a model (small models write bland summaries; the data is already there):
  - interrupted work: chats whose turn was cut by a stop of the engine (the resume cards, engine/agents/runs/turn_journal.py);
  - open to-dos of "To do for you" (engine/memory/user_actions/), not snoozed;
  - recent chats (last RECENT_DAYS days) with their topics and one-line summary (engine/memory/chat_topics.py),
    ranked by recency and boosted when their topics meet the interests in the long-term memory (preference memories);
  - the user's thumbs up / down on earlier cards: every vote adds +1 / -1 to the card's topics; a card whose topics
    were only voted down is left out, topics voted up rank higher.

The cards are computed by a scheduler job while CarlEgid is idle (only for the users who have a morning briefing) and
stored in data/pick_up.json; when the briefing task has run, its answer gets the section as a card (thumbs in the
interface) and a few lines in the notification. Per user: every user sees only cards built from their own chats,
to-dos and memories, as the briefing itself. Nothing is sent to a model: with the setting off nothing changes at all.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.storage import space_routing
from engine.core.i18n import localized, msg
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ChatPresence, ConversationStorage, IdlePresence, MemoryKnowledge, Presence, \
    Scheduling, SettingsView

logger = logging.getLogger(__name__)

BRIEFING_TITLE = "Morning briefing"          # title of the briefing task (routes_tasks.py creates it)
CARD_KIND = "pick_up"
MAX_CARDS = 5
PER_KIND = {"interrupted": 2, "todo": 2, "chat": 3}
RECENT_DAYS = 7
CANDIDATE_CHATS = 30
MAX_SHOWN = 60                               # cards remembered per user (votes are accepted only on these)
FRESH_HOURS = 20                             # older stored cards are rebuilt when the briefing runs
TEXT_CHARS = 160
OWNER_KEY = "__owner__"                      # the person at this computer has no account (user_id None)
AUTOMATION_PREFIX = "⏰"                     # chats of scheduled tasks are not "where you left off"


def enabled(services: SettingsView) -> bool:
    return bool(getattr(services.settings.memory, "briefing_pick_up", False))


def _user_key(user_id: str | None) -> str:
    return user_id or OWNER_KEY


def _card_id(kind: str, ref: str) -> str:
    return hashlib.sha1(f"{kind}:{ref}".encode()).hexdigest()[:16]


def topic_words(text: str, limit: int = 3) -> list[str]:
    """A few significant words of a title (topics of a card that has no chat topics)."""
    from engine.memory.chat_topics import fold, is_stopword, words

    found: list[str] = []
    for word in words(text or ""):
        key = fold(word)
        if len(key) >= 4 and not is_stopword(key) and key not in found:
            found.append(key)
        if len(found) >= limit:
            break
    return found


def _folded(topics: list[str]) -> list[str]:
    from engine.memory.chat_topics import fold
    return [fold(str(topic)).strip() for topic in topics if str(topic).strip()]


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

class PickUpStore:
    """data/pick_up.json: per user the last cards, the cards shown, the votes and the topic preferences."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and isinstance(data.get("users"), dict) else {"users": {}}
        except (OSError, ValueError):
            return {"users": {}}

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self._path)

    def user(self, user_id: str | None) -> dict[str, Any]:
        entry = self._read()["users"].get(_user_key(user_id)) or {}
        return {"cards": entry.get("cards") or [], "generated_at": entry.get("generated_at") or "",
                "shown": entry.get("shown") or {}, "votes": entry.get("votes") or {},
                "preferences": entry.get("preferences") or {}}

    def _change(self, user_id: str | None, change, keep_on_none: bool = True) -> Any:
        """Applies change(entry) to the user's entry and saves it (keep_on_none False: a None result saves nothing)."""
        with self._lock:
            data = self._read()
            entry = dict(data["users"].get(_user_key(user_id)) or {})
            for key, empty in (("cards", []), ("shown", {}), ("votes", {}), ("preferences", {})):
                entry[key] = entry.get(key) or empty
            result = change(entry)
            if result is None and not keep_on_none:
                return None
            data["users"][_user_key(user_id)] = entry
            self._write(data)
            return result

    def save_cards(self, user_id: str | None, cards: list[dict]) -> None:
        def change(entry: dict) -> None:
            entry["cards"] = cards
            entry["generated_at"] = utc_now_iso()
        self._change(user_id, change)

    def mark_shown(self, user_id: str | None, cards: list[dict]) -> None:
        def change(entry: dict) -> None:
            shown = entry["shown"]
            for card in cards:
                shown.pop(card["id"], None)
                shown[card["id"]] = card.get("topics") or []
            while len(shown) > MAX_SHOWN:
                shown.pop(next(iter(shown)))
        self._change(user_id, change)

    def vote(self, user_id: str | None, card_id: str, vote: str | None) -> dict[str, Any] | None:
        """Thumbs up / down (None = taken back) on a card shown to this user; None when the card is not theirs."""
        def change(entry: dict) -> dict[str, Any] | None:
            if card_id not in entry["shown"]:
                return None
            topics = _folded(entry["shown"][card_id])
            previous = entry["votes"].get(card_id)
            weight = {"up": 1, "down": -1}
            delta = weight.get(vote or "", 0) - weight.get(previous or "", 0)
            for topic in topics:
                value = int(entry["preferences"].get(topic, 0)) + delta
                if value:
                    entry["preferences"][topic] = max(-5, min(5, value))
                else:
                    entry["preferences"].pop(topic, None)
            if vote:
                entry["votes"][card_id] = vote
            else:
                entry["votes"].pop(card_id, None)
            return {"card_id": card_id, "vote": vote, "preferences": dict(entry["preferences"])}
        return self._change(user_id, change, keep_on_none=False)

    def user_keys(self) -> list[str]:
        return list(self._read()["users"])


def pick_up_store(services: Presence) -> PickUpStore:
    store = getattr(services, "pick_up", None)
    if store is None:
        store = PickUpStore(services.settings.paths.data_dir / "pick_up.json")
        try:
            services.pick_up = store
        except AttributeError:                       # read-only service views (tests, isolated runs)
            pass
    return store


# --------------------------------------------------------------------------- #
# Building the cards
# --------------------------------------------------------------------------- #

def _interests(services: MemoryKnowledge, user_id: str | None) -> set[str]:
    """Words of the user's preference memories ("likes jazz", "interested in astronomy")."""
    from engine.memory.long_term_memory import PREFERENCE_PATTERN

    try:
        memories = services.long_term_memory.list_all(user_id)
    except Exception:
        return set()
    found: set[str] = set()
    for memory in memories:
        text = f"{memory.get('name', '')} {memory.get('description', '')} {memory.get('content', '')}"
        if memory.get("type") == "user" and PREFERENCE_PATTERN.search(text):
            found.update(topic_words(text, limit=12))
    return found


def _recent_chats(services: ConversationStorage, user_id: str | None, now: datetime) -> list[dict]:
    since = (now - timedelta(days=RECENT_DAYS)).isoformat(timespec="seconds")
    found = space_routing.gather(services.database, lambda: services.database.query(   # every chat space
        """SELECT id, title, updated_at FROM conversations WHERE user_id IS ? AND temporary = 0 AND archived = 0
           AND updated_at >= ? ORDER BY updated_at DESC LIMIT ?""", (user_id, since, CANDIDATE_CHATS)))
    rows = found[0] if len(found) == 1 else \
        sorted((row for part in found for row in part), key=lambda row: row["updated_at"], reverse=True)[:CANDIDATE_CHATS]
    return [dict(row) for row in rows if not str(row["title"] or "").startswith(AUTOMATION_PREFIX)]


def _interrupted(services: Scheduling, user_id: str | None) -> list[dict]:
    journal = getattr(services, "turn_journal", None)
    if journal is None:
        return []
    try:
        return journal.interrupted_for_user(user_id)     # every chat space
    except Exception as exc:
        logger.debug("Interrupted chats not read: %s", exc)
        return []


def _open_todos(services: MemoryKnowledge, user_id: str | None) -> list[dict]:
    from engine.memory import user_actions
    if not user_actions.enabled(services):
        return []
    try:
        return user_actions.user_action_store(services).list(user_id, user_actions.OPEN, include_snoozed=False)
    except Exception as exc:
        logger.debug("To-dos not read: %s", exc)
        return []


def build_cards(services: ChatPresence, user_id: str | None, now: datetime | None = None,
                preferences: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """The cards of one user, best first (deterministic; no model)."""
    now = now or datetime.now(timezone.utc)
    if preferences is None:
        preferences = pick_up_store(services).user(user_id)["preferences"]
    interests = _interests(services, user_id)
    candidates: list[dict[str, Any]] = []
    chats = _recent_chats(services, user_id, now)
    interrupted = _interrupted(services, user_id)
    topics_of: dict[str, dict] = {}
    if getattr(services, "chat_topics", None) is not None:
        try:
            topics_of = services.chat_topics.get_many([chat["id"] for chat in chats]
                                                      + [info["conversation_id"] for info in interrupted])
        except Exception as exc:
            logger.debug("Chat topics not read: %s", exc)

    interrupted_ids = set()
    for info in interrupted:
        conversation = services.conversations.get_conversation(info["conversation_id"])
        if not conversation or conversation.get("user_id") != user_id:
            continue
        interrupted_ids.add(conversation["id"])
        topics = (topics_of.get(conversation["id"]) or {}).get("topics") or topic_words(conversation["title"])
        candidates.append({"kind": "interrupted", "ref": conversation["id"], "conversation_id": conversation["id"],
                           "title": conversation["title"], "text": (info.get("request") or "")[:TEXT_CHARS],
                           "topics": topics, "score": 100.0})
    for position, item in enumerate(_open_todos(services, user_id)):
        candidates.append({"kind": "todo", "ref": item["id"], "action_id": item["id"], "title": item.get("title", ""),
                           "text": (item.get("details") or item.get("command") or "")[:TEXT_CHARS],
                           "conversation_id": item.get("conversation_id"),
                           "topics": topic_words(item.get("title", "")), "score": 80.0 - position})
    for position, chat in enumerate(chats):
        if chat["id"] in interrupted_ids:
            continue
        described = topics_of.get(chat["id"]) or {}
        topics = described.get("topics") or topic_words(chat["title"])
        folded = {word for topic in _folded(topics) for word in [topic, *topic.split()]}
        boost = 10.0 * len(folded & interests)
        candidates.append({"kind": "chat", "ref": chat["id"], "conversation_id": chat["id"], "title": chat["title"],
                           "text": (described.get("summary") or "")[:TEXT_CHARS], "topics": topics,
                           "score": 50.0 + max(0.0, 20.0 - position) + boost})

    kept = []
    for card in candidates:
        votes = [int(preferences.get(topic, 0)) for topic in _folded(card["topics"])]
        if votes and any(v < 0 for v in votes) and not any(v > 0 for v in votes):
            continue                                  # only voted down: left out of the next briefings
        card["score"] += 15.0 * sum(1 for v in votes if v > 0)
        kept.append(card)
    kept.sort(key=lambda card: -card["score"])
    chosen, per_kind = [], {}
    for card in kept:
        if per_kind.get(card["kind"], 0) >= PER_KIND.get(card["kind"], MAX_CARDS):
            continue
        per_kind[card["kind"]] = per_kind.get(card["kind"], 0) + 1
        card["id"] = _card_id(card["kind"], card.pop("ref"))
        card.pop("score")
        chosen.append(card)
        if len(chosen) >= MAX_CARDS:
            break
    return chosen


def briefing_users(services: ConversationStorage) -> list[str | None]:
    """The users who have a morning briefing task (the cards are computed only for them)."""
    rows = services.database.query("SELECT DISTINCT user_id FROM scheduled_tasks WHERE title = ? AND enabled = 1",
                                   (BRIEFING_TITLE,))
    return [row["user_id"] for row in rows]


async def refresh_all(services: IdlePresence) -> int:
    """Scheduler job: rebuilds the stored cards while CarlEgid is idle (no model is used)."""
    if not enabled(services):
        return 0
    residency = getattr(services, "residency", None)
    if residency is not None and not residency.is_idle():
        return 0
    store = pick_up_store(services)
    done = 0
    for user_id in briefing_users(services):
        store.save_cards(user_id, build_cards(services, user_id))
        done += 1
    return done


# --------------------------------------------------------------------------- #
# The section of the briefing
# --------------------------------------------------------------------------- #

def _fresh(generated_at: str, now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(generated_at) < timedelta(hours=FRESH_HOURS)
    except (TypeError, ValueError):
        return False


def is_briefing(task: dict) -> bool:
    return task.get("kind") == "agent_task" and task.get("title") == BRIEFING_TITLE


async def add_to_briefing(services: ChatPresence, task: dict, conversation_id: str, report: str) -> str:
    """
    After the briefing task ran: the section as a card on its answer, and a few lines in the report (notification).
    Returns the report unchanged when the setting is off, the task is not the briefing or there is nothing to show.
    """
    if not enabled(services) or not is_briefing(task) or not conversation_id:
        return report
    try:
        user_id = task.get("user_id")
        store = pick_up_store(services)
        stored = store.user(user_id)
        now = datetime.now(timezone.utc)
        cards = stored["cards"] if stored["cards"] and _fresh(stored["generated_at"], now) else build_cards(services, user_id, now)
        if not cards:
            return report
        store.mark_shown(user_id, cards)
        answer = next((m for m in reversed(services.conversations.list_messages(conversation_id))
                       if m["role"] == "assistant"), None)
        if answer is not None:
            services.conversations.append_attachment(answer["id"], {"id": new_id(), "kind": CARD_KIND,
                                                                    "name": CARD_KIND, "cards": cards})
        lines = "\n".join(f"- {card['title']}" for card in cards)
        # The header in the language of the report (the briefing is written in the owner's language; the
        # notification body is free text, so it is translated here with the interface's catalog) (review 2026-10-29)
        from engine.assistant.language.voice_words import language_of
        header = localized(msg("Picking up where you left off"), language_of(report))
        return f"{report}\n\n{header}:\n{lines}".strip()
    except Exception as exc:                          # a help: never breaks the briefing
        logger.warning("Picking-up section not added: %s", exc)
        return report
