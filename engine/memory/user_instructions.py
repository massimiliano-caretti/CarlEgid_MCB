"""
Permanent instructions of the user (the equivalent of CLAUDE.md).

A Markdown file editable by hand or from the interface, always included in the
system prompt of every chat: style rules, language, code conventions,
favourite folders, etc. Unlike memories (extracted automatically) here the
user is in charge.

The file is INSTRUCTIONS.md; one written by an older version (ISTRUZIONI.md) in
the same folder is renamed once.

Besides it, the owner may keep an instruction file on disk (memory.user_instructions_file,
default ~/.carlegid/CarlEgid.md), edited with any editor and versionable with their dotfiles: it
is added after the permanent instructions in the owner's chats only (never for network users),
and its "@path" lines import other files of its own folder (engine/coding/knowledge/imports.py).
When the file does not exist nothing changes. Claude Code's user-level file (memory.claude_instructions_file,
default ~/.claude/CLAUDE.md) follows it the same way while agent.read_claude_home is on.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.memory.feedback_learner import fit_with_learned_block

INSTRUCTIONS_FILE_NAME = "INSTRUCTIONS.md"
LEGACY_INSTRUCTIONS_FILE_NAME = "ISTRUZIONI.md"        # name used before the conversion to English

DEFAULT_INSTRUCTIONS = """# Permanent instructions
<!-- Write here the rules the assistant must always follow, for example: -->
- Answer in the language I write in.
- Maintainable code: one script per feature, well separated and commented modules, self-explanatory names.
"""

MAX_INSTRUCTIONS_CHARS = 8000
MAX_HOME_FILE_CHARS = 4000


class UserInstructions:
    def __init__(self, file_path: Path):
        self._file = file_path
        if not self._file.exists():
            self._file.parent.mkdir(parents=True, exist_ok=True)
            legacy = self._file.with_name(LEGACY_INSTRUCTIONS_FILE_NAME)
            if legacy.is_file():
                legacy.rename(self._file)          # one-time migration: the user's instructions keep their content
            else:
                self._file.write_text(DEFAULT_INSTRUCTIONS, encoding="utf-8")

    def read(self) -> str:
        try:
            return fit_with_learned_block(self._file.read_text(encoding="utf-8"), MAX_INSTRUCTIONS_CHARS,
                                          warn=False)              # read every turn: warned when written
        except OSError:
            return ""

    def write(self, text: str) -> str:
        from engine.core.atomic_write import atomic_write

        # The user's own rules: replaced atomically, never left half-written by a crash or a full disk
        atomic_write(self._file, fit_with_learned_block(text, MAX_INSTRUCTIONS_CHARS))
        return self.read()


def home_instructions_file(setting: str | None) -> Path | None:
    """The owner's instruction file on disk (None when not configured, missing or named like a secret)."""
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN

    if not (setting or "").strip():
        return None
    path = Path(os.path.expanduser(setting.strip()))
    try:
        real = path.resolve()
    except (OSError, RuntimeError):
        return None
    if not real.is_file() or SENSITIVE_NAME_PATTERN.search(real.name):
        return None
    return real


def home_instructions_text(setting: str | None, imports: bool = True) -> str:
    """The text of the owner's instruction file with its imports ("" when there is none)."""
    path = home_instructions_file(setting)
    if path is None:
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:MAX_HOME_FILE_CHARS].strip()
    except OSError:
        return ""
    if text and imports:
        from engine.coding.knowledge.imports import expand_imports, carlegid_data_dir
        try:
            text = expand_imports(text, path, path.parent, data_dir=carlegid_data_dir())
        except Exception:                          # a help: the instructions never fail because of it
            pass
    return text


def home_instruction_settings(settings) -> list[str]:
    """The instruction files on disk of the owner, in order: memory.user_instructions_file, then Claude Code's
    ~/.claude/CLAUDE.md (memory.claude_instructions_file) while agent.read_claude_home is on. Blank ones left out."""
    memory, agent = getattr(settings, "memory", None), getattr(settings, "agent", None)
    found = [str(getattr(memory, "user_instructions_file", "") or "").strip()]
    if getattr(agent, "read_claude_home", True) is not False:
        found.append(str(getattr(memory, "claude_instructions_file", "") or "").strip())
    return [setting for index, setting in enumerate(found) if setting and setting not in found[:index]]


def with_home_instructions(text: str, home_text: str, label: str) -> str:
    """The permanent instructions followed by the file on disk (`text` unchanged without it)."""
    if not home_text.strip():
        return text
    block = f"### From {label} (instruction file on disk)\n{home_text.strip()}"
    return f"{text.rstrip()}\n\n{block}" if (text or "").strip() else block
