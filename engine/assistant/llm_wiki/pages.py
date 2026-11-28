"""
The file format of the wiki: a markdown file with a YAML header (the page's or the source's record), the names of
pages (slugs) and the [[links]] between them. Pure functions: text in, text out, no file access.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

import yaml

try:                                                  # the C loader when PyYAML has it (5-10x faster on 2000 pages)
    _LOADER = yaml.CSafeLoader
except AttributeError:                                # pragma: no cover - depends on the PyYAML build
    _LOADER = yaml.SafeLoader

KINDS = ("summary", "concept", "entity", "answer", "overview", "note")
HEADER = "---\n"
LINK = re.compile(r"\[\[([^\[\]|#\n]{1,120})(?:#[^\[\]|\n]*)?(?:\|[^\[\]\n]*)?\]\]")
SLUG_CHARS = re.compile(r"[^a-z0-9]+")
MAX_SLUG = 80

# --------------------------------------------------------------------------- #
# Names
# --------------------------------------------------------------------------- #


def slug_of(title: str) -> str:
    """The file name of a title: lower case ASCII words joined by "-" ("Città di Roma" -> "citta-di-roma")."""
    plain = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode("ascii").lower()
    return SLUG_CHARS.sub("-", plain).strip("-")[:MAX_SLUG].strip("-")


def links_of(body: str) -> list[str]:
    """The slugs the body links to with [[Title]], [[Title|text]] or [[Title#part]], in order, once each."""
    return list(dict.fromkeys(slug for slug in (slug_of(match) for match in LINK.findall(body or "")) if slug))


def digest(text: str) -> str:
    """The content hash recorded as provenance (sha256 of the UTF-8 text, the first 16 hex digits)."""
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# The record of a page or a source
# --------------------------------------------------------------------------- #

@dataclass
class Record:
    """A file of the wiki: its header fields and its markdown body."""
    slug: str
    meta: dict = field(default_factory=dict)
    body: str = ""

    @property
    def title(self) -> str:
        return str(self.meta.get("title") or self.slug)

    @property
    def links(self) -> list[str]:
        return links_of(self.body)


def render(meta: dict, body: str) -> str:
    """The file text: the YAML header between --- lines, then the body (ending with one newline)."""
    head = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)
    return f"{HEADER}{head}{HEADER}\n{body.strip()}\n"


def parse(slug: str, text: str) -> Record:
    """A file read back; a file without a header (written by hand) is a body with no record fields."""
    if text.startswith(HEADER):
        end = text.find("\n---\n", len(HEADER) - 1)
        if end != -1:
            try:
                meta = yaml.load(text[len(HEADER):end + 1], Loader=_LOADER) or {}
            except yaml.YAMLError:
                meta = {}
            if isinstance(meta, dict):
                return Record(slug, meta, text[end + 5:].strip())
    return Record(slug, {}, text.strip())


def first_line(body: str, limit: int = 140) -> str:
    """The one-line summary of the catalogue: the first line of prose (not a heading, a list mark or a table)."""
    for line in (body or "").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "|", "---", "```")):
            line = line.lstrip("-*> ").strip()
            return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"
    return ""
