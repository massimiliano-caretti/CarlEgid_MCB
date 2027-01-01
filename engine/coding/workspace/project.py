"""
Code project open in a chat ("open project").

A chat (or a CarlEgid project) can be linked to a folder of the computer: it
becomes the root of relative paths and searches, and the agent can change its
files without asking every time (changes have restore points).
Only the owner can open folders.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.i18n import msg
from engine.core import foreign_dirs

# Folders that are too broad or belong to the system: they cannot be opened as a project
FORBIDDEN_FOLDERS = {Path("/"), Path("/etc"), Path("/usr"), Path("/bin"), Path("/boot"), Path("/var"), Path("/root"),
                     Path("/sys"), Path("/proc"), Path("/dev")}


# Roots that hold other people's homes, mounted disks or shared scratch space: never a project themselves
# (a project folder inside them is fine)
MOUNT_ROOTS = {"/home", "/Users", "/mnt", "/media", "/run/media", "/Volumes", "/opt", "/srv", "/tmp", "/var/tmp",
               "/private/tmp", "/run", "/snap", "/lib", "/lib64", "/sbin", "/private", "/workspaces"}


def _mount_root(path: Path) -> bool:
    """A system mount root, a user's home (/home/<user>) or the per-user folder of removable disks (/media/<user>)."""
    text = path.as_posix()
    if text in MOUNT_ROOTS:
        return True
    return path.parent.as_posix() in ("/media", "/run/media", "/home", "/Users")


def validate_code_folder(raw: str) -> Path:
    """
    Existing folder that is not a system folder; otherwise ValueError with the reason
    (created with msg(): the API routes show it to the user, the open_project tool gives it to the model).
    """
    path = Path(os.path.expanduser((raw or "").strip())).resolve()
    if not path.is_dir():
        raise ValueError(msg("Folder not found: {path}", path=path))
    home = Path.home().resolve()
    if (path in FORBIDDEN_FOLDERS or home.is_relative_to(path) or _mount_root(path)
            or any(path.is_relative_to(f) for f in FORBIDDEN_FOLDERS - {Path("/")})):
        raise ValueError(msg("Folder too broad or a system folder: {path} (open the folder of the project)", path=path))
    inside_home = path.relative_to(home).parts if path.is_relative_to(home) else ()
    if any(part.startswith(".") for part in inside_home):
        raise ValueError(msg("Hidden folders (configuration, keys) cannot be opened as a project"))
    return path


# --------------------------------------------------------------------------- #
# Notes and profile of the project
# --------------------------------------------------------------------------- #

NOTES_FILES = ("CarlEgid.md", "CLAUDE.md", "AGENTS.md", ".clinerules")   # the first present is the main notes file
CHAT_NOTES_FILE = "CarlEgid.chat.md"           # general notes, read in every turn (conversation and coding)
MAX_NOTES_CHARS = 4000
LANGUAGES = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
             ".java": "Java", ".c": "C", ".cpp": "C++", ".rs": "Rust", ".go": "Go", ".r": "R", ".m": "MATLAB",
             ".sh": "Shell", ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".tex": "LaTeX"}


def project_profile(root: Path) -> str:
    """Profile detected automatically: languages, test command, git, dependency files."""
    from engine.coding.workspace.paths import IGNORED_DIRS
    from engine.coding.strategies.test_runner import plan_tests

    counts: dict[str, int] = {}
    scanned = 0
    # Ignored and hidden folders are pruned, not walked: a large node_modules / .venv must not use up the scan budget
    for folder, subdirs, names in foreign_dirs.walk(root):
        subdirs[:] = [d for d in subdirs if d not in IGNORED_DIRS and not d.startswith(".")]
        if scanned > 20000:
            break
        for name in names:
            scanned += 1
            language = LANGUAGES.get(Path(name).suffix.lower())
            if language:
                counts[language] = counts.get(language, 0) + 1
    # Names only, largest first: this line is in the stable prompt and a count moves with every file the agent writes
    languages = ", ".join(name for name, _ in sorted(counts.items(), key=lambda item: -item[1])[:5])
    plan = plan_tests(root, "", "python", root / ".carlegid_junit.xml")
    manifests = [name for name in ("pyproject.toml", "requirements.txt", "setup.py", "package.json", "Cargo.toml", "go.mod",
                                   "environment.yml", "Makefile") if (root / name).exists()]
    lines = [f"- Languages: {languages or 'not detected'}",
             f"- Tests: {plan.framework + ' (use run_tests)' if plan else 'no tests found'}",
             f"- Git: {'yes' if (root / '.git').exists() else 'no'}"]
    if manifests:
        lines.append(f"- Project files: {', '.join(manifests)}")
    return "\n".join(lines)


def _agent_setting(name: str, default):
    try:
        from engine.core.settings import get_settings
        return getattr(get_settings().agent, name, default)
    except Exception:
        return default


def project_notes_section(root: Path) -> str:
    """
    Project notes for the prompt: CarlEgid.md (or CLAUDE.md / AGENTS.md / .clinerules) + detected profile, the other
    root notes files (AGENTS.md / CLAUDE.md / .cursorrules / .clinerules: lower priority, read-only; coding turns only,
    like CarlEgid.md), the confirmed engineering knowledge (.carlegid/knowledge.md, compact and size-capped) and, when
    none of them documents conventions, the compact digest of the conventions detected on sample files
    (engine/coding/knowledge/conventions_digest.py, agent.conventions_digest). Stable for the whole chat while the
    files do not change.
    """
    return project_notes_with_files(root)[0]


def _lint_line(root: Path, chat_file: bool) -> str:
    """
    The instruction-check line of the project notes (chat_file=False: the findings of every instruction file except
    CarlEgid.chat.md) or of the general notes (chat_file=True: only CarlEgid.chat.md's); "" when there are none.
    """
    if not _agent_setting("instruction_lint", True):
        return ""
    try:
        from engine.coding.knowledge.instruction_lint import lint_project_cached, prompt_line

        findings = [finding for finding in lint_project_cached(root)
                    if (finding.file == CHAT_NOTES_FILE) == chat_file]
        return prompt_line(findings)
    except Exception:                                       # a help: the notes never fail because of it
        return ""


def _conventions_digest(root: Path, documented: str) -> str:
    """
    The detected-conventions block (agent.conventions_digest) when the notes files and the knowledge given in
    `documented` do not document conventions themselves; "" otherwise, or with the setting off (the notes as before).
    """
    if not _agent_setting("conventions_digest", True):
        return ""
    try:
        from engine.coding.knowledge.conventions_digest import conventions_digest, documents_conventions

        return "" if documents_conventions(documented) else conventions_digest(root)
    except Exception:                                       # a help: the notes never fail because of it
        return ""


def _expand(text: str, path: Path, root: Path, used: list[str]) -> str:
    """`@path` imports of a root notes file (agent.instruction_imports), the imported files added to `used`."""
    if not bool(_agent_setting("instruction_imports", True)):
        return text
    from engine.coding.knowledge.imports import expand_imports_with_sources, carlegid_data_dir

    try:                                                    # "@path" lines: the imported files follow the notes
        text, labels = expand_imports_with_sources(text, path, root, data_dir=carlegid_data_dir())
    except Exception:                                       # a help: the notes never fail because of it
        return text
    used.extend(labels)
    return text


def project_notes_with_files(root: Path) -> tuple[str, list[str]]:
    """project_notes_section and the instruction files that entered it, in order (relative to the root)."""
    from engine.coding.knowledge.folder_instructions import RULES_FILES
    from engine.coding.turn.project_knowledge import (KNOWLEDGE_FILE, instruction_file_inside, knowledge_prompt_section,
                                                 root_extra_sources)

    notes_text, notes_name = "", None
    for name in NOTES_FILES:
        candidate = root / name
        if instruction_file_inside(candidate, root):    # a link out of the project is never read
            try:
                notes_text = candidate.read_text(encoding="utf-8", errors="replace")[:MAX_NOTES_CHARS]
            except OSError:                             # unreadable (permissions): the next notes file, if any
                continue
            notes_name = name
            break
    imports = bool(_agent_setting("instruction_imports", True))
    used: list[str] = [notes_name] if notes_name else []
    if notes_name and notes_name not in RULES_FILES:     # an editor rule file (.clinerules) has no `@path` imports
        notes_text = _expand(notes_text, root / notes_name, root, used)
    section = f"## Open code project: {root}\n{project_profile(root)}"
    if notes_name:
        section += f"\n\n### Project notes ({notes_name}) - follow them\n{notes_text}"
    else:
        section += ("\n- There is no CarlEgid.md file yet: when you discover useful commands (tests, build, start) or "
                    "conventions, create it with write_file to remember them in the next sessions.")
    try:
        extra_used: list[str] = []
        extra = root_extra_sources(root, notes_name, imports=imports, used=extra_used)
        knowledge = knowledge_prompt_section(root, int(_agent_setting("knowledge_max_chars", 1800) or 0),
                                             str(_agent_setting("knowledge_location", "file") or "file"))
    except Exception:                                       # a help: the notes never fail because of it
        extra, knowledge, extra_used = "", "", []
    used += extra_used + ([KNOWLEDGE_FILE] if knowledge else [])
    for part in (extra, knowledge):
        if part:
            section += f"\n\n{part}"
    digest = _conventions_digest(root, "\n".join((notes_text, extra, knowledge)))
    if digest:
        section += f"\n\n{digest}"
    line = _lint_line(root, chat_file=False)
    if line:
        section += f"\n\n{line}"
    return section, used


# --------------------------------------------------------------------------- #
# General notes: CarlEgid.chat.md, read in EVERY turn of a chat bound to the folder
# --------------------------------------------------------------------------- #

def chat_notes_with_files(root: Path) -> tuple[str, list[str]]:
    """
    CarlEgid.chat.md at the root of the open code folder: the project's GENERAL rules (tone, language, who the user
    is, the project in words), read in every turn of a chat bound to the folder, conversation and coding alike, while
    CarlEgid.md / AGENTS.md / CLAUDE.md stay for the coding turns. Read exactly like CarlEgid.md: only from the folder
    the user opened as the project (opening it is what makes it trusted; a cloned repository that was not opened is
    never read here), capped at the same size, `@path` imports fenced to the project (secrets, hidden files and
    CarlEgid's data refused), the instruction lint line of its own findings. A file that resolves outside the project
    (a symbolic link) is not read. No file, or an empty one: ("", []) and the prompts do not change by one byte.
    Only the root file counts: a CarlEgid.chat.md in a subfolder is not an instruction file.
    """
    root = Path(root)
    path = root / CHAT_NOTES_FILE
    try:
        from engine.coding.knowledge.base import instruction_file_inside

        if not instruction_file_inside(path, root):
            return "", []
        text = path.read_text(encoding="utf-8", errors="replace")[:MAX_NOTES_CHARS]
    except OSError:
        return "", []
    if not text.strip():
        return "", []
    used = [CHAT_NOTES_FILE]
    text = _expand(text, path, root, used)
    section = f"## General notes of the open project ({CHAT_NOTES_FILE}) - follow them in every turn\n{text.strip()}"
    line = _lint_line(root, chat_file=True)
    if line:
        section += f"\n\n{line}"
    return section, used
