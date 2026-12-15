"""
CarlEgid.md drafted by CarlEgid itself (agent.auto_carlegid_md, the owner's decision of 2026-11-21: "lo scrive da
solo", as Claude Code's /init writes CLAUDE.md), PROPOSED, never written during a turn (G1.7 of
docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md).

At the end of a coding turn that changed files of a project with no CarlEgid.md (nor CLAUDE.md / AGENTS.md, which
CarlEgid already reads), the /init draft (init_draft.py: commands, layout, conventions, critical modules and the
documents at the root, all deterministic, no model call) becomes a pending proposal card on the answer, with its diff:
the file is written only when the user confirms it (engine/coding/knowledge/proposals.apply_knowledge_proposal, the
same path as /init's draft). A file CarlEgid wrote (AUTO_NOTE among its first lines) gets, on later turns, a proposal
of the sections it still lacks (the Commands once the tests exist); a file the user wrote, or took the note out of, is
never proposed again (/init still proposes its missing sections). The same draft is never proposed twice: a newer one
replaces the pending one.

Live 2026-11-21 (FACE_TAG): the project notes only suggested the model create it ("There is no CarlEgid.md file yet:
... create it with write_file"); qwen3.5:9b built the venv, pyproject.toml and the package and never did.
Live 2026-12-12 (trial against OpenHands, task 19): written at the end of the turn, CarlEgid.md was a file outside the
request's scope in the project's diff; a write the user did not ask for, so now a proposal.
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
    """Proposes the project's CarlEgid.md (or its missing sections) after a coding turn that changed its files: a
    pending card, nothing written into the project. None when there is nothing to propose. Never raises."""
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
        return await _propose(services, context, root, current, updated, emit)
    except Exception as exc:                                     # a help: never breaks the turn
        logger.warning("CarlEgid.md not proposed: %s", exc)
        return None


async def _propose(services: ChatMemory, context, root: Path, current: str | None, updated: str,
                   emit) -> dict | None:
    """The pending card on the answer, with the diff; the same draft already pending is not proposed again."""
    from engine.coding.knowledge.proposals import _hash, _store_and_show
    from engine.memory.proposals import KIND_KNOWLEDGE, PENDING, WITHDRAWN, proposal_store

    store = proposal_store(services)
    base = _hash(current)
    for old in store.list(context.user_id, PENDING, KIND_KNOWLEDGE):
        if old.get("project_root") != str(root) or not old.get("init") \
                or old.get("location", "carlegid_md") != "carlegid_md":
            continue
        if old.get("auto") and old.get("new_content") == updated and old.get("base_hash") == base:
            return None                                          # already on a card, unchanged
        store.resolve(old["id"], WITHDRAWN)                      # superseded by this newer draft of the same file
    verb = "Create" if current is None else "Complete"
    proposal = await _store_and_show(services, {
        "text": f"{verb} {CARLEGID_FILE} for {root.name}", "section": "all", "init": True, "auto": True,
        "created": current is None, "target": str(root / CARLEGID_FILE), "target_label": CARLEGID_FILE,
        "project_root": str(root), "location": "carlegid_md", "new_content": updated, "base_hash": base,
        "diff": unified_diff(current, updated, CARLEGID_FILE)[:60_000]}, context.user_id, context.conversation_id, emit)
    logger.info("CarlEgid.md %s proposed for %s", "creation" if current is None else "completion", root)
    return proposal


__all__ = ["AUTO_NOTE", "auto_content", "write_after_turn"]
