"""
Where the wikis live and whose wiki a turn uses: <data>/llm_wiki/main for the owner (CarlEgid's own wiki, also the
one `carlegid mcp-serve` serves, since its calls run in the owner's chat), <data>/llm_wiki/users/<id> for another
account when llm_wiki.user_wikis is on. One Wiki object per folder for the life of the engine.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from engine.assistant.llm_wiki.store import Limits, Wiki

FOLDER = "llm_wiki"
OWNER_SCOPE = "main"
SAFE_ID = re.compile(r"[^A-Za-z0-9_.-]+")

_WIKIS: dict[Path, Wiki] = {}
_LOCK = threading.Lock()


def root_of(data_dir: Path | str, scope: str = OWNER_SCOPE) -> Path:
    base = Path(data_dir) / FOLDER
    if scope == OWNER_SCOPE:
        return base / OWNER_SCOPE
    return base / "users" / (SAFE_ID.sub("_", scope).strip("._") or "unknown")


def wiki_at(root: Path, settings=None) -> Wiki:
    """The one Wiki of a folder (its limits from llm_wiki.* the first time)."""
    root = Path(root)
    with _LOCK:
        found = _WIKIS.get(root)
        if found is None:
            found = _WIKIS[root] = Wiki(root, Limits.of(settings) if settings is not None else None)
        return found


def forget_all() -> None:
    """Drops the kept Wiki objects (tests, and a data folder that changed)."""
    with _LOCK:
        _WIKIS.clear()
