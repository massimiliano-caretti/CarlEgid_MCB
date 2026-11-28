"""
The tool selector's embeddings of the tool descriptions on disk (engine/agents/tool_choice/tool_selector/): one
.npz file keyed by hash of (model, text), so they are computed once per change and not at every start.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


def load(path: Path | None) -> dict[str, np.ndarray]:
    """The persisted embeddings ({} without a path, a file or a readable file: they are rebuilt)."""
    if not path or not path.exists():
        return {}
    try:
        with np.load(path) as data:
            return {key: data[key] for key in data.files}
    except Exception as exc:
        logger.info("Tool embedding cache not readable, it will be rebuilt: %s", exc)
        return {}


def save(path: Path | None, entries: dict[str, np.ndarray]) -> None:
    """Writes the embeddings atomically (a temporary file renamed over the old one); nothing without a path."""
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.stem + ".tmp.npz")
        np.savez(temporary, **entries)
        temporary.replace(path)
    except Exception as exc:
        logger.info("Tool embedding cache not saved: %s", exc)
