"""
The diary of the day (episodic memory): what was said today, the promises made, the people named.

One JSON file per user and day under <data_dir>/presence/diary/<user>/<YYYY-MM-DD>.json, written after each turn
(presence.diary, off by default; owner turns only, never temporary chats or turns with memory frozen):

    {"date": "2026-10-10", "entries": [{"at": "2026-10-10T08:12:03+02:00", "conversation_id": "...",
      "user": "...", "assistant": "...", "topics": [...], "people": [...], "promises": [{"who", "text"}],
      "learned": [{"kind", "text"}]}], "consolidated": false}

Everything is extracted by rules, never by a model:
  - topics: the significant words of the user's message (the same rule as the briefing cards);
  - people: names of the user's contacts written in the text, and capitalised names after "con / with / chiama /
    call / tell..." (not the first word of a sentence alone);
  - promises: sentences where CarlEgid commits to something ("ti ricorderò", "I'll let you know") or the user does
    ("devo chiamare", "I promised", "I said I would");
  - learned: preferences and corrections the user stated (reflection.after_turn); they become memories only after
    the user confirms them (consolidation, proactive.py).

recall() answers "what did I tell you this morning?" from the stored entries (part of the day, words, people).
to_markdown() is the readable form (also exported to the chat's outputs). Nothing here deletes a diary.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from engine.core.service_views import Presence

OWNER_KEY = "__owner__"
TEXT_CHARS = 600                     # each side of an exchange is kept up to this many characters
MAX_ENTRIES = 400                    # a day keeps at most this many exchanges (the oldest beyond are dropped)
PARTS = {"night": (0, 5), "morning": (5, 12), "afternoon": (12, 18), "evening": (18, 24)}
PART_WORDS = {"stamattina": "morning", "stamani": "morning", "this morning": "morning", "mattina": "morning",
              "oggi pomeriggio": "afternoon", "pomeriggio": "afternoon", "this afternoon": "afternoon",
              "stasera": "evening", "sera": "evening", "this evening": "evening", "tonight": "evening",
              "stanotte": "night", "last night": "night"}

ASSISTANT_PROMISE = re.compile(
    r"[^.!?\n]*\b(ti\s+ricorder[òo]|te\s+lo\s+ricordo|ti\s+avviser[òo]|ti\s+far[òo]\s+sapere|ci\s+penso\s+io|"
    r"lo\s+far[òo]|ti\s+aggiorner[òo]|controller[òo]|i'?ll\s+remind\s+you|i\s+will\s+remind\s+you|"
    r"i'?ll\s+let\s+you\s+know|i\s+will\s+let\s+you\s+know|i'?ll\s+get\s+back\s+to\s+you|i'?ll\s+keep\s+an\s+eye|"
    r"i'?ll\s+check|i\s+will\s+check)\b[^.!?\n]*[.!?]?", re.IGNORECASE)
USER_PROMISE = re.compile(
    r"[^.!?\n]*\b(devo\s+(?:chiamare|scrivere|mandare|comprare|ricordarmi|passare|finire|preparare)|"
    r"ho\s+promesso|ti\s+ho\s+detto\s+che\s+(?:avrei|sarei)|mi\s+sono\s+impegnat[oa]|"
    r"i\s+(?:have|need)\s+to\s+(?:call|write|send|buy|finish|prepare|pick\s+up)|i\s+promised|"
    r"i\s+said\s+i\s+would|i'?ll\s+(?:call|write|send|buy)\b)[^.!?\n]*[.!?]?", re.IGNORECASE)
NAME_AFTER = re.compile(
    r"\b(?:con|chiama|chiamare|sentito|sentire|scrivi\s+a|scrivere\s+a|dire\s+a|detto\s+a|da|with|call|"
    r"tell|told|ask|meet|met|text|email)\s+([A-ZÀ-Ý][a-zà-ÿ]{2,}(?:\s+[A-ZÀ-Ý][a-zà-ÿ]{2,})?)")
NOT_NAMES = {"CarlEgid", "CarlEgid", "Google", "Python", "Ollama", "Linux", "Windows", "Monday", "Tuesday",
             "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "Lunedì", "Martedì", "Mercoledì", "Giovedì",
             "Venerdì", "Sabato", "Domenica", "Natale", "Pasqua"}


def user_key(user_id: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", user_id) if user_id else OWNER_KEY


def part_of(moment: datetime) -> str:
    for name, (start, end) in PARTS.items():
        if start <= moment.hour < end:
            return name
    return "evening"


def part_named(text: str) -> str:
    """The part of the day named in a question ("cosa ti ho detto stamattina?" -> "morning"; "" = none)."""
    lowered = (text or "").lower()
    for words, part in sorted(PART_WORDS.items(), key=lambda item: -len(item[0])):
        if re.search(rf"(?<!\w){re.escape(words)}(?!\w)", lowered):
            return part
    return ""


def _sentences(pattern: re.Pattern, text: str, limit: int = 3) -> list[str]:
    found = []
    for match in pattern.finditer(text or ""):
        sentence = " ".join(match.group(0).split()).strip(" -*")
        if sentence and sentence not in found:
            found.append(sentence[:200])
        if len(found) >= limit:
            break
    return found


def promises_in(user_text: str, assistant_text: str) -> list[dict]:
    return ([{"who": "assistant", "text": s} for s in _sentences(ASSISTANT_PROMISE, assistant_text)]
            + [{"who": "user", "text": s} for s in _sentences(USER_PROMISE, user_text)])


def people_in(text: str, contacts: list[str] | None = None) -> list[str]:
    """Contacts written in the text (whole words, case-insensitive) + capitalised names after a verb of contact."""
    found: list[str] = []
    lowered = (text or "").lower()
    for name in contacts or []:
        name = str(name or "").strip()
        if name and re.search(rf"(?<!\w){re.escape(name.lower())}(?!\w)", lowered) and name not in found:
            found.append(name)
    for match in NAME_AFTER.finditer(text or ""):
        name = match.group(1).strip()
        if name.split()[0] not in NOT_NAMES and not any(name in known or known in name for known in found):
            found.append(name)
    return found[:8]


def topics_in(text: str, limit: int = 4) -> list[str]:
    from engine.assistant.personal.pick_up import topic_words

    try:
        return topic_words(text, limit)
    except Exception:                                   # the topics are a help: never a reason to lose the entry
        return []


@dataclass
class Recall:
    day: str
    part: str
    entries: list[dict]

    def to_dict(self) -> dict:
        return {"day": self.day, "part": self.part or "whole day", "exchanges": len(self.entries),
                "entries": self.entries}


class DiaryStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()
        # (user key, day) of the past days known to be consolidated: the background job does not re-read every old
        # diary file each minute (a past day never changes once consolidated)
        self._consolidated: set[tuple[str, str]] = set()

    def is_consolidated(self, user_id: str | None, day: str) -> bool:
        key = (user_key(user_id), str(day))
        if key in self._consolidated:
            return True
        if self.read(user_id, day).get("consolidated"):
            self._consolidated.add(key)
            return True
        return False

    def path(self, user_id: str | None, day: date | str) -> Path:
        return self.root / user_key(user_id) / f"{day if isinstance(day, str) else day.isoformat()}.json"

    def read(self, user_id: str | None, day: date | str) -> dict[str, Any]:
        path = self.path(user_id, day)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return data
        except (OSError, ValueError):
            pass
        return {"date": str(day), "entries": [], "consolidated": False}

    def write(self, user_id: str | None, day: date | str, data: dict) -> None:
        path = self.path(user_id, day)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(path)

    def days(self, user_id: str | None) -> list[str]:
        folder = self.root / user_key(user_id)
        if not folder.is_dir():
            return []
        return sorted(p.stem for p in folder.glob("????-??-??.json"))

    def users(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir()) if self.root.is_dir() else []

    def add(self, user_id: str | None, moment: datetime, conversation_id: str | None, user_text: str,
            assistant_text: str, contacts: list[str] | None = None, learned: list[dict] | None = None) -> dict:
        """Records one exchange (with what the rules extract) and returns the entry."""
        entry = {"at": moment.isoformat(timespec="seconds"), "conversation_id": conversation_id,
                 "user": " ".join(str(user_text or "").split())[:TEXT_CHARS],
                 "assistant": " ".join(str(assistant_text or "").split())[:TEXT_CHARS],
                 "topics": topics_in(user_text), "people": people_in(f"{user_text}\n{assistant_text}", contacts),
                 "promises": promises_in(user_text, assistant_text), "learned": list(learned or [])}
        day = moment.date()
        with self._lock:
            data = self.read(user_id, day)
            data["entries"] = (data["entries"] + [entry])[-MAX_ENTRIES:]
            data["consolidated"] = False if entry["learned"] else bool(data.get("consolidated"))
            if not data["consolidated"]:
                self._consolidated.discard((user_key(user_id), day.isoformat()))
            self.write(user_id, day, data)
        return entry

    def mark_consolidated(self, user_id: str | None, day: str) -> None:
        with self._lock:
            data = self.read(user_id, day)
            if data["entries"]:
                data["consolidated"] = True
                self.write(user_id, day, data)
                self._consolidated.add((user_key(user_id), str(day)))

    def entries(self, user_id: str | None, day: date | str) -> list[dict]:
        return list(self.read(user_id, day)["entries"])

    def recent_topics(self, user_id: str | None, day: date | str, limit: int = 6) -> list[str]:
        """Topics and people of today's talk, newest first (they resolve "the one from before")."""
        found: list[str] = []
        for entry in reversed(self.entries(user_id, day)):
            for item in list(entry.get("people") or []) + list(entry.get("topics") or []):
                if item not in found:
                    found.append(item)
            if len(found) >= limit:
                break
        return found[:limit]

    def promises(self, user_id: str | None, day: date | str, who: str = "") -> list[dict]:
        return [{"at": entry["at"], **promise} for entry in self.entries(user_id, day)
                for promise in entry.get("promises") or [] if not who or promise.get("who") == who]

    def recall(self, user_id: str | None, day: date | str, part: str = "", query: str = "",
               limit: int = 20) -> Recall:
        """The exchanges of a day, of one part of it ("morning"...) and / or containing the query's words."""
        words = [w for w in re.findall(r"\w{3,}", (query or "").lower())]
        chosen = []
        for entry in self.entries(user_id, day):
            try:
                moment = datetime.fromisoformat(entry["at"])
            except (KeyError, ValueError):
                continue
            if part and part_of(moment) != part:
                continue
            haystack = " ".join([entry.get("user", ""), entry.get("assistant", ""),
                                 " ".join(entry.get("people") or []), " ".join(entry.get("topics") or [])]).lower()
            if words and not any(word in haystack for word in words):
                continue
            chosen.append(entry)
        return Recall(str(day), part, chosen[-limit:])

    def summary(self, user_id: str | None, day: date | str) -> dict:
        entries = self.entries(user_id, day)
        people: list[str] = []
        topics: list[str] = []
        for entry in entries:
            people += [p for p in entry.get("people") or [] if p not in people]
            topics += [t for t in entry.get("topics") or [] if t not in topics]
        return {"day": str(day), "exchanges": len(entries), "people": people[:12], "topics": topics[:12],
                "promises": self.promises(user_id, day), "first": entries[0]["at"] if entries else "",
                "last": entries[-1]["at"] if entries else ""}


def to_markdown(data: dict) -> str:
    """The readable diary of one day."""
    lines = [f"# Diary of {data.get('date', '')}", ""]
    for entry in data.get("entries") or []:
        lines.append(f"## {str(entry.get('at', ''))[11:16]}")
        lines.append(f"- **User:** {entry.get('user', '')}")
        if entry.get("assistant"):
            lines.append(f"- **CarlEgid:** {entry['assistant']}")
        if entry.get("people"):
            lines.append("- People: " + ", ".join(entry["people"]))
        for promise in entry.get("promises") or []:
            lines.append(f"- Promise ({promise.get('who')}): {promise.get('text')}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def diary_store(services: Presence) -> DiaryStore:
    store = getattr(services, "presence_diary", None)
    if store is None:
        store = DiaryStore(Path(services.settings.paths.data_dir) / "presence" / "diary")
        try:
            services.presence_diary = store
        except AttributeError:                          # read-only service views (tests, isolated runs)
            pass
    return store
