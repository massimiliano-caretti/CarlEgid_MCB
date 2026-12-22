"""
Which installed app "apri X" names, read from the desktop entries (the folders actions.desktop_entry reads), for the
instant desktop commands (instant.py, desk_turn.py). Imported on use only, never at start-up.

  named(name, language)     the app's full name when exactly one installed app has X as its whole name, or as one
                            whole word of its name ("Firefox" -> "Firefox Web Browser", Ubuntu's own entry):
                            actions.desktop_entry finds that full name again when it opens the app. "" = none or
                            several (never a pick among two)
  suggestion(name, language)  the installed app whose name is closest to X ("Brawler" -> "Brave"), never opened: the
                            owner is asked "intendevi ...?". "" = nothing close enough

Live 2026-12-22: "Apri Brawler" went to the model, which planned a click on a "Brawler" icon that does not exist.
"""

from __future__ import annotations

import configparser
import difflib
import os
import re
from pathlib import Path

NEAR = 0.6                     # difflib ratio from which a name is offered as "did you mean"
MIN_WORD = 3                   # shorter words of a name ("Web", "X") are never matched alone
WORDS = re.compile(r"[^\W_]+", re.UNICODE)


def _folders() -> list[Path]:
    from engine.tools.desktop.actions import _data_dirs

    return [folder / "applications" for folder in _data_dirs()]


def entries(language: str = "", folders: list[Path] | None = None) -> list[tuple[str, list[str]]]:
    """(entry id, its names: Name, the localised Name of `language`) of every app shown in the menus."""
    language = (language or os.environ.get("LANG", "")).split(".")[0].split("_")[0]
    found: dict[str, list[str]] = {}
    for applications in folders if folders is not None else _folders():
        if not applications.is_dir():
            continue
        for path in sorted(applications.glob("*.desktop")):
            if path.stem in found:
                continue                                       # the user's own entry hides the system one
            parser = configparser.RawConfigParser(strict=False, interpolation=None)
            parser.optionxform = str
            try:
                parser.read(path, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (configparser.Error, KeyError, UnicodeDecodeError):
                continue
            if entry.get("NoDisplay", "").lower() == "true" or entry.get("Type", "Application") != "Application":
                continue
            names = [entry.get("Name", "")]
            names += [value for key, value in entry.items()
                      if key.startswith("Name[") and language and key[5:].split("_")[0].rstrip("]") == language]
            found[path.stem] = [" ".join(name.split()) for name in names if name and name.strip()]
    return list(found.items())


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def named(name: str, language: str = "", folders: list[Path] | None = None) -> str:
    """The full name of the one app whose name is X or holds X as a whole word ("" = none, or several)."""
    wanted = _fold(name)
    if len(wanted) < MIN_WORD:
        return ""
    hits: dict[str, str] = {}
    for entry_id, names in entries(language, folders):
        for full in names:
            folded = _fold(full)
            words = WORDS.findall(folded)
            if folded == wanted or (" " not in wanted and wanted in words) or folded.startswith(wanted + " "):
                hits.setdefault(entry_id, full)
                break
    return next(iter(hits.values())) if len(hits) == 1 else ""


def suggestion(name: str, language: str = "", folders: list[Path] | None = None) -> str:
    """The installed app closest to X by spelling (same first letter, ratio >= NEAR), "" when none is close."""
    wanted = _fold(name)
    if len(wanted) < MIN_WORD:
        return ""
    best, score = "", 0.0
    for _entry_id, names in entries(language, folders):
        for full in names:
            folded = _fold(full)
            for word in {folded, *(w for w in WORDS.findall(folded) if len(w) >= MIN_WORD)}:
                if word[:1] != wanted[:1]:
                    continue
                ratio = difflib.SequenceMatcher(None, wanted, word).ratio()
                if ratio > score:
                    best, score = full, ratio
    return best if score >= NEAR else ""


__all__ = ["entries", "named", "suggestion"]
