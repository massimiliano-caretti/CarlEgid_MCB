"""URL slugs for article titles."""

from __future__ import annotations

import re
import unicodedata

_SEPARATORS = re.compile(r"[^a-z0-9]+")
# Letters that Unicode decomposition does not turn into ASCII
_SPECIAL = str.maketrans({"æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "ß": "ss", "œ": "oe", "Œ": "oe",
                          "ł": "l", "Ł": "l", "đ": "d", "Đ": "d", "þ": "th", "Þ": "th"})


def _ascii(text: str) -> str:
    text = text.translate(_SPECIAL)
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def slugify(title: str, separator: str = "-", max_length: int = 60) -> str:
    slug = _SEPARATORS.sub(separator, _ascii(title).lower()).strip(separator)
    if len(slug) > max_length:
        slug = slug[:max_length].rsplit(separator, 1)[0] or slug[:max_length]
    return slug


def unique_slug(title: str, existing: set[str]) -> str:
    base = slugify(title)
    candidate, n = base, 2
    while candidate in existing:
        candidate = f"{base}-{n}"
        n += 1
    return candidate
