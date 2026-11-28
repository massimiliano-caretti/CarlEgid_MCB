"""
Manuscripts read as chapters: writing-software projects and ordinary documents.

  Scrivener   a project folder "<name>.scriv" (or its .scrivx file): the binder XML (.scrivx) gives the order and the
              titles; only the Draft / Manuscript folder is read (research and trash are not the book); each top-level
              item of the draft is a chapter (a folder's nested texts are joined into it). Texts: Scrivener 3
              Files/Data/<UUID>/content.rtf, Scrivener 2 Files/Docs/<ID>.rtf, converted with the RTF reader of the
              knowledge loaders. Read only: CarlEgid never writes into a Scrivener project.
  Manuskript  a ".msk" file: a zip of the project, or (the "unzipped" save mode) a marker file next to a folder of
              the same name. outline/ holds one folder per part / chapter and one file per scene, ordered by the
              number before the first "-"; each file starts with "key: value" lines (title, ...) and a blank line.
              characters/*.txt give the character names (the "Name:" line).
  novelWriter a project folder with nwProject.nwx (or that file): the items of the NOVEL root in tree order (parent /
              order, attributes of novelWriter 2 or child elements of 1.x), texts in content/<handle>.nwd; comments
              ("%"), meta lines ("@", "%%~") dropped; chapters split at "## " headings (the novelWriter chapter level),
              else one per document.
  Documents   Markdown / plain text / Fountain read directly; DOCX, ODT, RTF, EPUB, PDF... through the knowledge
              loaders (engine/knowledge/loaders/documents/); chapters split at headings ("# " / "## ") or at lines
              such as "Chapter 3", "Capitolo III", "Prologue", "Epilogo", "Part One".

Bounded: at most MAX_FILES project files and MAX_CHARS characters read; XML through format_safety (no entities), zips
through SafeZip (archive limits).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.common.safety import SafeZip, UnsafeDocument, safe_xml
from engine.formats.common.budget import check_size

MAX_FILES = 5000
MAX_CHARS = 20 * 1024 * 1024
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text", ".fountain", ".tex"}
# a numbered keyword needs its number ("Parte di lui voleva restare." is prose) and a bare roman numeral is upper
# case ("Vivi." is a word) (review 2026-10-29)
NUMBER_WORDS = (r"(?i:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|first|second|third|fourth|fifth|"
                r"sixth|seventh|eighth|ninth|tenth|uno|due|tre|quattro|cinque|sei|sette|otto|nove|dieci|undici|"
                r"dodici|prim[oa]|second[oa]|terz[oa]|quart[oa]|quint[oa]|sest[oa]|settim[oa]|ottav[oa]|non[oa]|"
                r"decim[oa])")
CHAPTER_LINE = re.compile(
    r"^\s*(?:#{1,2}\s+.+|(?i:chapter|capitolo|cap\.|part|parte|book|libro)\s*(?:\d+|[IVXLC]{1,7}|"
    + NUMBER_WORDS + r")\b[^\n]{0,80}|(?i:prologue|prologo|epilogue|epilogo|interlude|interludio)\b[^\n]{0,80}"
    r"|[IVXLC]{1,7}\.?)\s*$", re.MULTILINE)

NW_CHAPTER = re.compile(r"^##\s+.+$", re.MULTILINE)


class ManuscriptError(ValueError):
    """Not a manuscript that can be read (unknown project layout, damaged XML...)."""


@dataclass
class Chapter:
    title: str
    text: str


@dataclass
class Manuscript:
    title: str
    format: str
    chapters: list[Chapter]
    characters: list[str] = field(default_factory=list)       # names from the project's character sheets
    notes: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(chapter.text for chapter in self.chapters)


class _Budget:
    def __init__(self):
        self.files = 0
        self.chars = 0

    def take(self, text: str) -> str:
        self.files += 1
        if self.files > MAX_FILES:
            raise UnsafeDocument(f"more than {MAX_FILES} files in the project")
        self.chars += len(text)
        if self.chars > MAX_CHARS:
            raise UnsafeDocument(f"more than {MAX_CHARS:,} characters in the project")
        return text


def _read(path: Path, budget: _Budget) -> str:
    try:
        return budget.take(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# Chapters from plain text
# --------------------------------------------------------------------------- #

def split_chapters(text: str, default_title: str = "Text", pattern: re.Pattern = CHAPTER_LINE) -> list[Chapter]:
    """Chapters at heading / "Chapter N" lines; the text before the first one is kept as its own part."""
    marks = list(pattern.finditer(text))
    if not marks:
        return [Chapter(default_title, text.strip())] if text.strip() else []
    chapters = []
    head = text[:marks[0].start()].strip()
    if head:
        chapters.append(Chapter("(before the first chapter)", head))
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        title = mark.group(0).strip().lstrip("#").strip()
        chapters.append(Chapter(title, text[mark.end():end].strip()))
    return chapters


# --------------------------------------------------------------------------- #
# Scrivener
# --------------------------------------------------------------------------- #

def _scrivener_root(path: Path) -> tuple[Path, Path]:
    if path.is_file() and path.suffix.lower() == ".scrivx":
        return path.parent, path
    if path.is_dir():
        found = sorted(path.glob("*.scrivx"))
        if found:
            return path, found[0]
    raise ManuscriptError(f"{path.name}: no .scrivx binder file (is it a Scrivener project folder?)")


def _child(element, name: str):
    return next((child for child in element if child.tag.split("}")[-1] == name), None)


def _children(element, name: str) -> list:
    return [child for child in element if child.tag.split("}")[-1] == name]


def load_scrivener(path: Path) -> Manuscript:
    from engine.knowledge.loaders.documents import rtf_text

    root, binder_file = _scrivener_root(path)
    budget = _Budget()
    xml = safe_xml(budget.take(binder_file.read_text(encoding="utf-8", errors="replace")))
    binder = _child(xml, "Binder")
    if binder is None:
        raise ManuscriptError("the .scrivx file has no Binder")
    draft = next((item for item in _children(binder, "BinderItem")
                  if item.get("Type") in ("DraftFolder", "Draft")), None)
    if draft is None:
        raise ManuscriptError("no Draft / Manuscript folder in the binder")

    def text_of(item) -> str:
        key = item.get("UUID") or item.get("ID") or ""
        for candidate in (root / "Files" / "Data" / key / "content.rtf", root / "Files" / "Docs" / f"{key}.rtf"):
            if key and candidate.is_file():
                return rtf_text(_read(candidate, budget))
        return ""

    def walk(item) -> list[str]:
        pieces = [text_of(item)]
        children = _child(item, "Children")
        for child in _children(children, "BinderItem") if children is not None else []:
            pieces += walk(child)
        return [piece for piece in pieces if piece.strip()]

    chapters = []
    children = _child(draft, "Children")
    for item in _children(children, "BinderItem") if children is not None else []:
        title_element = _child(item, "Title")
        title = (title_element.text or "").strip() if title_element is not None else "Untitled"
        chapters.append(Chapter(title or "Untitled", "\n\n".join(walk(item))))
    return Manuscript(root.stem, "Scrivener", chapters)


# --------------------------------------------------------------------------- #
# Manuskript
# --------------------------------------------------------------------------- #

def _order(name: str) -> tuple[int, str]:
    number = name.split("-", 1)[0]
    return (int(number), name) if number.isdigit() else (10**9, name)


def _manuskript_item(text: str) -> tuple[dict[str, str], str]:
    head, _sep, body = text.partition("\n\n")
    meta = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if colon and key.strip():
            meta[key.strip().lower()] = value.strip()
    if not meta:                                    # no header block: all text
        return {}, text
    return meta, body


def load_manuskript(path: Path) -> Manuscript:
    budget = _Budget()
    files: dict[str, str] = {}
    if path.is_file() and path.stat().st_size and path.read_bytes()[:2] == b"PK":
        with SafeZip(path) as archive:
            for name in archive.namelist():
                if not name.endswith("/"):
                    files[name] = budget.take(archive.read(name).decode("utf-8", errors="replace"))
    else:
        folder = path.with_suffix("") if path.is_file() else path
        if not folder.is_dir():
            raise ManuscriptError(f"{path.name}: neither a zipped Manuskript project nor a project folder next to it")
        for item in sorted(folder.rglob("*")):
            if item.is_file() and not item.is_symlink():
                files[item.relative_to(folder).as_posix()] = _read(item, budget)
    outline = sorted((name for name in files if name.startswith("outline/")),
                     key=lambda name: [_order(part) for part in name.split("/")[1:]])
    chapters: dict[str, Chapter] = {}
    for name in outline:
        parts = name.split("/")[1:]
        if parts[-1] == "folder.txt":
            meta, _body = _manuskript_item(files[name])
            key = parts[0]
            chapters.setdefault(key, Chapter(meta.get("title") or key.split("-", 1)[-1], ""))
            if len(parts) == 2:
                chapters[key].title = meta.get("title") or chapters[key].title
            continue
        meta, body = _manuskript_item(files[name])
        key = parts[0]
        title = meta.get("title") or Path(parts[-1]).stem.split("-", 1)[-1]
        chapter = chapters.setdefault(key, Chapter(title, ""))
        chapter.text = (chapter.text + "\n\n" + body.strip()).strip()
    characters = []
    for name in sorted(n for n in files if n.startswith("characters/")):
        meta, _body = _manuskript_item(files[name])
        if meta.get("name"):
            characters.append(meta["name"])
    title = path.stem
    infos = files.get("infos.txt", "")
    match = re.search(r"^Title:\s*(.+)$", infos, re.MULTILINE | re.IGNORECASE)
    if match:
        title = match.group(1).strip()
    return Manuscript(title, "Manuskript", list(chapters.values()), characters)


# --------------------------------------------------------------------------- #
# novelWriter
# --------------------------------------------------------------------------- #

def _field(item, name: str) -> str:
    value = item.get(name)
    if value is None:
        element = _child(item, name)
        value = element.text if element is not None else ""
    return (value or "").strip()


def _nwd_text(text: str) -> str:
    lines = [line for line in text.splitlines() if not line.startswith(("%", "@"))]
    return "\n".join(lines).strip()


def load_novelwriter(path: Path) -> Manuscript:
    root = path.parent if path.is_file() else path
    project_file = root / "nwProject.nwx"
    if not project_file.is_file():
        raise ManuscriptError(f"{path.name}: no nwProject.nwx (is it a novelWriter project?)")
    budget = _Budget()
    xml = safe_xml(budget.take(project_file.read_text(encoding="utf-8", errors="replace")))
    project = _child(xml, "project")
    title_element = _child(project, "name") if project is not None else None
    title = (title_element.text or "").strip() if title_element is not None and title_element.text else root.name
    items = [item for item in xml.iter() if item.tag.split("}")[-1] == "item"]
    by_parent: dict[str, list] = {}
    novel_roots = []
    for item in items:
        parent = _field(item, "parent")
        if _field(item, "type").upper() == "ROOT" or parent in ("", "None"):
            if _field(item, "class").upper() == "NOVEL":
                novel_roots.append(item.get("handle"))
            continue
        by_parent.setdefault(parent, []).append(item)
    for children in by_parent.values():
        children.sort(key=lambda item: int(_field(item, "order") or 0) if _field(item, "order").isdigit() else 0)

    documents: list[tuple[str, str]] = []

    def walk(handle: str) -> None:
        for item in by_parent.get(handle, []):
            name = _child(item, "name")
            label = (name.text or "").strip() if name is not None else ""
            if _field(item, "type").upper() == "FILE":
                text_file = root / "content" / f"{item.get('handle')}.nwd"
                if text_file.is_file():
                    documents.append((label, _nwd_text(_read(text_file, budget))))
            walk(item.get("handle"))

    for handle in novel_roots:
        walk(handle)
    whole = "\n\n".join(text for _label, text in documents)
    if NW_CHAPTER.search(whole):
        chapters = split_chapters(whole, pattern=NW_CHAPTER)
    else:
        chapters = [Chapter(label or "Untitled", text) for label, text in documents if text]
    return Manuscript(title, "novelWriter", chapters)


# --------------------------------------------------------------------------- #
# Any manuscript
# --------------------------------------------------------------------------- #

def detect_format(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".scriv", ".scrivx") or (path.is_dir() and any(path.glob("*.scrivx"))):
        return "scrivener"
    if suffix == ".msk":
        return "manuskript"
    if path.name == "nwProject.nwx" or (path.is_dir() and (path / "nwProject.nwx").is_file()):
        return "novelwriter"
    if path.is_dir():
        return ""
    return "text" if suffix in TEXT_SUFFIXES else "document"


def load_manuscript(path: Path) -> Manuscript:
    """The manuscript at path, in chapters (ManuscriptError / FormatUnavailable when it cannot be read)."""
    path = Path(path)
    if not path.exists():
        raise ManuscriptError(f"{path} does not exist")
    kind = detect_format(path)
    if kind == "scrivener":
        return load_scrivener(path)
    if kind == "manuskript":
        return load_manuskript(path)
    if kind == "novelwriter":
        return load_novelwriter(path)
    if kind == "text":
        check_size(path, MAX_CHARS * 4, UnsafeDocument, "file too large")
        text = path.read_text(encoding="utf-8", errors="replace")
        return Manuscript(path.stem, "text", split_chapters(text, path.stem))
    if kind == "document":
        from engine.knowledge.loaders.documents import load_document_full

        document = load_document_full(path)
        text = "\n\n".join(section.text for section in document.sections)
        if not text.strip():
            raise ManuscriptError(f"no text could be read from {path.name}")
        return Manuscript(document.title or path.stem, document.extractor or "document",
                          split_chapters(text, path.stem))
    raise ManuscriptError(f"{path.name} is a folder that is not a Scrivener / novelWriter project")


def manuscript_from(text: str = "", path: Path | None = None) -> Manuscript:
    """A manuscript from inline text or a path (the tools accept both)."""
    if path is not None:
        return load_manuscript(path)
    if not (text or "").strip():
        raise ManuscriptError("give a text or a path")
    return Manuscript("text", "text", split_chapters(text))
