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
(words that users type, in Italian, English and any other language).

An optional `requires: <section>.<key>` ties a pack to a feature setting (e.g. `python.pack`): while that setting is
off the pack is neither listed, matched nor loadable, so the prompts are exactly those of a CarlEgid without it.

The packs do NOT take up context until they are needed:
  - the prompt contains only the list (name + description, one line each)
  - if the request matches the "triggers" of a pack, the pack is added
    automatically to the context of the turn
  - the model can load others with the load_instructions tool
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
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

    def matches(self, text: str) -> int:
        """Number of matches of the triggers in the text (0 = not relevant)."""
        return len(self.triggers.findall(text)) if self.triggers else 0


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
                               str(meta.get("requires") or "").strip())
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

    def match(self, request_text: str, limit: int = 1) -> list[InstructionPack]:
        """Packs relevant to the request (by number of matches of the triggers)."""
        scored = [(pack.matches(request_text), pack) for pack in self._visible().values()]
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
