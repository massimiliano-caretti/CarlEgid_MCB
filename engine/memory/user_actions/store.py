"""The to-do items of the user (UserActionStore): statuses, priorities, due dates, cards."""

from __future__ import annotations

import json
import logging
import re
import shlex
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import localization_fields, msg
from engine.core.ids import new_id
from engine.core.service_views import MemoryKnowledge, SettingsView


logger = logging.getLogger("engine.memory.user_actions")

PROPOSED, OPEN, DONE, DISMISSED = "proposed", "open", "done", "dismissed"
STATUSES = (PROPOSED, OPEN, DONE, DISMISSED)
PRIORITIES = ("high", "normal", "low")
CARD_KIND = "user_action"
DAY_S = 24 * 3600
REMIND_INTERVAL_S = DAY_S                     # never nag more than once a day per item
PROPOSAL_EXPIRY_S = 14 * DAY_S                # proposals neither added nor dismissed are forgotten
RESOLVED_RETENTION_S = 90 * DAY_S             # done / dismissed items are kept a while for the cards of old chats
MAX_ITEMS_PER_USER = 300
MAX_TITLE = 160
MAX_TEXT = 2000
MAX_COMMAND = 4000
NOTE_MAX_ITEMS = 6
SEED_VERSION = 1
NOTE_TITLE = "[Things the user has to do (their to-do list kept by CarlEgid)]"


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def _clean(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _normalized(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def parse_due(value: Any) -> tuple[str | None, float | None]:
    """'YYYY-MM-DD' or an ISO date-time -> (stored text, timestamp). A bare date is due from the start of that day."""
    text = str(value or "").strip()
    if not text:
        return None, None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(msg("Invalid due date: {value} (use YYYY-MM-DD)", value=text)) from None
    return text, moment.timestamp()


def normalize_priority(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = {"alta": "high", "urgent": "high", "bassa": "low", "medium": "normal", "media": "normal"}.get(text, text)
    return text if text in PRIORITIES else "normal"


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

class UserActionStore:
    """Items of every user in one small JSON file (one lock per process), like the proposals store."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._clock = clock

    # ------------------------------------------------------------------ storage
    def _load(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as exc:
            # An unreadable list (edited by hand, a damaged disk) would be overwritten by the next change: the user's
            # items are kept aside first, never lost silently
            self._keep_unreadable(exc)
            data = {}
        if not isinstance(data, dict):
            self._keep_unreadable(ValueError("not a JSON object"))
            data = {}
        if not isinstance(data.get("meta"), dict):
            data["meta"] = {}
        if not isinstance(data.get("items"), dict):
            data["items"] = {}
        data["items"] = {key: item for key, item in data["items"].items() if isinstance(item, dict) and item.get("id")}
        return data

    def _keep_unreadable(self, error: Exception) -> None:
        """A copy of the unreadable file next to it (once: an earlier copy is never overwritten)."""
        copy = self._path.with_name(self._path.name + ".unreadable")
        try:
            if self._path.is_file() and not copy.exists():
                shutil.copy2(self._path, copy)
                logger.warning("To-do list %s not readable (%s): kept as %s", self._path, error, copy.name)
        except OSError as exc:
            logger.warning("To-do list %s not readable (%s) and not copied aside: %s", self._path, error, exc)

    def _save(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self._path)

    def _prune(self, data: dict, now: float) -> bool:
        items: dict[str, dict] = data["items"]
        changed = False
        for item in list(items.values()):
            status = item.get("status")
            if status == PROPOSED and now - float(item.get("created_at") or now) > PROPOSAL_EXPIRY_S:
                items.pop(item["id"], None)
                changed = True
            elif status in (DONE, DISMISSED) and now - float(item.get("resolved_at") or now) > RESOLVED_RETENTION_S:
                items.pop(item["id"], None)
                changed = True
        by_user: dict[Any, list[dict]] = {}
        for item in items.values():
            by_user.setdefault(item.get("user_id"), []).append(item)
        for user_items in by_user.values():
            if len(user_items) > MAX_ITEMS_PER_USER:          # oldest resolved first, then oldest
                ordered = sorted(user_items, key=lambda i: (i.get("status") in (OPEN, PROPOSED), float(i.get("created_at") or 0)))
                for old in ordered[:len(user_items) - MAX_ITEMS_PER_USER]:
                    items.pop(old["id"], None)
                changed = True
        return changed

    def _read(self) -> dict:
        data = self._load()
        if self._prune(data, self._clock()):
            self._save(data)
        return data

    # ------------------------------------------------------------------ API
    def create(self, user_id: str | None, title: str, *, details: str = "", command: str = "", why: str = "",
               priority: str = "normal", due: Any = None, status: str = OPEN, conversation_id: str | None = None,
               message_id: str | None = None, project_id: str | None = None, origin: str = "tool",
               check: dict | None = None, remind_every_s: float | None = None, **extra: Any) -> tuple[dict, bool]:
        """
        A new item, or the existing one with the same command / title (no duplicates): (item, created).
        An existing PROPOSED item asked again as OPEN becomes open; a dismissed or done one is not proposed again
        (an explicit OPEN request creates a new item then).
        """
        title = _clean(title, MAX_TITLE)
        command = _clean(command, MAX_COMMAND)
        if not title:
            title = _clean(command.splitlines()[0] if command else "", MAX_TITLE)
        if not title:
            raise ValueError(msg("The to-do item needs a title"))
        due_text, due_ts = parse_due(due)
        priority = normalize_priority(priority)
        now = self._clock()
        with self._lock:
            data = self._read()
            # A proposal is never made again for something the user already dismissed or did
            existing = self._duplicate(data, user_id, title, command,
                                       (OPEN, PROPOSED, DONE, DISMISSED) if status == PROPOSED else (OPEN, PROPOSED))
            if existing is not None:
                if existing.get("status") == PROPOSED and status == OPEN:
                    existing.update(status=OPEN, updated_at=now, accepted_at=now)
                    self._save(data)
                return dict(existing), False
            item = {
                "id": new_id(), "user_id": user_id, "project_id": project_id, "title": title,
                "details": _clean(details, MAX_TEXT), "command": command, "why": _clean(why, MAX_TEXT),
                "priority": priority, "due": due_text, "due_ts": due_ts, "status": status if status in STATUSES else OPEN,
                "origin": origin, "conversation_id": conversation_id, "message_id": message_id,
                "created_at": now, "updated_at": now, "resolved_at": None, "snoozed_until": None,
                "last_reminded_at": None, "last_mentioned_at": None,
                "check": check if isinstance(check, dict) else infer_check(command),
                # a reminder asked "now and then" (asked.py): shown again every this many seconds until done
                "remind_every_s": float(remind_every_s) if remind_every_s else None,
                **{key: value for key, value in extra.items() if key.endswith(("_key", "_params"))},
            }
            data["items"][item["id"]] = item
            self._save(data)
        return dict(item), True

    @staticmethod
    def _duplicate(data: dict, user_id: str | None, title: str, command: str, statuses: tuple) -> dict | None:
        wanted_command, wanted_title = _normalized(command), _normalized(title)
        for item in sorted(data["items"].values(), key=lambda i: (i.get("status") not in (OPEN, PROPOSED),)):
            if item.get("user_id") != user_id or item.get("status") not in statuses:
                continue
            if (wanted_command and _normalized(item.get("command")) == wanted_command) or (
                    not wanted_command and not item.get("command") and _normalized(item.get("title")) == wanted_title):
                return item
        return None

    def get(self, item_id: str) -> dict | None:
        with self._lock:
            item = self._read()["items"].get(str(item_id or ""))
        return dict(item) if item else None

    def list(self, user_id: str | None, status: str | tuple | None = OPEN, project_id: str | None = None,
             include_snoozed: bool = True) -> list[dict]:
        statuses = (status,) if isinstance(status, str) else tuple(status or ())
        now = self._clock()
        with self._lock:
            items = list(self._read()["items"].values())
        found = [dict(item) for item in items
                 if item.get("user_id") == user_id and (not statuses or item.get("status") in statuses)
                 and (project_id is None or item.get("project_id") in (None, project_id))
                 and (include_snoozed or not is_snoozed(item, now))]
        order = {"high": 0, "normal": 1, "low": 2}
        return sorted(found, key=lambda i: (order.get(i.get("priority"), 1), float(i.get("due_ts") or 9e12),
                                            -float(i.get("created_at") or 0)))

    def update(self, item_id: str, **fields: Any) -> dict | None:
        now = self._clock()
        with self._lock:
            data = self._read()
            item = data["items"].get(str(item_id or ""))
            if item is None:
                return None
            if "due" in fields:
                fields["due"], fields["due_ts"] = parse_due(fields["due"])
                fields["last_reminded_at"] = None              # a new due date may be reminded again
            if "priority" in fields:
                fields["priority"] = normalize_priority(fields["priority"])
            if fields.get("status") in (DONE, DISMISSED):
                fields.setdefault("resolved_at", now)
            elif fields.get("status") in (OPEN, PROPOSED):
                fields["resolved_at"] = None
            item.update(fields, updated_at=now)
            self._save(data)
            return dict(item)

    def set_status(self, item_id: str, status: str) -> dict | None:
        if status not in STATUSES:
            raise ValueError(msg("Unknown status: {status}", status=status))
        extra = {"accepted_at": self._clock()} if status == OPEN else {}
        return self.update(item_id, status=status, snoozed_until=None, **extra)

    def snooze(self, item_id: str, days: float = 1.0, until: float | None = None) -> dict | None:
        return self.update(item_id, snoozed_until=until if until else self._clock() + max(0.04, float(days)) * DAY_S)

    def open_count(self, user_id: str | None) -> dict[str, int]:
        items = self.list(user_id, OPEN)
        now = self._clock()
        active = [i for i in items if not is_snoozed(i, now)]
        return {"open": len(items), "active": len(active), "high": sum(1 for i in active if i.get("priority") == "high"),
                "proposed": len(self.list(user_id, PROPOSED))}

    def touch(self, item_ids: list[str], field: str) -> None:
        """last_mentioned_at / last_reminded_at = now for these items."""
        now = self._clock()
        with self._lock:
            data = self._read()
            for item_id in item_ids:
                if item_id in data["items"]:
                    data["items"][item_id][field] = now
            self._save(data)

    def meta(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._read()["meta"].get(key, default)

    def set_meta(self, key: str, value: Any) -> None:
        with self._lock:
            data = self._read()
            data["meta"][key] = value
            self._save(data)

    def user_ids(self) -> set:
        with self._lock:
            return {item.get("user_id") for item in self._read()["items"].values()}


def is_snoozed(item: dict, now: float | None = None) -> bool:
    until = item.get("snoozed_until")
    return bool(until) and float(until) > (time.time() if now is None else now)


def user_action_store(services: MemoryKnowledge) -> UserActionStore:
    """The store of the engine (created on first use, kept on the services)."""
    store = getattr(services, "user_actions", None)
    if store is None:
        store = UserActionStore(services.settings.paths.data_dir / "user_actions.json")
        try:
            services.user_actions = store
        except AttributeError:                       # read-only service views (tests, isolated runs)
            pass
    return store


def enabled(services: SettingsView) -> bool:
    return bool(getattr(services.settings.memory, "user_actions", True))


def public(item: dict, detection: dict | None = None) -> dict:
    """What the interface sees."""
    shown = {key: value for key, value in item.items() if key not in ("user_id", "check")}
    shown["snoozed"] = is_snoozed(item)
    shown["checkable"] = bool(item.get("check"))
    if detection is not None:
        shown["detected_done"] = bool(detection.get("done"))
        shown["detection"] = detection.get("reason", "")
        shown.update(localization_fields(detection.get("reason"), "detection_"))
    return shown


def action_card(item: dict) -> dict[str, Any]:
    """Chat attachment: the card reads the item state from the engine when it is rendered."""
    card = {"id": new_id(), "kind": CARD_KIND, "name": "user_action", "action_id": item["id"],
            "title": item.get("title", ""), "command": item.get("command", ""), "status": item.get("status")}
    return card


# --------------------------------------------------------------------------- #
# Auto-detection of done items
# --------------------------------------------------------------------------- #

def infer_check(command: str) -> dict | None:
    """A check CarlEgid can run to see whether the command was carried out (None when it cannot tell)."""
    text = str(command or "")
    if "ollama_tuning.sh" in text:
        return {"kind": "ollama_tuning"}
    try:
        words = shlex.split(text.replace("&&", " ; ").replace("\n", " ; "))
    except ValueError:
        words = text.split()
    words = [w for w in words if w != "sudo"]
    for index, word in enumerate(words[:-1]):
        nxt = words[index + 1]
        if word == "snap" and nxt == "install":
            package = next((w for w in words[index + 2:] if not w.startswith("-")), "")
            if package and package != ";":
                return {"kind": "path", "path": f"/snap/{package}"}
        if word in ("apt", "apt-get", "dnf", "yum", "brew", "zypper", "flatpak") and nxt == "install":
            package = next((w for w in words[index + 2:] if not w.startswith("-")), "")
            if package and package != ";" and re.fullmatch(r"[a-z0-9][a-z0-9+._-]{0,60}", package):
                return {"kind": "program", "name": package.split(".")[-1] if word == "flatpak" else package}
    from engine.memory.user_actions.infer import infer_more
    return infer_more(words)
