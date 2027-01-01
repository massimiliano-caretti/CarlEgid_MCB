"""
Instruction packs by kind of task (like the "Skills" of Claude).

Each pack is a Markdown file with a header:

    ---
    name: presentations
    description: Clear and effective PowerPoint slides
    triggers: slide|presentazion|presentation|pptx|powerpoint
    ---
    (instructions: proven procedure, mistakes to avoid, examples)

Folders: config/instruction_packs/ (built-in, shipped with CarlEgid) and data/instruction_packs/
(added by the user: a pack with the same name replaces the built-in one).

The `triggers` are a case-insensitive regular expression: multilingual user-input data
(words that users type, in Italian, English and any other language). A match inside a path, a file name or a URL
("tests/docker_utils.py", "src/react_helpers.js", "https://react.dev/learn") names a file, not the subject of the
request: it counts only when it names the file's type or the file itself (see _names_file).

An optional `requires: <section>.<key>` ties a pack to a feature setting (e.g. `python.pack`): while that setting is
off the pack is neither listed, matched nor loadable, so the prompts are exactly those of a CarlEgid without it.

An optional `unless` (a regular expression like `triggers`) names the requests that use the pack's words for another
job: "a 3D video" and "a video game" are not made with the video tools. Such a request never adds the pack by itself.

An optional `coding: true` marks a pack that helps to write code. On a coding turn a built-in pack without it is added
only when the request names its file type ("report.docx"): in a request about code, "report", "summary" or "find out"
name functions and behaviour, not a document to write (bench 2026-12-25: the Word procedure on a parsing bug). The
user's own packs always count.

The packs do NOT take up context until they are needed:
  - the prompt contains only the list (name + description, one line each)
  - if the request matches the "triggers" of a pack, the pack is added
    automatically to the context of the turn
  - the model can load others with the load_instructions tool
"""

from __future__ import annotations

import logging
import re
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from engine.core import yaml_fast

logger = logging.getLogger(__name__)

MAX_PACK_CHARS = 4500
HEADER = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.DOTALL)


@dataclass
class InstructionPack:
    name: str
    description: str
    content: str
    triggers: re.Pattern | None = None
    source: str = "built-in"           # "built-in" (shipped with CarlEgid) or "user"
    requires: str = ""                 # "<section>.<key>": the feature setting the pack belongs to ("" = always)
    coding: bool = False               # helps to write code: matched by its words on a coding turn too
    unless: re.Pattern | None = None   # requests that use the triggers' words for another job

    def matches(self, text: str) -> int:
        """Number of matches of the triggers in the text (0 = not relevant), those inside a file reference that do
        not name the file's type or the file itself left out."""
        found = list(self.triggers.finditer(text)) if self.triggers else []
        if found and self.unless is not None and self.unless.search(text):
            return 0
        if not found:
            return 0
        starts, spans = _file_references(text)
        return sum(1 for match in found if not _inside_file_reference(match, starts, spans)) if spans else len(found)

    def matches_coding(self, text: str) -> int:
        """matches() on a coding turn: a built-in pack that is not for code counts only the file types it names."""
        if self.coding or self.source == "user":
            return self.matches(text)
        starts, spans = _file_references(text)
        return sum(1 for match in self.triggers.finditer(text) if _names_file_type(match, starts, spans)) \
            if self.triggers and spans else 0


# The tokens of a text (a path ends at a space, a quote, a bracket, a comma...) and the ones that may be files
_TOKEN = re.compile(r"[^\s'\"`()<>\[\]{},;|*]+")
_URL = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|www\.)", re.IGNORECASE)
_FILE_NAME = re.compile(r"^(?:[\w+-][\w.+-]*\.[A-Za-z][A-Za-z0-9]{0,9}|\.\w[\w.-]*)$")     # name.ext, .dotfile
_EXTENSION = re.compile(r"[A-Za-z][A-Za-z0-9]{0,9}")
_LINE_SUFFIX = re.compile(r"(?::\d+)+$")                                                    # src/app.tsx:12:3
_SENTENCE = re.compile(r"\.[A-Z][a-z]+$")                   # "fammi una presentazione.Grazie": a missing space
_PATH_START = ("/", "./", "../", "~/", ".\\", "..\\", "~\\")
CONFIG_SUFFIXES = ("file", "files", "lists", "rc")      # Dockerfile, Rakefile, CMakeLists.txt, .eslintrc.json


def _file_name_span(token: str) -> tuple[int, int, bool] | None:
    """
    (start, end, URL) of the file name in a token that is a path, a file name or a URL (empty for a folder or a bare
    host), None for a word. One slash between words without an extension ("React/Vue", "and/or", "I/O") is prose.
    """
    core = _LINE_SUFFIX.sub("", token.rstrip(".:!?")).rstrip(".:!?")
    url = _URL.match(core)
    if url:
        slash = core.find("/", url.end())
        if slash < 0:
            return len(core), len(core), True
        end = slash + len(re.split(r"[?#]", core[slash:], maxsplit=1)[0])
        return core.rfind("/", slash, end) + 1, end, True
    if "/" in core or "\\" in core:
        start = max(core.rfind("/"), core.rfind("\\")) + 1
        if (core.startswith(_PATH_START) or "\\" in core or core.count("/") > 1 or start == len(core)
                or _FILE_NAME.match(core[start:])):
            return start, len(core), False
        return None
    return (0, len(core), False) if _FILE_NAME.match(core) and not _SENTENCE.search(core) else None


@lru_cache(maxsize=4)
def _file_references(text: str) -> tuple[tuple[int, ...], tuple[tuple[int, int, int, int, bool], ...]]:
    """(token starts, (token start, token end, name start, name end, URL)) of the file references of the text: one
    pass, shared by the packs matched on the same request."""
    spans = []
    for token in _TOKEN.finditer(text):
        word = token.group()
        if "." in word or "/" in word or "\\" in word:
            name = _file_name_span(word)
            if name is not None:
                spans.append((token.start(), token.end(), token.start() + name[0], token.start() + name[1], name[2]))
    return tuple(span[0] for span in spans), tuple(spans)


def _names_file_type(match: re.Match, starts: tuple[int, ...], spans: tuple) -> bool:
    """The match reaches into the extension of a file name ("report.docx"); "report" in report.rs names source code."""
    index = bisect_right(starts, match.start()) - 1
    if match.start() == match.end() or index < 0 or match.end() > spans[index][3]:
        return False
    dot = match.string.rfind(".", spans[index][2], spans[index][3])
    return dot >= 0 and match.end() > dot + 1


def _inside_file_reference(match: re.Match, starts: tuple[int, ...], spans: tuple) -> bool:
    """The match lies in a file reference and does not name the file (a folder, a URL host, part of a name)."""
    start, end = match.span()
    if start == end or "/" in match.group() or "\\" in match.group():     # a trigger written for paths counts
        return False
    index = bisect_right(starts, start) - 1
    if index < 0 or end > spans[index][1]:
        return False                                  # typed as words (or across a space: words around a path)
    _, _, name_start, name_end, url = spans[index]
    if start < name_start or end > name_end:
        return True
    name = match.string[name_start:name_end]
    return not _names_file(name, start - name_start, end - name_start, url)


def _names_file(name: str, start: int, end: int, url: bool = False) -> bool:
    """
    name[start:end] names the file's type or the file itself: it reaches into the extension (".csv", "report.docx",
    "package.json", "App.csproj"), it is whole dot-separated parts of the name ("pyproject.toml", "vite.config.ts",
    "Vue.js"), or a tool's word with a configuration suffix ("Dockerfile", "CMakeLists.txt", ".eslintrc.json").
    Part of a name ("docker" in docker_utils.py, "react" in react_helpers.js) is not; in a URL only the extension
    counts ("github.com/facebook/react" is a link, "example.com/files/report.docx" a document).
    """
    dot = name.rfind(".")
    stem_end = dot if dot > 0 and _EXTENSION.fullmatch(name[dot + 1:]) else len(name)
    if end > stem_end:
        return True
    if url or (start > 0 and name[start - 1] != "."):
        return False
    part_end = name.find(".", end, stem_end)
    rest = name[end:part_end if part_end >= 0 else stem_end]
    return rest == "" or rest.lower() in CONFIG_SUFFIXES


def parse_pack(path: Path, source: str) -> InstructionPack | None:
    try:
        # Windows line endings and a BOM are normal in user packs; a non-UTF-8 file is decoded leniently
        text = path.read_bytes().decode("utf-8", errors="replace").lstrip("\ufeff").replace("\r\n", "\n")
        match = HEADER.match(text)
        if not match:
            logger.warning("Instruction pack without a --- header ignored: %s", path.name)
            return None
        meta = yaml_fast.safe_load(match.group(1)) or {}
        if not isinstance(meta, dict):
            logger.warning("Invalid instruction pack (%s): the header is not a mapping", path.name)
            return None
        name = str(meta.get("name") or path.stem).strip()
        triggers = re.compile(str(meta["triggers"]), re.IGNORECASE) if meta.get("triggers") else None
        return InstructionPack(name, str(meta.get("description", "")).strip(), match.group(2).strip()[:MAX_PACK_CHARS], triggers, source,
                               str(meta.get("requires") or "").strip(), meta.get("coding") is True,
                               re.compile(str(meta["unless"]), re.IGNORECASE) if meta.get("unless") else None)
    except Exception as exc:                 # one bad pack never breaks the turns: it is skipped
        logger.warning("Invalid instruction pack (%s): %s", path.name, exc)
        return None


class InstructionPackLibrary:
    def __init__(self, builtin_dir: Path, user_dir: Path, settings: Callable[[], Any] | None = None):
        self._dirs = [(builtin_dir, "built-in"), (user_dir, "user")]
        self._packs: dict[str, InstructionPack] = {}
        self._stamp: tuple = ()
        self._settings = settings              # () -> the settings, for the packs with `requires` (None: all on)

    def _active(self, pack: InstructionPack) -> bool:
        """The pack's feature setting is on (a pack without `requires`, or no settings at hand: always)."""
        if not pack.requires or self._settings is None:
            return True
        section, _, key = pack.requires.partition(".")
        try:
            return bool(getattr(getattr(self._settings(), section, None), key, True))
        except Exception:                    # unreadable settings: the default of the feature (on)
            return True

    def _visible(self) -> dict[str, InstructionPack]:
        return {name: pack for name, pack in self._load().items() if self._active(pack)}

    def _load(self) -> dict[str, InstructionPack]:
        """Reads the files again only if they have changed (modification time)."""
        files = [(path, source) for folder, source in self._dirs if folder.is_dir() for path in sorted(folder.glob("*.md"))]
        stamp = tuple((str(path), _mtime(path)) for path, _ in files)
        if stamp != self._stamp:
            packs = {}
            for path, source in files:
                pack = parse_pack(path, source)
                if pack:
                    packs[pack.name] = pack          # the user's packs (loaded later) replace the built-in ones
            self._packs, self._stamp = packs, stamp
        return self._packs

    def list(self) -> list[InstructionPack]:
        return sorted(self._visible().values(), key=lambda pack: pack.name)

    def get(self, name: str) -> InstructionPack | None:
        return self._visible().get((name or "").strip())

    def match(self, request_text: str, limit: int = 1, coding: bool = False) -> list[InstructionPack]:
        """Packs relevant to the request (by number of matches of the triggers); `coding`: see matches_coding."""
        scored = [(pack.matches_coding(request_text) if coding else pack.matches(request_text), pack) for pack in self._visible().values()]
        return [pack for score, pack in sorted(scored, key=lambda item: -item[0]) if score > 0][:limit]

    def index_text(self) -> str:
        """Compact list for the system prompt."""
        packs = self.list()
        if not packs:
            return ""
        lines = "\n".join(f"- {pack.name}: {pack.description}" for pack in packs)
        return ("## Specialised instructions (load_instructions)\nProven procedures for kinds of work: before starting one "
                f"of these jobs load the right one with load_instructions(name).\n{lines}")


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:                          # removed meanwhile: parse_pack skips it
        return -1.0


def pack_section(pack: InstructionPack) -> str:
    return f"## Specialised instructions for this job: {pack.name}\n{pack.content}"
