"""
File-based slash commands, Claude Code's format: a Markdown file per command.

    <project>/.claude/commands/*.md, <project>/.carlegid/commands/*.md      the project's commands
    ~/.claude/commands/*.md, ~/.carlegid/commands/*.md                      the owner's own commands
    <plugin>/commands/*.md of an enabled plugin (engine/storage/plugins/)  /<plugin>:<command>

    ---
    description: Run the frontend tests          (the "/" menu shows it; default: the first line of the body)
    argument-hint: [pattern]                     (shown next to the name)
    allowed-tools: Bash(npm test:*), Read        (narrows the turn's tools, never widens them)
    model: qwen3-coder:30b                       (used when installed; an unknown name is ignored)
    ---
    Run the tests matching $ARGUMENTS (first word: $1) and explain the failures. Config: @frontend/jest.config.js

A sub-folder is a namespace: frontend/test.md is /frontend:test. The body is the request of the turn: $ARGUMENTS
receives the text typed after the name, $1..$9 its words (quotes group them); `@path` names a project file, added
after the body inside a fence (the import fencing of engine/coding/knowledge/imports.py: inside the project only, no
hidden or secret files, nothing of CarlEgid's data folder). A `!`command`` of Claude Code is NEVER run here: it stays
text, and the turn note says whether the model may run it through run_shell (the user's permission asked as usual).

A command file is untrusted data like a skill (a cloned project, slash_invocation.py labels it); nothing here runs,
writes or changes a permission.
"""

from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml

logger = logging.getLogger(__name__)

COMMAND_DIRS = (".claude/commands", ".carlegid/commands")
SOURCE_PROJECT, SOURCE_USER, SOURCE_PLUGIN = "project", "user", "plugin"
NAME_PART = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
FRONTMATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
SHELL_TOKEN = re.compile(r"!`([^`\n]+)`")
FILE_TOKEN = re.compile(r"(?<![\w@`/.\\])@((?:\./)?[\w.+-]+(?:/[\w.+-]+)*)")
MAX_COMMANDS = 200
MAX_FILE_BYTES = 64 * 1024
MAX_BODY_CHARS = 8000
MAX_DEPTH = 3                             # sub-folders of a commands folder (namespaces)
MAX_DESCRIPTION_CHARS = 300
MAX_REFERENCED_FILES = 8
PER_FILE_CHARS = 4000


@dataclass
class FileCommand:
    name: str                              # "test" or "frontend:test"
    description: str
    body: str
    path: str
    source: str = SOURCE_PROJECT           # project | user | plugin
    argument_hint: str = ""
    allowed_tools: tuple[str, ...] = ()
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "argument_hint": self.argument_hint,
                "source": self.source, "path": self.path, "kind": "command"}


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def command_name(relative: Path) -> str | None:
    """'frontend/test.md' -> 'frontend:test'; None when a part is not a usable name."""
    parts = [part.lower() for part in relative.with_suffix("").parts]
    if not parts or len(parts) > MAX_DEPTH + 1 or not all(NAME_PART.match(part) for part in parts):
        return None
    return ":".join(parts)


def parse_command_file(text: str, name: str, path: str = "", source: str = SOURCE_PROJECT) -> FileCommand:
    """The command of a Markdown file (frontmatter optional); ValueError when it cannot be used."""
    from engine.memory.agent_skills import allowed_tools_of

    if len(text.encode("utf-8", errors="replace")) > MAX_FILE_BYTES:
        raise ValueError(f"file larger than {MAX_FILE_BYTES // 1024} KB")
    data: dict = {}
    body = text or ""
    match = FRONTMATTER.match(body)
    if match:
        try:
            loaded = yaml.safe_load(match.group(1)) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"invalid YAML frontmatter: {str(exc).splitlines()[0]}") from exc
        data = loaded if isinstance(loaded, dict) else {}
        body = body[match.end():]
    body = body.strip()
    if not body:
        raise ValueError("empty command")
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS].rstrip() + "\n[... command cut]"
    first_line = next((line.strip("# ").strip() for line in body.splitlines() if line.strip()), "")
    description = " ".join(str(data.get("description") or first_line).split())[:MAX_DESCRIPTION_CHARS]
    return FileCommand(name=name, description=description, body=body, path=path, source=source,
                       argument_hint=_hint(data.get("argument-hint")),
                       allowed_tools=allowed_tools_of(data.get("allowed-tools")),
                       model=" ".join(str(data.get("model") or "").split())[:120])


def _hint(value: Any) -> str:
    """argument-hint as written: YAML reads an unquoted "[pattern]" as a list, given back as "[pattern]"."""
    if isinstance(value, list):
        value = " ".join(f"[{item}]" for item in value)
    return " ".join(str(value or "").split())[:120]


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #

def _command_files(folder: Path) -> list[Path]:
    """The .md files of a commands folder, sub-folders included (bounded, no symbolic links, no hidden entries)."""
    found: list[Path] = []
    stack = [folder]
    while stack and len(found) < MAX_COMMANDS:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            if entry.is_dir() and len(entry.relative_to(folder).parts) <= MAX_DEPTH:
                stack.append(entry)
            elif entry.is_file() and entry.suffix.lower() == ".md":
                found.append(entry)
    return sorted(found)[:MAX_COMMANDS]


def _folder_files(folder: Path) -> list[tuple[Path, Path]]:
    """(file, path relative to the commands folder) of a folder, or of a single .md file a plugin names."""
    if folder.is_dir():
        return [(path, path.relative_to(folder)) for path in _command_files(folder)]
    if folder.suffix.lower() == ".md" and folder.is_file() and not folder.is_symlink():
        return [(folder, Path(folder.name))]
    return []


def discover(project_root: Path | None, home: Callable[[], Path] | None = None,
             plugins: list[tuple[str, Path]] | None = None) -> tuple[list[FileCommand], list[dict]]:
    """
    (commands in precedence order, unusable files with their error): the project's folders first, then the
    owner's, then the enabled plugins' (plugins: (plugin name, folder or .md file); None = the installed ones), each
    named <plugin>:<command>; a name already found keeps the first one.
    """
    folders: list[tuple[Path, str, str]] = []           # (folder, source, namespace)
    if project_root is not None:
        folders += [(Path(project_root) / relative, SOURCE_PROJECT, "") for relative in COMMAND_DIRS]
    try:
        home_folder = Path((home or Path.home)())
    except RuntimeError:                       # no home folder (service account)
        home_folder = None
    if home_folder is not None and (project_root is None or Path(project_root).resolve() != home_folder.resolve()):
        folders += [(home_folder / relative, SOURCE_USER, "") for relative in COMMAND_DIRS]
    if plugins is None:
        from engine.storage.plugins.registry import component_sources
        plugins = component_sources("commands")
    folders += [(Path(folder), SOURCE_PLUGIN, namespace) for namespace, folder in plugins]
    return read_folders(folders)


def read_folders(folders: list[tuple[Path, str, str]]) -> tuple[list[FileCommand], list[dict]]:
    """The commands of (folder or .md file, source, namespace) in order; a name already found keeps the first one."""
    commands: dict[str, FileCommand] = {}
    errors: list[dict] = []
    for folder, source, namespace in folders:
        for path, relative in _folder_files(folder):
            name = command_name(relative)
            if name is None:
                errors.append({"path": str(path), "error": "not a usable command name (letters, digits, - and _)"})
                continue
            name = f"{namespace}:{name}" if namespace else name
            if name in commands:
                continue
            try:
                commands[name] = parse_command_file(path.read_text(encoding="utf-8", errors="replace"), name,
                                                    str(path), source)
            except (OSError, ValueError) as exc:
                errors.append({"path": str(path), "error": str(exc)})
    return list(commands.values()), errors


# --------------------------------------------------------------------------- #
# The text of an invocation
# --------------------------------------------------------------------------- #

def _words(arguments: str) -> list[str]:
    try:
        return shlex.split(arguments)
    except ValueError:                         # an unbalanced quote: plain words
        return arguments.split()


def substitute(body: str, arguments: str) -> str:
    """$ARGUMENTS -> the whole text after the name; $1..$9 -> its words ("" when absent)."""
    arguments = (arguments or "").strip()
    words = _words(arguments)
    text = body.replace("$ARGUMENTS", arguments)
    return re.sub(r"\$([1-9])(?!\d)", lambda m: words[int(m.group(1)) - 1] if int(m.group(1)) <= len(words) else "",
                  text)


def shell_commands(body: str) -> list[str]:
    """The `!`command`` lines of a Claude Code command file (never run by CarlEgid on its own)."""
    return [match.group(1).strip() for match in SHELL_TOKEN.finditer(body or "")]


def referenced_files(text: str, project_root: Path | None) -> tuple[str, list[str]]:
    """
    The project files `@path` names, appended after `text` in fences ((text, labels)); the imports' fencing
    decides what may be read (inside the project, no hidden or secret files, not CarlEgid's data). Without a
    project nothing is read.
    """
    if project_root is None or "@" not in (text or ""):
        return text, []
    from engine.coding.knowledge.imports import FENCE, INLINE_CODE, carlegid_data_dir, resolve_import

    prose = INLINE_CODE.sub(lambda m: " " * len(m.group(0)), FENCE.sub(lambda m: " " * len(m.group(0)), text))
    blocks: list[str] = []
    labels: list[str] = []
    data_dir = carlegid_data_dir()
    for match in FILE_TOKEN.finditer(prose):
        token = match.group(1).rstrip(".,;:")
        if token in labels or len(labels) >= MAX_REFERENCED_FILES or ("/" not in token and "." not in token):
            continue                              # "@user": not a path
        real, problem = resolve_import(token, project_root, project_root, data_dir)
        if problem:
            blocks.append(f"#### @{token}: not included ({problem})")
            labels.append(token)
            continue
        try:
            content = real.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        shown = content if len(content) <= PER_FILE_CHARS else content[:PER_FILE_CHARS].rstrip() + "\n[... cut]"
        fence = "````" if "```" in shown else "```"
        blocks.append(f"#### File @{token}\n{fence}\n{shown.rstrip()}\n{fence}")
        labels.append(token)
    if not blocks:
        return text, []
    return text.rstrip() + "\n\n" + "\n\n".join(blocks), labels
