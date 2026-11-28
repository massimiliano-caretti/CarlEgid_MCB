"""
Convert once: the key of an import and the folders that already hold its result.

The key is the sha256 of the converter version, every source file (path, size, content sha256), every option and the
tokenizer files measured with. The datasets folder keeps an index key -> output folders (.import_index.json); a
folder counts as a hit only while its manifest names the same key and its data files still have the sha256 the
manifest recorded (a dataset edited by hand is converted again, never trusted).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

CONVERTER_VERSION = 1                    # raise it when the conversion changes: every cached import is redone
INDEX = ".import_index.json"
MANIFEST = "manifest.json"
BLOCK = 1 << 20


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(paths: list[Path]) -> list[dict]:
    return [{"path": str(path), "bytes": path.stat().st_size, "sha256": file_sha256(path)} for path in paths]


def import_key(sources: list[dict], options: dict, tokenizer: list[dict]) -> str:
    payload = {"converter": CONVERTER_VERSION, "sources": sources, "options": options, "tokenizer": tokenizer}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


# --------------------------------------------------------------------------- #
# Index
# --------------------------------------------------------------------------- #

def _read_index(root: Path) -> dict[str, list[str]]:
    try:
        value = json.loads((root / INDEX).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(root: Path, key: str, folder: Path) -> None:
    """Adds the folder to the key's entry (written to a temporary file, then renamed over the index)."""
    root.mkdir(parents=True, exist_ok=True)
    index = _read_index(root)
    folders = [f for f in index.get(key, []) if f != str(folder)] + [str(folder)]
    index[key] = folders
    temporary = root / f"{INDEX}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temporary, root / INDEX)


def verified(folder: Path, key: str) -> bool:
    """The folder still holds the import of `key`, unchanged."""
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if manifest.get("import_key") != key:
        return False
    files = manifest.get("files") or {}
    try:
        return bool(files) and all(file_sha256(folder / name) == digest for name, digest in files.items())
    except OSError:
        return False


def find(root: Path | None, key: str) -> Path | None:
    """The newest folder that holds this import unchanged (None: convert)."""
    if root is None:
        return None
    for folder in reversed(_read_index(root).get(key, [])):
        if verified(Path(folder), key):
            return Path(folder)
    return None
