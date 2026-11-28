"""
The owner's approvals of a model's own code (UNS-23): `trust_remote_code` stays refused for every model unless the
owner approved that exact repository AND commit (a 40-hex revision, never a branch name that can move).

  approve(root, repo, revision, files, by)   stores the approval with the custom files it covered (their names and
                                             sizes as seen), when and by whom
  revoke(root, repo, revision)               marks it revoked (kept, with the time: nothing is deleted)
  allowed(root, repo, revision)              True only for an approval that is not revoked
  listing(root)                              every approval, newest first, revoked ones included
  source_of(folder)                          (repo, revision) of a local folder: the Hub page's own record
                                             (.carlegid_source.json, written by a download) or the Hugging Face cache
                                             layout models--<org>--<name>/snapshots/<commit>/

Stored in <data_dir>/model_hub/remote_code.json (written atomically, 0600).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

FILE = "remote_code.json"
SOURCE_FILE = ".carlegid_source.json"
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
_lock = threading.Lock()


def _path(root: Path) -> Path:
    return Path(root) / FILE


def _load(root: Path) -> list[dict]:
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("approvals") if isinstance(data, dict) else None
    return [item for item in items or [] if isinstance(item, dict)]


def _save(root: Path, items: list[dict]) -> None:
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"approvals": items}, indent=1, sort_keys=True), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def check(repo: str, revision: str) -> tuple[str, str]:
    """(repo, revision) when both are exact; ValueError naming what is wrong."""
    repo, revision = str(repo or "").strip(), str(revision or "").strip().lower()
    if not REPO.fullmatch(repo):
        raise ValueError("the repository must be 'owner/name'")
    if not COMMIT.fullmatch(revision):
        raise ValueError("the revision must be the full 40-character commit, not a branch or a tag")
    return repo, revision


def _active(item: dict, repo: str, revision: str) -> bool:
    return item.get("repo") == repo and item.get("revision") == revision and not item.get("revoked_at")


def allowed(root: Path, repo: str, revision: str) -> bool:
    try:
        repo, revision = check(repo, revision)
    except ValueError:
        return False
    with _lock:
        return any(_active(item, repo, revision) for item in _load(root))


def approve(root: Path, repo: str, revision: str, files: list[dict] | None = None, by: str = "") -> dict:
    repo, revision = check(repo, revision)
    with _lock:
        items = _load(root)
        found = next((item for item in items if _active(item, repo, revision)), None)
        if found:
            return found
        item = {"repo": repo, "revision": revision, "approved_at": time.time(), "by": str(by or ""),
                "files": [{"name": str(f.get("name")), "size": int(f.get("size") or 0)} for f in files or []][:200],
                "revoked_at": None}
        items.append(item)
        _save(root, items)
        return item


def revoke(root: Path, repo: str, revision: str) -> bool:
    repo, revision = check(repo, revision)
    with _lock:
        items = _load(root)
        changed = False
        for item in items:
            if _active(item, repo, revision):
                item["revoked_at"] = time.time()
                changed = True
        if changed:
            _save(root, items)
        return changed


def listing(root: Path) -> list[dict]:
    with _lock:
        items = _load(root)
    return sorted(items, key=lambda item: -float(item.get("approved_at") or 0))


def source_of(folder: str | os.PathLike) -> dict[str, Any]:
    """{"repo", "revision", "from"} of a local model folder ({} when unknown)."""
    path = Path(folder).expanduser()
    record = path / SOURCE_FILE
    try:
        data = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict) and data.get("repo"):
        return {"repo": str(data["repo"]), "revision": str(data.get("revision") or ""), "from": SOURCE_FILE}
    parts = path.parts
    if "snapshots" in parts:
        index = parts.index("snapshots")
        if index + 1 < len(parts) and parts[index - 1].startswith("models--"):
            repo = parts[index - 1].removeprefix("models--").replace("--", "/", 1)
            return {"repo": repo, "revision": parts[index + 1], "from": "huggingface cache"}
    return {}


def write_source(folder: Path, repo: str, revision: str, files: dict[str, str]) -> None:
    """The Hub page's record of where a downloaded folder came from (merged with the one already there)."""
    record = Path(folder) / SOURCE_FILE
    try:
        known = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
    except (OSError, ValueError):
        known = {}
    if not isinstance(known, dict) or known.get("repo") not in (None, repo):
        known = {}
    if known.get("revision") not in (None, revision):
        known["files"] = {}
    merged = {**(known.get("files") or {}), **files}
    temporary = record.with_name(record.name + ".tmp")
    temporary.write_text(json.dumps({"repo": repo, "revision": revision, "files": merged}, indent=1, sort_keys=True),
                         encoding="utf-8")
    temporary.replace(record)
