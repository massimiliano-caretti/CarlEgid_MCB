"""
`@path` imports in instruction files (CarlEgid.md, CarlEgid.chat.md, AGENTS.md, CLAUDE.md and the user-level file on
disk).

A line of an instruction file may name another file with `@`: "Style rules: @docs/style.md". The imported file is
added AFTER the text of the file that imports it (the token stays where it is), under a "#### Imported from <path>"
heading, and its own imports are followed in turn:

  - depth-limited (MAX_IMPORT_DEPTH levels), cycle-safe (a file is read once per expansion), bounded in files and
    characters (the instruction caps stay meaningful: imports cannot blow up the stable prompt);
  - FENCED: every target is resolved to its real path (symbolic links followed) and must stay inside the allowed
    folder (the project root for project files, the user-level file's own folder for it). Hidden entries (.git,
    .ssh...), names of secrets (.env, *.pem, token, credential...) and CarlEgid's own data folder are refused;
  - recognised only outside code (inline code and fenced blocks are examples) and only for tokens that look like a
    document path (a "/" or a text suffix): "@user", "a@b.org" and "@types/node" without such a file are left alone.

A file without valid imports comes back unchanged, byte for byte: the prompts of users who never write `@path` do
not move. The same walk gives the instruction lint its findings (missing or refused imports).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

IMPORT_TOKEN = re.compile(r"(?<![\w@`/.\\])@((?:~/|/|\.{1,2}/)?[\w.+-]+(?:/[\w.+-]+)*)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
FENCE = re.compile(r"^```.*?^```", re.M | re.S)
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".json", ".toml", ".yaml", ".yml", ".cfg", ".ini"}
ALLOWED_HIDDEN = {".github", ".carlegid"}          # hidden folders of a project that hold documentation, not secrets
MAX_IMPORT_DEPTH = 3
MAX_IMPORT_FILES = 12
MAX_IMPORT_CHARS = 3000                            # all the imports of one instruction file together
PER_IMPORT_CHARS = 1500

MISSING, OUTSIDE, SECRET, PROTECTED = "missing", "outside", "secret", "protected"
REASONS = {MISSING: "the file does not exist", OUTSIDE: "outside the allowed folder",
           SECRET: "a hidden file or a file that may hold secrets", PROTECTED: "inside CarlEgid's own data folder"}


@dataclass
class ImportIssue:
    token: str
    index: int                     # position of the token in the text that names it
    kind: str                      # missing | outside | secret | protected
    importer: Path

    @property
    def reason(self) -> str:
        return REASONS.get(self.kind, self.kind)


@dataclass
class ImportWalk:
    blocks: list[tuple[str, str]] = field(default_factory=list)      # (label, text) in reading order
    issues: list[ImportIssue] = field(default_factory=list)


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def find_imports(text: str) -> list[tuple[int, str]]:
    """(index, token) of the `@path` tokens outside code that look like a document path."""
    if "@" not in (text or ""):
        return []
    prose = INLINE_CODE.sub(_blank, FENCE.sub(_blank, text))
    found = []
    for match in IMPORT_TOKEN.finditer(prose):
        token = match.group(1).rstrip(".,;:")
        suffix = Path(token).suffix.lower()
        if suffix in TEXT_SUFFIXES or (not suffix and "/" in token.strip("/")):
            found.append((match.start(1), token))
    return found


def carlegid_data_dir() -> Path | None:
    try:
        from engine.core.settings import get_settings
        return Path(get_settings().paths.data_dir).resolve()
    except Exception:
        return None


def resolve_import(token: str, base_folder: Path, allowed_root: Path,
                   data_dir: Path | None = None) -> tuple[Path | None, str | None]:
    """(real path, None) when the import may be read, else (None, the kind of problem)."""
    raw = Path(os.path.expanduser(token)) if token.startswith("~/") else Path(token)
    candidate = raw if raw.is_absolute() else Path(base_folder) / raw
    try:
        real = candidate.resolve()
        root = Path(allowed_root).resolve()
    except (OSError, RuntimeError):
        return None, MISSING
    if real != root and not real.is_relative_to(root):
        return None, OUTSIDE
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN

    relative = real.relative_to(root).parts
    if (any(part.startswith(".") and part not in ALLOWED_HIDDEN for part in relative)
            or SENSITIVE_NAME_PATTERN.search("/".join(relative))):
        return None, SECRET
    if data_dir is not None and (real == data_dir or real.is_relative_to(data_dir)):
        return None, PROTECTED
    if not real.is_file():
        return None, MISSING
    return real, None


def _label(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def walk_imports(text: str, source: Path, allowed_root: Path, max_depth: int = MAX_IMPORT_DEPTH,
                 max_chars: int = MAX_IMPORT_CHARS, data_dir: Path | None = None, nested: bool = True) -> ImportWalk:
    """
    The files `text` (the content of `source`) imports, depth-first in reading order, each read once, plus the
    problems found. nested=False: only the direct imports (the lint checks each instruction file on its own).
    """
    root = Path(allowed_root)
    walk = ImportWalk()
    try:
        seen = {Path(source).resolve()}
    except (OSError, RuntimeError):
        seen = set()
    budget = [max_chars]

    def visit(body: str, importer: Path, depth: int) -> None:
        for index, token in find_imports(body):
            if len(walk.blocks) >= MAX_IMPORT_FILES or budget[0] <= 0:
                return
            real, problem = resolve_import(token, importer.parent, root, data_dir)
            if problem:
                if depth == 1:                       # nested problems belong to the imported file's own check
                    walk.issues.append(ImportIssue(token, index, problem, importer))
                continue
            if real in seen:
                continue                             # a cycle, or a file already imported
            seen.add(real)
            try:
                content = real.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            allowed = min(PER_IMPORT_CHARS, budget[0])
            shown = content if len(content) <= allowed else content[:allowed].rstrip() + "\n[... cut]"
            budget[0] -= len(shown)
            walk.blocks.append((_label(real, root), shown))
            if nested and depth < max_depth:
                visit(content[:allowed], real, depth + 1)

    visit(text or "", Path(source), 1)
    return walk


def expand_imports(text: str, source: Path, allowed_root: Path, max_chars: int = MAX_IMPORT_CHARS,
                   data_dir: Path | None = None) -> str:
    """`text` followed by the files it imports ("" imports: `text` unchanged, the same object)."""
    return expand_imports_with_sources(text, source, allowed_root, max_chars, data_dir)[0]


def expand_imports_with_sources(text: str, source: Path, allowed_root: Path, max_chars: int = MAX_IMPORT_CHARS,
                                data_dir: Path | None = None) -> tuple[str, list[str]]:
    """expand_imports plus the labels of the imported files, in reading order (the run page lists them)."""
    if "@" not in (text or ""):
        return text, []
    walk = walk_imports(text, source, allowed_root, max_chars=max_chars, data_dir=data_dir)
    if not walk.blocks:
        return text, []
    expanded = text.rstrip() + "\n\n" + "\n\n".join(f"#### Imported from {label}\n{body}" for label, body in walk.blocks)
    return expanded, [label for label, _ in walk.blocks]
