"""
PERSONALISATION of the news, kept ONLY on this computer (data/society/personal.json): the topics and words the user
follows or mutes, the reading list (saved articles) and the reading history.

The history is written only when society.reading_history is on (default) and is capped (MAX_HISTORY entries, the
oldest dropped). Clearing it, or removing an entry of the reading list, edits only this file: a saved copy of an
article in the chat's outputs folder is a user file and is never deleted here.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from engine.domains.humanities.society.digest import Preferences
from engine.domains.humanities.society.topics import TOPICS, topic_id

PERSONAL_FILE = "personal.json"
MAX_HISTORY = 500
MAX_READING_LIST = 300
MAX_WORDS = 50


class PersonalStore:
    def __init__(self, folder: Path):
        self._path = folder / PERSONAL_FILE
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        for key in ("followed_topics", "followed_words", "muted_topics", "muted_words", "reading_list", "history"):
            if not isinstance(data.get(key), list):
                data[key] = []
        return data

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self._path)

    def snapshot(self) -> dict:
        with self._lock:
            return self._read()

    def preferences(self) -> Preferences:
        data = self.snapshot()
        return Preferences(data["followed_topics"], data["followed_words"], data["muted_topics"], data["muted_words"])

    def change_interest(self, action: str, value: str) -> str:
        """follow / unfollow / mute / unmute a topic (a known topic id or name) or a word / phrase."""
        value = " ".join(str(value or "").split())[:80]
        if not value:
            raise ValueError("say which topic or word")
        topic = topic_id(value)
        kind = "topics" if topic else "words"
        entry = topic or value.lower()
        with self._lock:
            data = self._read()
            if action in ("follow", "mute"):
                target = f"{'followed' if action == 'follow' else 'muted'}_{kind}"
                opposite = f"{'muted' if action == 'follow' else 'followed'}_{kind}"
                if entry not in data[target]:
                    if len(data[target]) >= MAX_WORDS:
                        raise ValueError(f"at most {MAX_WORDS} entries")
                    data[target].append(entry)
                if entry in data[opposite]:
                    data[opposite].remove(entry)
            elif action in ("unfollow", "unmute"):
                target = f"{'followed' if action == 'unfollow' else 'muted'}_{kind}"
                if entry not in data[target]:
                    raise ValueError(f"{value!r} is not in the list")
                data[target].remove(entry)
            else:
                raise ValueError(f"unknown action {action!r}")
            self._write(data)
        label = TOPICS.get(entry, entry)
        return f"{action} {'topic' if topic else 'word'}: {label}"

    def save_article(self, title: str, url: str, outlet: str = "", file: str = "") -> dict:
        entry = {"title": title[:300], "url": url, "outlet": outlet[:120], "file": file,
                 "added_at": datetime.now().isoformat(timespec="minutes"), "read": False}
        with self._lock:
            data = self._read()
            data["reading_list"] = [e for e in data["reading_list"] if e.get("url") != url]
            data["reading_list"].insert(0, entry)
            del data["reading_list"][MAX_READING_LIST:]
            self._write(data)
        return entry

    def mark_read(self, url: str) -> bool:
        with self._lock:
            data = self._read()
            found = False
            for entry in data["reading_list"]:
                if entry.get("url") == url:
                    entry["read"], found = True, True
            if found:
                self._write(data)
            return found

    def unsave(self, url: str) -> bool:
        with self._lock:
            data = self._read()
            kept = [e for e in data["reading_list"] if e.get("url") != url]
            if len(kept) == len(data["reading_list"]):
                return False
            data["reading_list"] = kept
            self._write(data)
            return True

    def record_reading(self, title: str, url: str, outlet: str = "") -> None:
        with self._lock:
            data = self._read()
            data["history"].insert(0, {"title": title[:300], "url": url, "outlet": outlet[:120],
                                       "read_at": datetime.now().isoformat(timespec="minutes")})
            del data["history"][MAX_HISTORY:]
            self._write(data)

    def clear_history(self) -> int:
        with self._lock:
            data = self._read()
            count = len(data["history"])
            data["history"] = []
            self._write(data)
            return count


def society_folder(settings) -> Path:
    """data/society: the sources, the preferences, the reading list and history (this computer only)."""
    return Path(settings.paths.data_dir) / "society"
