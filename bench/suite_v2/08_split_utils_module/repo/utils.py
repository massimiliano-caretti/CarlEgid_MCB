"""Assorted helpers."""

from __future__ import annotations

import re
import unicodedata
from itertools import islice
from typing import Iterable, Iterator, TypeVar

T = TypeVar("T")

_TRUE = {"1", "true", "yes", "on", "si", "sì"}
_FALSE = {"0", "false", "no", "off", ""}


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


def parse_bool(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    text = (value or "").strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"not a boolean: {value!r}")


def chunked(items: Iterable[T], size: int) -> Iterator[list[T]]:
    if size < 1:
        raise ValueError("size must be at least 1")
    iterator = iter(items)
    while chunk := list(islice(iterator, size)):
        yield chunk
