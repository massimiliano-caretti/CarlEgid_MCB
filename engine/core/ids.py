"""
Generation of identifiers and timestamps that are uniform across the engine.
"""

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Identifiers accepted from outside: only letters, digits, hyphen and underscore
VALID_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def is_valid_id(value: str | None) -> bool:
    return bool(value) and bool(VALID_ID_PATTERN.match(value))


def safe_child(base: Path, name: str) -> Path:
    """base/name, guaranteeing that the result stays INSIDE base (no '..' or absolute paths)."""
    if not is_valid_id(name):
        raise ValueError(f"Invalid identifier: {name!r}")
    child = (base / name).resolve()
    if not child.is_relative_to(base.resolve()):
        raise ValueError(f"Path outside the allowed folder: {child}")
    return child


def new_id() -> str:
    """Compact unique identifier (32 hexadecimal characters)."""
    return uuid.uuid4().hex


def utc_now_iso() -> str:
    """Current instant in ISO-8601 UTC format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value: Any) -> str:
    """A short stable fingerprint of a JSON-able value (16 hex characters of its SHA-256; moved here from
    engine/agents/runs/turn_trace.py in G:001.0076, C4)."""
    import hashlib
    import json

    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
