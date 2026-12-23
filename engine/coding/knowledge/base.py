"""
Engineering knowledge base: constants, file helpers, source walk, location and parsing of the knowledge file
(.carlegid/knowledge.md or the "## Engineering knowledge" section of CarlEgid.md), the size-capped prompt section and
the explorer digest. Part of engine/coding/turn/project_knowledge.py (the facade re-exports every name).
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

import yaml

from engine.core import yaml_fast
from engine.core import foreign_dirs

KNOWLEDGE_FILE = ".carlegid/knowledge.md"
CARLEGID_FILE = "CarlEgid.md"
FILE_TITLE = "# Engineering knowledge"
CARLEGID_SECTION = "## Engineering knowledge"
SECTIONS = ("Architecture", "Commands", "Conventions", "Critical modules", "Decisions", "Incidents")
GENERATED_SECTIONS = ("Architecture", "Commands", "Conventions", "Critical modules")
APPENDED_SECTIONS = ("Decisions", "Incidents")
EMPTY_ENTRY = "- (none yet)"
FILE_NOTE = ("<!-- Maintained with CarlEgid: updates are proposed as a diff and written only when you confirm them. "
             "Edit freely. -->")
PROMPT_ORDER = ("Commands", "Conventions", "Critical modules", "Architecture", "Decisions", "Incidents")
DEFAULT_PROMPT_CHARS = 1800
MAX_SAMPLE_FILES = 40
MAX_SAMPLE_BYTES = 400_000
MAX_WALK_FILES = 20_000
SOURCE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".rb", ".php", ".c",
                   ".cpp", ".cc", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".cs", ".kt", ".swift", ".scala", ".sh"}
LANGUAGE_NAMES = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".jsx": "JavaScript",
                  ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".rb": "Ruby",
                  ".php": "PHP", ".c": "C", ".cpp": "C++", ".cc": "C++", ".cxx": "C++", ".h": "C/C++", ".hh": "C++",
                  ".hpp": "C++", ".hxx": "C++", ".cs": "C#", ".kt": "Kotlin", ".swift": "Swift", ".scala": "Scala",
                  ".sh": "Shell"}
MAJORITY = 0.7


def _ignored_dirs() -> set[str]:
    from engine.coding.workspace.paths import IGNORED_DIRS
    return set(IGNORED_DIRS) | {"node_modules", "dist", "build", "target", "vendor", ".carlegid"}


def _read(path: Path, limit: int = 300_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def instruction_file_inside(path: Path, root: Path) -> bool:
    """
    `path` is a regular file whose real location (symbolic links followed) is inside the project `root`: only such a
    file may be read as an instruction file. A cloned repository could ship "AGENTS.md -> ~/.ssh/id_rsa", and the
    instruction files go straight into the prompt.
    """
    try:
        return path.is_file() and path.resolve().is_relative_to(Path(root).resolve())
    except (OSError, RuntimeError):
        return False


def _toml(path: Path) -> dict:
    try:
        import tomllib
        return tomllib.loads(_read(path)) if path.is_file() else {}
    except Exception:
        return {}


def _json(path: Path) -> dict:
    try:
        data = json.loads(_read(path)) if path.is_file() else {}
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _front_matter(text: str) -> dict:
    match = re.match(r"^---\n(.*?)\n---\n?", text or "", re.DOTALL)
    if not match:
        return {}
    try:
        data = yaml_fast.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _strip_front_matter(text: str) -> str:
    return re.sub(r"^---\n.*?\n---\n?", "", text or "", count=1, flags=re.DOTALL)


def walk_sources(root: Path, limit: int = MAX_WALK_FILES) -> list[Path]:
    """Source files of the project (relative), dependencies / caches / hidden folders skipped."""
    ignored = _ignored_dirs()
    found: list[Path] = []
    for directory, subdirs, files in foreign_dirs.walk(root):
        subdirs[:] = sorted(d for d in subdirs if d not in ignored and not d.startswith(".") and not d.endswith(".egg-info"))
        for name in sorted(files):
            if Path(name).suffix.lower() in SOURCE_SUFFIXES:
                found.append((Path(directory) / name).relative_to(root))
                if len(found) >= limit:
                    return found
    return found


def is_test_path(relative: Path | str) -> bool:
    relative = Path(relative)
    name = relative.name.lower()
    return (any(part in ("tests", "test", "__tests__", "spec") for part in relative.parts[:-1])
            or name.startswith("test_") or re.search(r"(_test|\.test|\.spec|_spec)\.\w+$", name) is not None)


# --------------------------------------------------------------------------- #
# Location and parsing of the knowledge base
# --------------------------------------------------------------------------- #

def knowledge_location(root: Path, setting: str = "file") -> str:
    """file | carlegid_md: CarlEgid.md front matter `knowledge:` wins over the setting."""
    front = _front_matter(_read(Path(root) / CARLEGID_FILE, 20_000))
    value = str(front.get("knowledge") or setting or "file").strip().lower().replace("-", "_")
    return "carlegid_md" if value in ("carlegid_md", "carlegid", "section") else "file"


CHAT_LOCATION = "carlegid_chat_md"        # /init draft of CarlEgid.chat.md (the general notes of every turn)
CHAT_FILE = "CarlEgid.chat.md"


def knowledge_path(root: Path, location: str) -> Path:
    if location == CHAT_LOCATION:
        return Path(root) / CHAT_FILE
    return Path(root) / (CARLEGID_FILE if location == "carlegid_md" else KNOWLEDGE_FILE)


def _carlegid_section_span(text: str) -> tuple[int, int] | None:
    match = re.search(rf"^{re.escape(CARLEGID_SECTION)}\s*$", text, re.MULTILINE)
    if not match:
        return None
    following = re.search(r"^##\s+\S", text[match.end():], re.MULTILINE)
    return match.start(), (match.end() + following.start()) if following else len(text)


def read_knowledge(root: Path, location: str) -> str:
    """The knowledge text (the file, or the CarlEgid.md section) - "" when there is none."""
    text = _read(knowledge_path(root, location))
    if location != "carlegid_md":
        return text
    span = _carlegid_section_span(text)
    return text[span[0]:span[1]] if span else ""


def parse_sections(text: str) -> dict[str, str]:
    """{section title: body} of the known sections (## or ### headings; other text is ignored)."""
    sections: dict[str, str] = {}
    matches = list(re.finditer(r"^#{2,4}\s+(.+?)\s*$", text or "", re.MULTILINE))
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        known = next((name for name in SECTIONS if name.lower() == title.lower()), None)
        if known is None:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[known] = text[match.end():end].strip()
    return sections


def render_knowledge(sections: dict[str, str], location: str) -> str:
    level = "###" if location == "carlegid_md" else "##"
    head = [CARLEGID_SECTION] if location == "carlegid_md" else [FILE_TITLE, "", FILE_NOTE]
    lines = head
    for name in SECTIONS:
        body = (sections.get(name) or "").strip() or EMPTY_ENTRY
        lines += ["", f"{level} {name}", body]
    return "\n".join(lines).rstrip() + "\n"


def file_content_with(root: Path, location: str, knowledge: str) -> tuple[str | None, str]:
    """(current content of the target file or None, its content with the new knowledge)."""
    path = knowledge_path(root, location)
    current = _read(path, 2_000_000) if path.is_file() else None
    if location != "carlegid_md":
        return current, knowledge
    base = current or ""
    span = _carlegid_section_span(base)
    if span:
        updated = base[:span[0]] + knowledge.rstrip() + "\n" + ("\n" if span[1] < len(base) else "") + base[span[1]:].lstrip("\n")
    else:
        updated = (base.rstrip() + "\n\n" if base.strip() else "") + knowledge
    return current, updated


def unified_diff(before: str | None, after: str, label: str) -> str:
    return "".join(difflib.unified_diff((before or "").splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"a/{label}" if before is not None else "/dev/null",
                                        tofile=f"b/{label}"))


# --------------------------------------------------------------------------- #
# Prompt section and explorer digest
# --------------------------------------------------------------------------- #

def _cap_section(body: str, limit: int, keep_tail: bool) -> str:
    lines = [line for line in body.splitlines() if line.strip() and line.strip() != EMPTY_ENTRY]
    if keep_tail:
        lines = lines[::-1]
    kept, used = [], 0
    for line in lines:
        if used + len(line) + 1 > limit:
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept[::-1] if keep_tail else kept)


def knowledge_prompt_section(root: Path, max_chars: int = DEFAULT_PROMPT_CHARS, setting: str = "file",
                             sections_wanted: tuple[str, ...] = PROMPT_ORDER) -> str:
    """Compact knowledge for the stable prompt ("" when none; in carlegid_md mode CarlEgid.md is already there)."""
    location = knowledge_location(root, setting)
    if location == "carlegid_md":
        return ""
    sections = parse_sections(read_knowledge(root, location))
    if not sections or max_chars <= 0:
        return ""
    header = f"### Engineering knowledge ({KNOWLEDGE_FILE}, confirmed by the user)"
    parts, budget = [header], max_chars - len(header)
    present = [name for name in sections_wanted if (sections.get(name) or "").strip() not in ("", EMPTY_ENTRY)]
    for position, name in enumerate(present):
        share = budget // max(1, len(present) - position)
        body = _cap_section(sections[name], max(0, share - len(name) - 6), keep_tail=name in APPENDED_SECTIONS)
        if body:
            block = f"#### {name}\n{body}"
            parts.append(block)
            budget -= len(block) + 2
    return "\n\n".join(parts) if len(parts) > 1 else ""


def explorer_digest(root: Path | None, max_chars: int = 900) -> str:
    """Short knowledge digest for the explorer's task (architecture, critical modules, commands)."""
    if root is None:
        return ""
    try:
        return knowledge_prompt_section(Path(root), max_chars, sections_wanted=("Architecture", "Critical modules", "Commands"))
    except Exception:
        return ""
