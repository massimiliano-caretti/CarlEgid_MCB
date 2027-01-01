"""
The contract between the artifact core and a kind (docs/ARTIFACTS.md §5).

A kind is pure: it reads the artifact's source files and returns the files of a version, with no store, no network
and no engine services.

  Source        {path: text or bytes}: what the assistant (or the page) gave, e.g. {"index.md": "# Hi"}
  Kind          name, entry (the source file that must be there), render, validate, exports, blank (title -> the
                source files of an empty artifact of the kind, or None: blanks.py has the small kinds' ones),
                capabilities (the runtime capabilities an artifact of the kind always declares: voice -> speech)
  render        render(source, title="") -> {path: bytes}: index.html plus the source files kept as they were
  validate      validate(source) -> [problem, ...]: empty when render can run
  Export        one export format: run(source, title) -> ExportResult, missing() -> None or why it cannot run
  ExportResult  ok, filename, media_type, content (bytes) or message (what is missing and how to get it)
  asset(name)   a fixed template file (assets/*.js, *.css) that the kinds inline into their pages
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

Source = Mapping[str, "str | bytes"]
Files = dict[str, bytes]

MAX_SOURCE_BYTES = 16 * 1024 * 1024          # the per-page limit of the core (docs/ARTIFACTS.md §1)
ASSETS = Path(__file__).with_name("assets")   # the kinds' fixed CSS / JS, inlined into every page they render


@dataclass(frozen=True)
class ExportResult:
    ok: bool
    filename: str = ""
    media_type: str = ""
    content: bytes = b""
    message: str = ""


@dataclass(frozen=True)
class Export:
    extension: str
    media_type: str
    run: Callable[[Source, str], ExportResult]
    missing: Callable[[], str | None] = field(default=lambda: None)


@dataclass(frozen=True)
class Kind:
    name: str
    entry: str
    render: Callable[..., Files]
    validate: Callable[[Source], list[str]]
    exports: Mapping[str, Export]
    description: str = ""
    blank: Callable[[str], dict[str, str]] | None = None
    capabilities: Mapping[str, object] = field(default_factory=dict)   # declared on create (voice: speech)
    # the capabilities its source needs (dashboard: the connectors its sources name), merged on create and publish
    needs: Callable[[Source], Mapping[str, object]] | None = None


def text_of(source: Source, path: str) -> str:
    """A source file as text ("" when absent); bytes are decoded as UTF-8, bad bytes replaced."""
    value = source.get(path)
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)


def kept_sources(source: Source) -> Files:
    """The source files as bytes, kept in the version next to the rendered page (index.html is the kind's own)."""
    return {path: value if isinstance(value, bytes) else str(value).encode("utf-8")
            for path, value in source.items() if path != "index.html"}


def size_problems(source: Source) -> list[str]:
    return [f"{path}: over {MAX_SOURCE_BYTES // (1024 * 1024)} MB" for path, value in source.items()
            if len(value if isinstance(value, bytes) else str(value).encode("utf-8")) > MAX_SOURCE_BYTES]


def json_problems(text: str, path: str) -> tuple[object, list[str]]:
    try:
        return json.loads(text), []
    except ValueError as error:
        return None, [f"{path}: not valid JSON ({error})"]


def slug(text: str, fallback: str = "artifact") -> str:
    """A file-name stem from a title."""
    return re.sub(r"[^\w\-]+", "_", text, flags=re.UNICODE).strip("_")[:80] or fallback


def text_export(extension: str, media_type: str, builder: Callable[[Source, str], bytes]) -> Export:
    """An export that needs no outside tool (the source as it is, or the rendered page)."""
    def run(source: Source, title: str) -> ExportResult:
        return ExportResult(True, f"{slug(title)}.{extension}", media_type, builder(source, title))
    return Export(extension, media_type, run)


@cache
def asset(name: str) -> str:
    """A fixed template file of the kinds (assets/<name>)."""
    return (ASSETS / name).read_text(encoding="utf-8")
