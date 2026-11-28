"""
Data of the API cards (engine/coding/assist/api_cards.py): limits, ApiName, ApiInfo, ApiCache, shared helpers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_BUDGET_CHARS = 900
DEFAULT_TIMEOUT_S = 8.0
MAX_NAMES = 30                      # names resolved per edit
MAX_GO_NAMES = 6                    # `go doc` runs one process per name
MAX_LINE_CHARS = 260
MAX_SIGNATURE_CHARS = 170
MAX_DOC_CHARS = 90
MAX_LISTED_MEMBERS = 10
MAX_DTS_FILES = 25                  # declaration files followed from a package's entry
MAX_DTS_BYTES = 3_000_000
MAX_VERSION_ITEMS = 10
HEADER = "[API card: installed signatures of the names this edit uses]"
GO_SUFFIXES = {".go"}
PY_SUFFIXES = {".py", ".pyw"}


@dataclass
class ApiName:
    """An external name used by the edited code."""
    language: str                   # "python" | "js" | "go"
    name: str                       # dotted: "pandas.DataFrame.merge", "lodash.debounce", "net/http.Get"
    package: str                    # top-level module / npm package / Go import path
    stdlib: bool = False
    soft: bool = False              # reached through a call (X(...).attr): its type is a guess
    module: str = ""                # JS: the import specifier ("lodash/debounce"); name = module + "." + members
    lines: set[int] = field(default_factory=set)
    keywords: set[str] = field(default_factory=set)     # Python: keyword arguments passed in the calls


@dataclass
class ApiInfo:
    """What the installed library says about a name."""
    name: str
    language: str
    status: str                     # ok | missing | no-module | import-error | not-installed | no-types | unknown
    package: str = ""
    kind: str = ""
    signature: str = ""
    doc: str = ""
    version: str = ""
    stdlib: bool = False
    callable: bool = False
    params: list[str] | None = None                 # Python: names accepted as keywords (None = unknown)
    var_keyword: bool = False                       # Python: the signature has **kwargs
    bad_keywords: list[str] = field(default_factory=list)   # keywords of THIS edit the signature does not accept
    members: list[str] = field(default_factory=list)
    similar: list[str] = field(default_factory=list)
    parent: str = ""
    missing: str = ""
    error: str = ""


class ApiCache:
    """Resolved names keyed by (interpreter or root, name) + the names already shown in this turn."""

    def __init__(self) -> None:
        self.results: dict[tuple[str, str], ApiInfo] = {}
        self.shown: set[tuple[str, str]] = set()
        self.versions: dict[tuple[str, str], str] = {}

    def new_turn(self) -> None:
        """A new turn: names may be shown again (resolved results are kept)."""
        self.shown.clear()

    def clear(self) -> None:
        """Forget everything (e.g. after a package was installed or upgraded)."""
        self.results.clear()
        self.shown.clear()
        self.versions.clear()


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
