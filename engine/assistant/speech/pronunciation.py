"""
The pronunciation dictionary of the voice (UNS-24): words and patterns said the way the owner, or a user, wants.

Every voice reads the same audio text: after the Markdown cleanup (text_to_speech.markdown_to_speech_text), right
before the engine gets it, spoken() rewrites the dictionary's words once, in one pass (a respelling never feeds
another entry). Only the audio text changes: the chat's written text, its memories and its search never see it.

  entry        {word, say, ipa, language, whole_word, match_case, regex, on} (pronunciation_entries.py checks them)
  engines      piper     an espeak Piper voice: the IPA as raw phonemes, [[ ... ]] (piper-tts >= 1.3)
               kokoro_en Kokoro's English voices: [say](/ipa/), misaki's own pronunciation mark
               plain     every other voice (Kokoro's other languages, the saved voices: Chatterbox, Qwen3-TTS,
                         WhisperSpeech): the respelling `say`
  priority     the longest word first; the user's own entry before a shared one with the same word; plain words
               before wildcard words, before regular expressions (pronunciation_reader.py: one pass, prefix trees)
  scopes       the shared entries (the owner's, for everyone) and each user's own, both in data/pronunciation.json

Fast path: with no entry for the voice's language spoken() returns the very same string (byte-identical audio text);
otherwise one regular expression per (user, language, engine), compiled at its first use and cached until an edit
(about 15 us a sentence with 50 or 500 entries: the plain words sit in prefix trees, not in one alternative each).
The reader of the moment is a ContextVar set by the speech route (reading_for); asyncio.to_thread carries it into the
synthesis thread. A draft (the editor's unsaved entries, the "listen" button) is compiled for that request only.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
from collections.abc import Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from engine.assistant.speech.pronunciation_entries import EVERYONE, MINE, clean_entries, limit_of
from engine.assistant.speech.pronunciation_reader import KOKORO_EN, PIPER, PLAIN, compile_reader

logger = logging.getLogger(__name__)

FILE_NAME = "pronunciation.json"
MAX_READERS = 128                       # compiled readers kept (users x languages x engines); then started afresh

_READER: ContextVar[tuple[str | None, dict | None]] = ContextVar("carlegid_pronunciation_reader",
                                                                 default=(None, None))


def user_key(user_id: str | None) -> str:
    return user_id or "owner"


@contextlib.contextmanager
def reading_for(user_id: str | None, draft: dict | None = None) -> Iterator[None]:
    """The user whose own entries apply to the readings inside the block; `draft` ({scope, entries}, already
    checked) replaces that scope's saved entries for this reading only (the editor's "listen")."""
    token = _READER.set((user_key(user_id), draft))
    try:
        yield
    finally:
        _READER.reset(token)


class Book:
    """The dictionary file (data/pronunciation.json): {"version", "everyone": [...], "users": {key: [...]}}."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / FILE_NAME
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None
        self._readers: dict[tuple, Any] = {}

    # ----- the stored entries -----------------------------------------------------------------------------------

    def _loaded(self) -> dict[str, Any]:
        if self._data is None:
            with self._lock:
                if self._data is None:
                    self._data = self._read()
        return self._data

    def _read(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"everyone": [], "users": {}}
        except (OSError, ValueError) as exc:          # unreadable: nothing applies, the file is left as it is
            logger.warning("Pronunciation dictionary not read (%s): %s", self.path, exc)
            return {"everyone": [], "users": {}}
        raw = raw if isinstance(raw, dict) else {}
        users = raw.get("users") if isinstance(raw.get("users"), dict) else {}
        return {"everyone": clean_entries(raw.get("everyone"), regex_allowed=True, strict=False),
                "users": {str(key): kept for key, value in users.items()
                          if (kept := clean_entries(value, regex_allowed=False, strict=False, limit=limit_of(MINE)))}}

    def entries(self, scope: str, user_id: str | None = None) -> list[dict]:
        data = self._loaded()
        if scope == EVERYONE:
            return [dict(entry) for entry in data["everyone"]]
        return [dict(entry) for entry in data["users"].get(user_key(user_id), [])]

    def save(self, scope: str, entries: list[dict], user_id: str | None = None, owner: bool = False) -> list[dict]:
        """Replaces one scope's entries (checked: ValueError says what is wrong); the previous file is kept as
        pronunciation.json.bak. The compiled readers start afresh."""
        if scope == EVERYONE and not owner:
            raise PermissionError("only the owner edits the shared entries")
        cleaned = clean_entries(entries, regex_allowed=scope == EVERYONE, strict=True, limit=limit_of(scope))
        with self._lock:
            data = self._data if self._data is not None else self._read()
            data = {"everyone": list(data["everyone"]), "users": dict(data["users"])}
            if scope == EVERYONE:
                data["everyone"] = cleaned
            elif cleaned:
                data["users"][user_key(user_id)] = cleaned
            else:
                data["users"].pop(user_key(user_id), None)
            self._write(data)
            self._data = data
            self._readers = {}
        return [dict(entry) for entry in cleaned]

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.path.with_name(FILE_NAME + ".bak").write_bytes(self.path.read_bytes())
        temporary = self.path.with_name(FILE_NAME + ".tmp")
        temporary.write_text(json.dumps({"version": 1, **data}, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.path)

    # ----- reading ----------------------------------------------------------------------------------------------

    def spoken(self, text: str, language: str | None, engine: str = PLAIN) -> str:
        """`text` with the dictionary's words said as written in it (the same string when nothing applies)."""
        key, draft = _READER.get()
        data = self._loaded()
        if draft is None and not data["everyone"] and not (key and data["users"].get(key)):
            return text
        language = (language or "")[:2].lower()
        if draft is not None:
            reader = compile_reader(self._chosen(data, key, draft), language, engine)
        else:
            cache_key = (key, language, engine)
            reader = self._readers.get(cache_key, False)
            if reader is False:
                reader = compile_reader(self._chosen(data, key, None), language, engine)
                if len(self._readers) >= MAX_READERS:
                    self._readers = {}
                self._readers[cache_key] = reader
        return text if reader is None or not text else reader(text)

    @staticmethod
    def _chosen(data: dict, key: str | None, draft: dict | None) -> tuple[list[dict], list[dict]]:
        mine = data["users"].get(key, []) if key else []          # no reader known: the shared entries only
        shared = data["everyone"]
        if draft is not None:
            mine = draft["entries"] if draft["scope"] == MINE else mine
            shared = draft["entries"] if draft["scope"] == EVERYONE else shared
        return mine, shared


def checked_draft(raw: Any, owner: bool) -> dict | None:
    """The editor's unsaved entries ({scope, entries}) checked like a save (ValueError / PermissionError), or None."""
    if raw is None:
        return None
    scope = raw.get("scope") if isinstance(raw, dict) else None
    if scope not in (EVERYONE, MINE):
        raise ValueError("unknown scope")
    if scope == EVERYONE and not owner:
        raise PermissionError("only the owner edits the shared entries")
    entries = clean_entries(raw.get("entries"), regex_allowed=scope == EVERYONE, strict=True, limit=limit_of(scope))
    return {"scope": scope, "entries": entries}


# ----- the dictionary of this engine process ------------------------------------------------------------------------

_BOOK: Book | None = None


def install(book: Book | None) -> None:
    """The dictionary every voice reads with (None = no dictionary). The container names its folder through
    text_to_speech.install_lexicon at start; this module, imported at the first reading, installs it then."""
    global _BOOK
    _BOOK = book


def book() -> Book | None:
    return _BOOK


def spoken(text: str, language: str | None, engine: str = PLAIN) -> str:
    """The shared pre-synthesis step: `text` (already cleaned for reading) with the dictionary applied for the voice's
    language and engine; the very same string when there is no dictionary or nothing applies. Never raises: a
    dictionary that cannot be applied leaves the text as it was."""
    current = _BOOK
    if current is None or not text:
        return text
    try:
        return current.spoken(text, language, engine)
    except Exception as exc:                            # a help: the reading always goes on
        logger.warning("Pronunciation dictionary not applied: %s", exc)
        return text


def _adopt_home() -> None:
    """The dictionary the container named before this module was imported (text_to_speech.install_lexicon)."""
    from engine.assistant.speech.text_to_speech import take_lexicon_home

    home = take_lexicon_home()
    if home is not None:
        install(Book(home))


_adopt_home()

__all__ = ["Book", "EVERYONE", "KOKORO_EN", "MINE", "PIPER", "PLAIN", "book", "checked_draft", "install",
           "reading_for", "spoken", "user_key"]
