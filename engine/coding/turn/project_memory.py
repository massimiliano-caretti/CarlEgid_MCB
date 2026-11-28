"""
The project's own memory, kept INSIDE the project in `.carlegid/` (agent.project_memory), as Claude Code keeps
`.claude/` and its per-project memory.

Live 2026-11-20, FACE_TAG: CarlEgid read CarlEgid.md, .carlegid/knowledge.md and the other project files when they
existed, but never made any (every write was a proposal for the user to confirm), so a project built by a person over
several chats had no place of its own where the requirements, the decisions and the state of the work lasted: each
chat started from its own messages. The owner asked that CarlEgid create and use its folder in the project as Claude
Code does with `.claude`.

Layout (created at the first save on one of the user's OWN projects: project_trust.local_tools_allowed, never
in a cloned / downloaded one the user did not trust, never for a network user or a temporary chat):

  .carlegid/README.md          what the folder is (written once, never overwritten)
  .carlegid/MEMORY.md          the index: one line per memory "- [Title](memory/<name>.md) - hook"
  .carlegid/memory/<name>.md   one fact per file, front matter {name, description, type} + the text

Types: requirement (what the person asked of the project), decision (a choice and why), feedback (how the person
wants the work done), state (what is done, what is next: updated at the end of a work turn), reference (paths,
URLs, commands).

Every coding turn on the folder gets the index (and the full text of the requirement memories, capped) as one step
note with the rules of what to save; the model writes with the project_memory tool (engine/tools/code/project_memory.py),
which writes atomically here and needs no permission dialog (CarlEgid's own folder). No model call here.
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

from engine.core.atomic_write import atomic_write

logger = logging.getLogger(__name__)

FOLDER = ".carlegid"
INDEX = "MEMORY.md"
MEMORIES = "memory"
README = "README.md"
TYPES = ("requirement", "decision", "feedback", "state", "reference")
DEFAULT_TYPE = "requirement"
MAX_NAME = 60
MAX_DESCRIPTION = 200
MAX_CONTENT = 6000
MAX_MEMORIES = 200
MAX_INDEX_NOTE = 3000            # the index lines given to a turn
MAX_FULL_NOTE = 6000             # the full text of the requirement / feedback memories given to a turn
INDEX_HEADER = "# Project memory\n\nOne line per memory; each file in memory/ holds one fact. Written by CarlEgid.\n"
README_TEXT = """# .carlegid

CarlEgid's folder for this project (like `.claude/` for Claude Code).

- `MEMORY.md`: index of the project memory, read by CarlEgid at the start of every coding turn on this folder.
- `memory/`: one fact per file (requirement, decision, feedback, state, reference), written by CarlEgid while it
  works. You can read, correct or delete these files: CarlEgid reads them again every turn.
- `CarlEgid.md` (at the project root or here), `knowledge.md`, `environment.yaml`, `workflows/`, `commands/`:
  optional project instructions and settings CarlEgid also reads.
"""
RULES = ("project_memory(name, type, description, content) saves one fact (same name = update; action=\"delete\" "
         "removes one): the person's requirements for the project (complete), decisions with their reason, and "
         "before the final answer of a work turn 'work-state' (type state: done, left, next step). Not what the code "
         "shows.")
NOTE = ("[Project memory (.carlegid/ of this project, from earlier chats; the person's current message wins over "
        "it - then update it):\n{body}\n" + RULES + "]")
EMPTY_NOTE = "[Project memory (.carlegid/ of this project): empty. " + RULES + "]"
FULL_TYPES = ("requirement", "feedback")
_SLUG = re.compile(r"[^a-z0-9]+")
MAX_TRACKED_CHATS = 256
_given: OrderedDict[str, str] = OrderedDict()   # chat -> the last note it was given (most recent last)


def enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "project_memory", False))


def slug(text: str) -> str:
    out = _SLUG.sub("-", str(text or "").lower()).strip("-")
    return out[:MAX_NAME].strip("-")


def folder(root: Path | str) -> Path:
    return Path(root) / FOLDER


def writable(root: Path | str | None, settings: Any = None) -> bool:
    """The user's own project (or one they trusted): CarlEgid may keep its folder there."""
    if not root or not Path(root).is_dir():
        return False
    from engine.coding.workspace.project_trust import local_tools_allowed
    try:
        return local_tools_allowed(Path(root), settings)
    except Exception as exc:                        # a guard: an unreadable trust store means no folder
        logger.warning("Project trust not readable for %s: %s", root, exc)
        return False


def ensure(root: Path | str) -> Path:
    """Create .carlegid/ with its README, the index and memory/ (what exists is never overwritten)."""
    base = folder(root)
    (base / MEMORIES).mkdir(parents=True, exist_ok=True)
    if not (base / README).exists():
        atomic_write(base / README, README_TEXT)
    if not (base / INDEX).exists():
        atomic_write(base / INDEX, INDEX_HEADER)
    return base


def _front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text.strip()
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text.strip()
    head: dict[str, str] = {}
    for line in text[3:end].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() and not line.startswith((" ", "\t")):
            head[key.strip()] = value.strip().strip('"')
    return head, text[end + 4:].strip()


def memories(root: Path | str) -> list[dict[str, str]]:
    """Every memory file of the project: {name, description, type, content}, by name."""
    base = folder(root) / MEMORIES
    if not base.is_dir():
        return []
    out = []
    for path in sorted(base.glob("*.md"))[:MAX_MEMORIES]:
        try:
            head, body = _front_matter(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            logger.warning("Project memory not readable: %s (%s)", path, exc)
            continue
        out.append({"name": head.get("name") or path.stem, "description": head.get("description", ""),
                    "type": head.get("type", DEFAULT_TYPE), "content": body})
    return out


def _index_line(memory: dict[str, str]) -> str:
    title = memory["name"].replace("-", " ").capitalize()
    return f"- [{title}]({MEMORIES}/{memory['name']}.md) - [{memory['type']}] {memory['description']}"


def _write_index(root: Path | str) -> None:
    lines = [_index_line(m) for m in memories(root)]
    atomic_write(folder(root) / INDEX, INDEX_HEADER + ("\n" + "\n".join(lines) + "\n" if lines else ""))


def save(root: Path | str, name: str, content: str, description: str = "", kind: str = "") -> tuple[str, bool]:
    """Write one memory (the same name replaces it) and the index. Returns (name, updated). ValueError on bad input."""
    content = str(content or "").strip()
    if not content:
        raise ValueError("'content' is empty: nothing to save")
    name = slug(name) or slug(description) or slug(content[:60])
    if not name:
        raise ValueError("no usable 'name'")
    kind = str(kind or DEFAULT_TYPE).strip().lower()
    if kind not in TYPES:
        kind = DEFAULT_TYPE
    description = re.sub(r"\s+", " ", str(description or "").strip()) or re.sub(r"\s+", " ", content)[:120]
    description = description[:MAX_DESCRIPTION]
    if len(content) > MAX_CONTENT:
        raise ValueError(f"'content' is longer than {MAX_CONTENT} characters: split it into several memories")
    ensure(root)
    path = folder(root) / MEMORIES / f"{name}.md"
    updated = path.exists()
    if not updated and len(memories(root)) >= MAX_MEMORIES:
        raise ValueError(f"the project memory already has {MAX_MEMORIES} memories: update or delete one")
    atomic_write(path, f"---\nname: {name}\ndescription: {description.replace(chr(10), ' ')}\ntype: {kind}\n---\n\n"
                       f"{content}\n")
    _write_index(root)
    return name, updated


def delete(root: Path | str, name: str) -> bool:
    path = folder(root) / MEMORIES / f"{slug(name)}.md"
    if not slug(name) or not path.is_file():
        return False
    path.unlink()
    _write_index(root)
    return True


def _cap(lines: list[str], limit: int) -> list[str]:
    out, size = [], 0
    for line in lines:
        if size + len(line) + 1 > limit:
            out.append("- ... (more in .carlegid/MEMORY.md)")
            break
        out.append(line)
        size += len(line) + 1
    return out


def note(root: Path | str) -> str:
    """The step note of a coding turn on the project: the index, the full requirement / feedback memories, the rules."""
    found = memories(root)
    if not found:
        return EMPTY_NOTE
    index = _cap([_index_line(m) for m in found], MAX_INDEX_NOTE)
    full = []
    for memory in found:
        if memory["type"] in FULL_TYPES:
            text = re.sub(r"\n{3,}", "\n\n", memory["content"])
            full.append(f"## {memory['name']} ({memory['type']})\n{text}")
    full_text = "\n\n".join(full)
    if len(full_text) > MAX_FULL_NOTE:
        full_text = full_text[:MAX_FULL_NOTE].rsplit("\n", 1)[0] + "\n... (the rest in .carlegid/memory/)"
    state = next((m for m in found if m["name"] == "work-state"), None)
    parts = ["Index:\n" + "\n".join(index)]
    if full_text:
        parts.append("Requirements and feedback in full:\n" + full_text)
    if state is not None:
        parts.append("work-state:\n" + state["content"][:1500])
    return NOTE.format(body="\n\n".join(parts))


def for_turn(settings, root: Path | str | None, *, restricted: bool = False, learn: bool = True,
             conversation_id: str = "", read_only: bool = False) -> str:
    """
    The turn's note; the folder is created at the first save, never by a turn that only reads ("" when the project
    memory does not apply, or
    when this chat was already given the same note: it is in its history, and a note repeated every turn costs tokens
    and moves the cached prefix). A read-only turn (a question, a read-only request) gets no note for an empty
    memory: nothing to read and nothing to save, only tokens that can push a small window into a mid-turn trim.
    """
    if not enabled(settings) or restricted or not learn or not writable(root, settings):
        return ""
    try:
        text = note(root)
        if read_only and text == EMPTY_NOTE:
            return ""
    except OSError as exc:                          # a read-only folder: the turn goes on without it
        logger.warning("Project memory not available in %s: %s", root, exc)
        return ""
    if conversation_id:
        if _given.get(conversation_id) == text:
            _given.move_to_end(conversation_id)
            return ""
        _given[conversation_id] = text
        while len(_given) > MAX_TRACKED_CHATS:
            _given.popitem(last=False)
    return text


__all__ = ["FOLDER", "INDEX", "MEMORIES", "TYPES", "delete", "enabled", "ensure", "for_turn", "memories", "note",
           "save", "slug", "writable"]
