"""
Per-folder instructions: CarlEgid.md in subfolders (and AGENTS.md / CLAUDE.md / .cursorrules / .clinerules, lower-priority
read-only sources), nearest folder first and size-capped; the root extra sources for the stable prompt. With
imports on, the `@path` lines of these files bring in the files they name (knowledge/imports.py: fenced to the
project, depth-limited; a file without imports is unchanged). Part of engine/coding/turn/project_knowledge.py (the facade
re-exports every name).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from engine.coding.knowledge.base import (_carlegid_section_span, _read, _strip_front_matter,
                                          instruction_file_inside)


# --------------------------------------------------------------------------- #
# Per-folder instructions
# --------------------------------------------------------------------------- #

FOLDER_FILES = ("CarlEgid.md", "AGENTS.md", "CLAUDE.md", ".cursorrules", ".clinerules")   # priority order in a folder
RULES_FILES = (".cursorrules", ".clinerules")    # editor rule files (Cursor, Cline): plain text, no `@path` imports
PRIMARY_FILE = "CarlEgid.md"
MIN_SOURCE_CHARS = 120


@dataclass
class InstructionSource:
    path: str                  # relative to the project root
    folder: str                # relative folder ("." = root)
    name: str
    priority: int              # 0 = CarlEgid.md; 1 = AGENTS.md / CLAUDE.md / .cursorrules / .clinerules (read-only)
    distance: int              # 0 = the folder of the touched file
    text: str
    truncated: bool = False
    mtime: float = 0.0


def _folder_chain(root: Path, target: Path, include_root: bool) -> list[Path]:
    root = root.resolve()
    try:
        current = target.resolve()
    except OSError:
        return []
    if not current.is_dir():
        current = current.parent
    if not current.is_relative_to(root):
        return []
    chain = []
    while True:
        if current != root or include_root:
            chain.append(current)
        if current == root:
            break
        current = current.parent
    return chain


def _with_imports(text: str, path: Path, root: Path, imports: bool, used: list[str] | None = None) -> str:
    """
    The text followed by the files its `@path` lines import (unchanged without imports or when they are off).
    used: receives the labels of the imported files (the run page lists every instruction file of the turn).
    """
    if not imports or path.name in RULES_FILES:
        return text
    from engine.coding.knowledge.imports import expand_imports_with_sources, carlegid_data_dir
    try:
        expanded, labels = expand_imports_with_sources(text, path, root, data_dir=carlegid_data_dir())
    except Exception:                                                 # a help: the instructions never fail for it
        return text
    if used is not None:
        used.extend(labels)
    return expanded


def resolve_folder_instructions(root: Path, target: Path, include_root: bool = True, max_chars: int = 3000,
                                per_file_chars: int = 1500, imports: bool = False) -> list[InstructionSource]:
    """
    Instruction files that apply to `target`: nearest folder first; CarlEgid.md files take the budget first, the
    lower-priority sources (AGENTS.md, CLAUDE.md, .cursorrules, .clinerules) get what is left. Returned in priority order.
    imports: the `@path` lines bring in the files they name (inside the project), within the same caps.
    """
    root = Path(root)
    found: list[InstructionSource] = []
    for distance, folder in enumerate(_folder_chain(root, Path(target), include_root)):
        for name in FOLDER_FILES:
            path = folder / name
            if not instruction_file_inside(path, root):              # a link out of the project is never read
                continue
            text = _read(path, 200_000)
            if name == PRIMARY_FILE:
                text = _strip_front_matter(text)
                span = _carlegid_section_span(text)                   # the knowledge section is not an instruction
                if span:
                    text = text[:span[0]] + text[span[1]:]
            text = _with_imports(text.strip(), path, root, imports)
            if not text:
                continue
            relative_folder = folder.resolve().relative_to(root.resolve()).as_posix() or "."
            found.append(InstructionSource(path=(f"{relative_folder}/{name}" if relative_folder != "." else name),
                                           folder=relative_folder, name=name, priority=0 if name == PRIMARY_FILE else 1,
                                           distance=distance, text=text, mtime=path.stat().st_mtime))
    found.sort(key=lambda source: (source.priority, source.distance))
    result, budget = [], max_chars
    for source in found:
        allowed = min(per_file_chars, budget)
        if allowed < MIN_SOURCE_CHARS and len(source.text) > allowed:
            continue                                                  # no room left for a useful excerpt
        if len(source.text) > allowed:
            source.text, source.truncated = source.text[:allowed].rstrip() + "\n[... cut]", True
        budget -= len(source.text)
        result.append(source)
    return result


def folder_instructions_note(root: Path, target: Path, max_chars: int = 3000, imports: bool = False) -> tuple[tuple, str]:
    """(key, note) for the subfolders of `target` (root files excluded: they are in the stable prompt)."""
    sources = resolve_folder_instructions(root, target, include_root=False, max_chars=max_chars, imports=imports)
    key = tuple((source.path, source.mtime) for source in sources)
    if not sources:
        return key, ""
    folder = sources[0].folder if sources[0].priority == 0 else min(sources, key=lambda s: s.distance).folder
    lines = [f"[Folder instructions for {folder}/] The files you are working on are under folders with their own "
             "instructions: follow them for these files. They add to the project notes and win over them; an earlier "
             "entry wins over a later one (nearest folder first; AGENTS.md / CLAUDE.md / .cursorrules are "
             "lower-priority, read-only sources)."]
    for source in sources:
        lines.append(f"### {source.path}\n{source.text}")
    return key, "\n\n".join(lines)


def root_extra_sources(root: Path, primary: str | None, max_chars: int = 1500, imports: bool = False,
                       used: list[str] | None = None) -> str:
    """
    Root AGENTS.md / CLAUDE.md / .cursorrules / .clinerules that are not the project's main notes file (lower priority).
    imports: their `@path` lines bring in the files they name, within the same cap. used: receives the names of the
    files that entered the text (and of the files they import).
    """
    parts, budget = [], max_chars
    for name in FOLDER_FILES[1:]:
        if name == primary:
            continue
        path = Path(root) / name
        if budget > MIN_SOURCE_CHARS and instruction_file_inside(path, Path(root)):
            imported: list[str] = []
            text = _with_imports(_read(path, 50_000).strip(), path, Path(root), imports, imported)
            if text:
                excerpt = text[:budget] + ("\n[... cut]" if len(text) > budget else "")
                parts.append(f"#### {name}\n{excerpt}")
                budget -= len(excerpt)
                if used is not None:                                  # an import cut away by the cap is not listed
                    used.extend([name, *[label for label in imported if f"#### Imported from {label}\n" in excerpt]])
    if not parts:
        return ""
    return ("### Additional project notes (lower priority than CarlEgid.md; read-only sources)\n" + "\n\n".join(parts))
