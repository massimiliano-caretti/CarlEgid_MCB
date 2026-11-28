"""The ripple data (changes, items, report), the repository view and the limits."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.core.i18n import localization_fields


logger = logging.getLogger("engine.coding.analysis.ripple")

TESTS, DOCS, I18N, CONFIG, CHANGELOG, SCHEMA, DEPENDENCIES = (
    "tests", "docs", "i18n", "config", "changelog", "schema", "dependencies")
KINDS = (DEPENDENCIES, I18N, TESTS, DOCS, CONFIG, SCHEMA, CHANGELOG)     # order of the report

MAX_FILES = 4000                 # files listed in the repository at most
MAX_FILE_BYTES = 400_000         # larger files are not read
MAX_ITEMS_PER_KIND = 6
MAX_AMBIGUOUS = 8                # ambiguous mentions given to the judge at most
IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", ".tox", "dist", "build", ".next", ".cache", "target", ".idea", ".vscode", "site-packages",
    ".carlegid", "coverage", "htmlcov",
}
TEXT_SUFFIXES = {
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".d.ts", ".vue", ".svelte", ".md", ".rst", ".txt",
    ".adoc", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".po", ".pot", ".html", ".lock",
}
CODE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte"}
DOC_SUFFIXES = {".md", ".rst", ".txt", ".adoc"}
CONFIG_SUFFIXES = {".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".json", ".env"}
CHANGELOG_NAMES = re.compile(r"^(changelog|changes|history|news|release[-_]?notes)(\.(md|rst|txt|adoc))?$", re.IGNORECASE)
LOCALE_DIRS = {"locales", "locale", "i18n", "lang", "langs", "languages", "translations", "messages", "l10n"}
LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}([-_][A-Za-z]{2,4})?$")
EXAMPLE_NAME = re.compile(r"(example|sample|template|dist|default)", re.IGNORECASE)
WORD = r"(?<![\w-]){}(?![\w-])"

Judge = Callable[[str], Awaitable[str]]


@dataclass
class FileChange:
    path: str                 # relative to the root, with "/"
    before: str | None        # None: created in the turn
    after: str | None         # None: deleted in the turn


@dataclass
class RippleItem:
    kind: str
    subject: str
    text: str                              # msg() text (translatable in the card)
    files: list[str] = field(default_factory=list)
    blocking: bool = False

    def to_dict(self, sent: bool = False) -> dict:
        return {"kind": self.kind, "subject": self.subject, "files": list(self.files[:4]), "blocking": self.blocking,
                "sent_to_agent": sent, "text": str(self.text), **localization_fields(self.text)}

    def as_line(self) -> str:
        where = f" [{', '.join(self.files[:3])}]" if self.files else ""
        return f"{'(required) ' if self.blocking else ''}{self.text}{where}"


@dataclass
class RippleReport:
    items: list[RippleItem] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)       # kinds that were applicable to the project

    @property
    def blocking(self) -> list[RippleItem]:
        return [item for item in self.items if item.blocking]

    def note_lines(self) -> list[str]:
        return [item.as_line() for item in self.items]

    def rows(self, sent: bool = False) -> list[dict]:
        return [item.to_dict(sent) for item in self.items]


# --------------------------------------------------------------------------- #
# Repository view (bounded, lazy)
# --------------------------------------------------------------------------- #

class Repo:
    def __init__(self, root: Path, changes: list[FileChange]):
        self.root = root
        self.changes = {c.path: c for c in changes}
        self._files: list[str] | None = None
        self._texts: dict[str, str | None] = {}

    @property
    def files(self) -> list[str]:
        if self._files is None:
            found: list[str] = []
            try:
                for path in self._walk(self.root):
                    found.append(path)
                    if len(found) >= MAX_FILES:
                        break
            except OSError as exc:
                logger.info("Ripple: repository not listed: %s", exc)
            for rel, change in self.changes.items():         # created files are always known; deleted ones are not
                if change.after is not None and rel not in found:
                    found.append(rel)
                if change.after is None and rel in found:
                    found.remove(rel)
            self._files = found
        return self._files

    def _walk(self, folder: Path):
        try:
            entries = sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name))
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                if entry.is_symlink():                      # a link to an ancestor would walk the tree again and again
                    continue
                if entry.name in IGNORED_DIRS or (entry.name.startswith(".") and entry.name not in (".github",)):
                    continue
                yield from self._walk(entry)
            elif entry.is_file() and (_suffix(entry.name) in TEXT_SUFFIXES or entry.name.startswith(".env")
                                      or CHANGELOG_NAMES.match(entry.name) or entry.name in ("Pipfile",)):
                yield entry.relative_to(self.root).as_posix()

    def text(self, rel: str) -> str | None:
        if rel in self.changes:
            return self.changes[rel].after
        if rel not in self._texts:
            path = self.root / rel
            try:
                self._texts[rel] = path.read_text(encoding="utf-8", errors="replace") if path.stat().st_size <= MAX_FILE_BYTES else None
            except OSError:
                self._texts[rel] = None
        return self._texts[rel]

    def changed(self, rel: str) -> bool:
        change = self.changes.get(rel)
        return bool(change) and change.before != change.after

    def exists(self, rel: str) -> bool:
        return rel in self.files or (self.root / rel).exists()


def _suffix(name: str) -> str:
    if name.endswith(".d.ts"):
        return ".d.ts"
    return Path(name).suffix.lower()


def is_test_path(rel: str) -> bool:
    parts = rel.lower().split("/")
    name = parts[-1]
    return (any(p in ("tests", "test", "__tests__", "spec", "specs") for p in parts[:-1])
            or name.startswith("test_") or re.search(r"(_test\.py|_test\.go|\.(test|spec)\.[jt]sx?)$", name) is not None
            or name == "conftest.py")


def is_doc_path(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if _suffix(name) not in DOC_SUFFIXES or CHANGELOG_NAMES.match(name) or is_test_path(rel):
        return False
    if name.lower() in ("requirements.txt",) or name.lower().startswith("requirements"):
        return False
    return name.upper().startswith("README") or any(p.lower() in ("docs", "doc", "documentation", "wiki") for p in parts[:-1])


def _mentions(text: str, name: str) -> bool:
    return re.search(WORD.format(re.escape(name)), text) is not None
