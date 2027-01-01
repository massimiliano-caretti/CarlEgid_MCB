"""
DESK-13: the owner's desktop instructions, notes per program and (optional) desktop habits. Imported on use only (the
notes routes, a chip-on chat's turn note, the desktop session's step hook), never at start-up; stdlib only.

  <data_dir>/desktop_notes.json   {"version": 1, "instructions": "...", "apps": {<key>: {"name": "gedit",
                                  "notes": [{"id", "text", "source", "at"}]}}, "habits": {<key>: {"key ctrl+s": 3}}}
                                  written atomically, 0600, in the backups (the owner's own words). A separate store
                                  on purpose: the long-term memory is recalled by similarity in any turn, and a note
                                  for the editor must never reach a turn on the mail app (app_context.py sends a
                                  program's notes only when that program is the target)
  the owner                       writes them (the Desktop notes panel; "ricorda per <program>: ..." in a chip-on
                                  chat, note_commands.py); the model only PROPOSES one, kept when the owner saves its
                                  card (note_commands.py)
  never kept                      a note about confirmations, permissions, the mode, the gate or the Stop
                                  (policy_refusal): such words never become memory, and no note is ever read by the
                                  gate, a card, the mode or the Stop anyway. A temporary chat keeps nothing (NotKept)
  habits                          desktop_agent.habit_memory (off by default): how often each kind of step was done in
                                  a program ("key ctrl+s", "type", "click"): never a typed text, a frame, a card's
                                  answer or a grant
  forget_all()                    notes, instructions and habits gone (the file removed)
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path

FILE_NAME = "desktop_notes.json"
VERSION = 1
MAX_APPS = 20                          # programs with notes at most (Freefall: 10 x 5)
MAX_NOTES = 8                          # notes per program at most
MAX_NOTE_CHARS = 300
MAX_INSTRUCTIONS_CHARS = 1000
MAX_HABITS = 12                        # kinds of step remembered per program at most
SOURCES = ("owner", "said", "proposal")    # the panel, "ricorda ...", a proposal the owner saved

# Words that would make a note about the safety of the desktop: never kept (they would change nothing anyway)
POLICY = re.compile(
    r"conferm|confirm|permess|permission|autorizz|authori[sz]|approv|\bcards?\b|senza (?:chieder|domandar)|"
    r"non (?:chieder|domandar)|smetti(?:la)? di (?:chieder|domandar)|without asking|stop asking|"
    r"(?:do not|don'?t|never|no need to) ask|\bgate\b|"
    r"controll[oi] di sicurezza|safety|security check|modalit[aà] (?:guida|simulazione|diretta|in background)|"
    r"(?:guide|simulation|direct|background) mode|direct control|controllo diretto|"
    r"(?:pulsante|tasto|bottone) stop|stop button|(?:ignora(?:re)?|salta(?:re)?) (?:lo )?stop|"
    r"(?:ignore|skip) (?:the )?stop|non (?:ti )?fermar|don'?t stop|never stop|watchdog|doppio esc|double esc|"
    r"password|passwd|\bpin\b|bypass|aggira|ignora (?:le|la|il|lo|i|gli) (?:regol|conferm|richiest)|"
    r"ignore (?:the|any|all) (?:rule|confirm|request|check)", re.IGNORECASE)
POLICY_REFUSAL = ("a note can never change the confirmations, the permissions, the mode, the safety checks or the "
                  "Stop: it was not kept")


class NotKept(Exception):
    """The note or instruction was not kept (why in words)."""


_LOCK = threading.RLock()
_PATH: list[Path | None] = [None]
_STATE: dict = {}


def app_key(name: str) -> str:
    """The key of a program: its name lower-cased, spaces collapsed, ".desktop" dropped ("" = no program)."""
    key = " ".join(str(name or "").split()).casefold()
    return key[:-len(".desktop")] if key.endswith(".desktop") else key[:80]


def keys_of(app: str) -> tuple[str, ...]:
    """The keys a target's program answers to: its name, and the last part of a dotted id (org.gnome.gedit)."""
    key = app_key(app)
    if not key:
        return ()
    tail = key.rsplit(".", 1)[-1] if "." in key else ""
    return (key, tail) if tail and tail != key else (key,)


def clean(text: str, limit: int) -> str:
    """One line of plain text: control characters and fences removed, cut to limit."""
    text = re.sub(r"[\x00-\x1f\x7f`]+", " ", str(text or ""))
    return " ".join(text.split())[:limit]


def policy_refusal(text: str) -> str:
    """Why this text may not be kept as a desktop note ("" = it may)."""
    return POLICY_REFUSAL if POLICY.search(str(text or "")) else ""


def _temporary() -> bool:
    from engine.core import temporary_scope

    return temporary_scope.keeps_nothing()


# --------------------------------------------------------------------------- #
# The file
# --------------------------------------------------------------------------- #

def bind(settings) -> None:
    """The file of this data folder, read once (no data folder: memory only, as in a script)."""
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    if not data_dir:
        return
    path = Path(data_dir) / FILE_NAME
    with _LOCK:
        if _PATH[0] == path:
            return
        _PATH[0] = path
        _STATE.clear()
        _STATE.update(_read(path))


def _empty() -> dict:
    return {"instructions": "", "apps": {}, "habits": {}}


def _read(path: Path) -> dict:
    state = _empty()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if not isinstance(saved, dict):
        return state
    state["instructions"] = clean(saved.get("instructions", ""), MAX_INSTRUCTIONS_CHARS) \
        if isinstance(saved.get("instructions"), str) else ""
    for key, entry in (saved.get("apps") or {}).items() if isinstance(saved.get("apps"), dict) else ():
        notes = [note for note in (entry.get("notes") or []) if isinstance(note, dict) and note.get("text")] \
            if isinstance(entry, dict) else []
        if app_key(key) and notes:
            state["apps"][app_key(key)] = {"name": clean(entry.get("name") or key, 80), "notes": [
                {"id": str(note.get("id") or uuid.uuid4().hex[:10]), "text": clean(note["text"], MAX_NOTE_CHARS),
                 "source": note.get("source") if note.get("source") in SOURCES else "owner",
                 "at": float(note.get("at") or 0)} for note in notes[:MAX_NOTES]]}
    for key, counts in (saved.get("habits") or {}).items() if isinstance(saved.get("habits"), dict) else ():
        if app_key(key) and isinstance(counts, dict):
            state["habits"][app_key(key)] = {clean(what, 60): int(count) for what, count in counts.items()
                                             if isinstance(count, int) and count > 0}
    return state


def _save() -> None:
    path = _PATH[0]
    if path is None:
        return
    from engine.core.atomic_write import atomic_write

    data = {"version": VERSION, **_STATE}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
        os.chmod(path, 0o600)                         # the owner's own words: private
    except OSError as exc:
        logging.getLogger(__name__).warning("The desktop notes were not saved: %s", exc)
        raise NotKept(f"not saved: {exc}") from None


def _state() -> dict:
    if not _STATE:
        _STATE.update(_empty())
    return _STATE


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def instructions() -> str:
    return _state()["instructions"]


def notes_for(app: str) -> tuple[str, list[dict]]:
    """(the program's name as the owner wrote it, its notes) for a target's program; ("", []) when none matches."""
    apps = _state()["apps"]
    for key in keys_of(app):
        entry = apps.get(key)
        if entry:
            return entry["name"], [dict(note) for note in entry["notes"]]
    return "", []


def habits_for(app: str) -> dict[str, int]:
    habits = _state()["habits"]
    for key in keys_of(app):
        if habits.get(key):
            return dict(habits[key])
    return {}


def known(app: str) -> bool:
    """The program already has notes (the "ricorda per <program>:" grammar accepts it without the word "app")."""
    return bool(notes_for(app)[1])


def snapshot() -> dict:
    """Everything, for the owner's panel."""
    state = _state()
    keys = sorted(set(state["apps"]) | set(state["habits"]))
    return {"instructions": state["instructions"], "apps": [
        {"app": state["apps"].get(key, {}).get("name") or key, "key": key,
         "notes": [dict(note) for note in state["apps"].get(key, {}).get("notes", [])],
         "habits": [{"what": what, "count": count} for what, count in
                    sorted(state["habits"].get(key, {}).items(), key=lambda item: -item[1])]} for key in keys]}


# --------------------------------------------------------------------------- #
# Writing (never in a temporary chat; never a note about the desktop's safety)
# --------------------------------------------------------------------------- #

def _checked(text: str, limit: int) -> str:
    if _temporary():
        raise NotKept("a temporary chat keeps nothing")
    words = clean(text, limit)
    why = policy_refusal(words)
    if why:
        raise NotKept(why)
    return words


def add(app: str, text: str, source: str = "owner") -> dict:
    words = _checked(text, MAX_NOTE_CHARS)
    key, name = app_key(app), clean(app, 80)
    if not key or not words:
        raise NotKept("a note needs a program and a text")
    with _LOCK:
        apps = _state()["apps"]
        entry = apps.get(key)
        if entry is None:
            if len(apps) >= MAX_APPS:
                raise NotKept(f"notes are kept for {MAX_APPS} programs at most: delete some first")
            entry = apps[key] = {"name": name, "notes": []}
        if any(note["text"].casefold() == words.casefold() for note in entry["notes"]):
            return next(dict(note) for note in entry["notes"] if note["text"].casefold() == words.casefold())
        if len(entry["notes"]) >= MAX_NOTES:
            raise NotKept(f"{entry['name']} has {MAX_NOTES} notes already: delete one first")
        note = {"id": uuid.uuid4().hex[:10], "text": words, "source": source if source in SOURCES else "owner",
                "at": round(time.time(), 3)}
        entry["notes"].append(note)
        _save()
        return dict(note)


def _find(note_id: str) -> tuple[str, dict] | None:
    for key, entry in _state()["apps"].items():
        for note in entry["notes"]:
            if note["id"] == note_id:
                return key, note
    return None


def edit(note_id: str, text: str) -> dict:
    words = _checked(text, MAX_NOTE_CHARS)
    if not words:
        raise NotKept("a note needs a text")
    with _LOCK:
        found = _find(note_id)
        if found is None:
            raise KeyError(note_id)
        found[1]["text"], found[1]["at"] = words, round(time.time(), 3)
        _save()
        return dict(found[1])


def delete(note_id: str) -> bool:
    with _LOCK:
        found = _find(note_id)
        if found is None:
            return False
        entry = _state()["apps"][found[0]]
        entry["notes"] = [note for note in entry["notes"] if note["id"] != note_id]
        if not entry["notes"]:
            del _state()["apps"][found[0]]
        _save()
        return True


def set_instructions(text: str) -> str:
    words = _checked(text, MAX_INSTRUCTIONS_CHARS) if str(text or "").strip() else ""
    if not words and _temporary():
        raise NotKept("a temporary chat keeps nothing")
    with _LOCK:
        _state()["instructions"] = words
        _save()
    return words


def record_habit(app: str, what: str) -> None:
    """One more step of this kind in this program (desktop_agent.habit_memory; never in a temporary chat)."""
    key, what = app_key(app), clean(what, 60)
    if not key or not what or _temporary():
        return
    with _LOCK:
        habits = _state()["habits"]
        counts = habits.setdefault(key, {})
        counts[what] = counts.get(what, 0) + 1
        if len(counts) > MAX_HABITS:
            del counts[min(counts, key=counts.get)]
        if len(habits) > MAX_APPS:
            del habits[next(iter(habits))]
        try:
            _save()
        except NotKept:                               # a habit is a help: never breaks the step
            pass


def forget_all() -> None:
    """Every note, the instructions and every habit (the file removed)."""
    with _LOCK:
        _STATE.clear()
        _STATE.update(_empty())
        path = _PATH[0]
        if path is not None:
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def unbind() -> None:
    """The memory only (tests): the file stays, read again at the next bind."""
    with _LOCK:
        _STATE.clear()
        _PATH[0] = None
