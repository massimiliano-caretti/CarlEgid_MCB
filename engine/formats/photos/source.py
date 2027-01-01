"""
Read-only access to a photo file: memory-mapped (a 100 MB RAW or a multi-GB PSB is never copied into memory), with
the size limit checked first. Slicing the mapping returns bytes, like a bytes object.
"""

from __future__ import annotations

import mmap
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from engine.formats.photos import PhotoError


@contextmanager
def mapped(path: Path, max_bytes: int) -> Iterator[bytes]:
    path = Path(path)
    size = path.stat().st_size
    if size > max_bytes:
        raise PhotoError(f"file too large: {size // (1024 * 1024)} MB (limit {max_bytes // (1024 * 1024)} MB)")
    if size == 0:
        raise PhotoError("empty file")
    with path.open("rb") as handle:
        view = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            yield view                                      # type: ignore[misc]   (mmap slices like bytes)
        finally:
            view.close()
