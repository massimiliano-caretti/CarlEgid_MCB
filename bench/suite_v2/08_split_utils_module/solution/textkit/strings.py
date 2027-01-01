"""Text helpers."""

from __future__ import annotations

import re
import unicodedata


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")


def truncate(text: str, length: int, suffix: str = "…") -> str:
    if len(text) <= length:
        return text
    cut = text[: max(0, length - len(suffix))].rstrip()
    space = cut.rfind(" ")
    if space > length // 2:
        cut = cut[:space]
    return cut + suffix
