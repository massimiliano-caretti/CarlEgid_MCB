"""
CarlEgid.md written by CarlEgid itself (agent.auto_carlegid_md, the owner's decision of 2026-11-21: "lo scrive da
solo", as Claude Code's /init writes CLAUDE.md).

At the end of a coding turn that changed files of a project with no CarlEgid.md (nor CLAUDE.md / AGENTS.md, which
CarlEgid already reads), the /init draft (init_draft.py: commands, layout, conventions, critical modules and the
documents at the root, all deterministic, no model call) is written at once; a card on the answer says so, with its
diff. A file CarlEgid wrote (AUTO_NOTE among its first lines) gets, on later turns, the sections it still lacks (the
Commands once the tests exist); a file the user wrote, or took the note out of, is never touched again (/init still
proposes its missing sections).

Live 2026-11-21 (FACE_TAG): the project notes only suggested the model create it ("There is no CarlEgid.md file yet:
... create it with write_file"); qwen3.5:9b built the venv, pyproject.toml and the package and never did.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.knowledge.base import CARLEGID_FILE, _read, unified_diff
from engine.coding.knowledge.init_draft import DRAFT_NOTE, init_content

if TYPE_CHECKING:
    from engine.core.service_views import ChatMemory

logger = logging.getLogger(__name__)

AUTO_NOTE = ("<!-- Written by CarlEgid from the project files: correct it and add what helps, CarlEgid reads it at the "
             "start of every chat on this project. While this line stays, CarlEgid adds the sections it lacks; remove "
             "it and the file is only yours. -->")
OTHER_INSTRUCTIONS = ("CLAUDE.md", "AGENTS.md")       # a project that already has instructions keeps them
HEAD_CHARS = 1200                                      # where AUTO_NOTE is looked for


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(root)
        return True
    except (OSError, ValueError):
        return False


def auto_content(root: Path, generated: dict[str, str]) -> tuple[str | None, str] | None:
    """(current, new content) to write; None when CarlEgid must not touch the file (or nothing would change)."""
    path = root / CARLEGID_FILE
    if path.is_symlink() or any((root / name).is_file() for name in OTHER_INSTRUCTIONS):
        return None
    current = _read(path, 2_000_000) if path.is_file() else None
    if current is not None and AUTO_NOTE not in current[:HEAD_CHARS]:
        return None                                    # the user's file: only /init proposes
    _, updated = init_content(root, generated)
    if current is None:
        updated = updated.replace(DRAFT_NOTE, AUTO_NOTE, 1)
    return None if updated == current else (current, updated)


async def write_after_turn(services: ChatMemory, loop, context, emit) -> dict | None:
    """Writes or completes the project's CarlEgid.md after a coding turn that changed its files. Never raises."""
    try:
        agent = getattr(getattr(services, "settings", None), "agent", None)
        root = getattr(context, "project_root", None)
        if not getattr(agent, "auto_carlegid_md", False) or root is None or getattr(context, "agent_label", ""):
            return None
        root = Path(root).resolve()
        changed = [p for p in getattr(loop, "modified_files", None) or [] if _inside(p, root)]
        if not changed or all(Path(p).name == CARLEGID_FILE for p in changed):
            return None
        from engine.coding.knowledge.generation import generate_sections

        generated = await generate_sections(None, root)          # deterministic: no model call after the turn
        plan = await asyncio.to_thread(auto_content, root, generated)
        if plan is None:
            return None
        current, updated = plan
        target = root / CARLEGID_FILE
        await asyncio.to_thread(target.write_text, updated, encoding="utf-8")
        logger.info("CarlEgid.md %s in %s", "written" if current is None else "completed", root)
        return await _show(services, context, root, current, updated, emit)
    except Exception as exc:                                     # a help: never breaks the turn
        logger.warning("CarlEgid.md not written: %s", exc)
        return None


async def _show(services: ChatMemory, context, root: Path, current: str | None, updated: str, emit) -> dict | None:
    """The card on the answer: already saved ("Written to CarlEgid.md"), with the diff."""
    from engine.memory.proposals import CONFIRMED, KIND_KNOWLEDGE, attach_to_last_answer, proposal_card, proposal_store

    store = proposal_store(services)
    verb = "Wrote" if current is None else "Completed"
    proposal = store.create(KIND_KNOWLEDGE, context.user_id, context.conversation_id, f"{verb} {CARLEGID_FILE} for "
                            f"{root.name}", section="all", init=True, auto=True, created=current is None,
                            target=str(root / CARLEGID_FILE), target_label=CARLEGID_FILE, project_root=str(root),
                            location="carlegid_md", diff=unified_diff(current, updated, CARLEGID_FILE)[:60_000])
    proposal = store.update(proposal["id"], status=CONFIRMED, written=str(root / CARLEGID_FILE)) or proposal
    if context.conversation_id and emit is not None:
        await attach_to_last_answer(services, context.conversation_id, proposal_card(proposal), emit)
    return proposal


__all__ = ["AUTO_NOTE", "auto_content", "write_after_turn"]
