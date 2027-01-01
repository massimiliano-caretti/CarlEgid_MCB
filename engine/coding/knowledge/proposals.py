"""
Knowledge proposals: every generation or update is a proposal with its diff (memory/proposals.py), written only
when the user confirms it; entries appended from turns (decisions, incidents). Part of
engine/coding/turn/project_knowledge.py (the facade re-exports every name).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from engine.coding.knowledge.base import (APPENDED_SECTIONS, EMPTY_ENTRY, CARLEGID_FILE, GENERATED_SECTIONS,
                                          KNOWLEDGE_FILE, SECTIONS, _read, file_content_with, knowledge_location,
                                          knowledge_path, parse_sections, read_knowledge, render_knowledge,
                                          unified_diff)
from engine.coding.knowledge.generation import generate_sections
from engine.core.service_views import ChatContext, ChatMemory, MemoryKnowledge, SettingsView


# --------------------------------------------------------------------------- #
# Proposals (written only on confirmation)
# --------------------------------------------------------------------------- #

class KnowledgeError(ValueError):
    """Error to show to the user (created with msg())."""


def _location(services: SettingsView | None, root: Path) -> str:
    setting = getattr(services.settings.agent, "knowledge_location", "file") if services is not None else "file"
    return knowledge_location(root, setting)


def _label(root: Path, location: str) -> str:
    return CARLEGID_FILE if location == "carlegid_md" else KNOWLEDGE_FILE


HEADING = re.compile(r"^(#{2,4})\s+(.+?)\s*$", re.MULTILINE)


def _spans(text: str) -> dict[str, tuple[int, int, int]]:
    """Known section -> (end of its heading, end of its own body, end of its region: the next heading of the same or
    a higher level, so its ### sub-headings belong to it)."""
    matches = list(HEADING.finditer(text))
    spans: dict[str, tuple[int, int, int]] = {}
    for index, match in enumerate(matches):
        known = next((name for name in SECTIONS if name.lower() == match.group(2).strip().lower()), None)
        if known is None or known in spans:
            continue
        own_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        region_end = next((m.start() for m in matches[index + 1:] if len(m.group(1)) <= len(match.group(1))), len(text))
        spans[known] = (match.end(), own_end, region_end)
    return spans


def _join(head: str, block: str, tail: str) -> str:
    return head.rstrip("\n") + "\n" + block.strip("\n") + "\n" + ("\n" + tail.lstrip("\n") if tail.strip() else "")


def _spliced(text: str, location: str, section: str, body: str | None = None, line: str | None = None) -> str:
    """The knowledge text with only `section` changed (its own body replaced by `body`, or `line` appended at the end
    of its region): unknown ## sections and ### sub-headings the user wrote are kept (review 2026-10-29)."""
    span = _spans(text).get(section)
    if span is None:
        level = "###" if location == "carlegid_md" else "##"
        return text.rstrip("\n") + f"\n\n{level} {section}\n" + (body if line is None else line).strip() + "\n"
    start, own_end, region_end = span
    if line is None:
        return _join(text[:start], body.strip() or EMPTY_ENTRY, text[own_end:])
    if text[start:own_end].strip() == EMPTY_ENTRY:
        return _join(text[:start], line, text[own_end:])
    return _join(text[:region_end], line, text[region_end:])


def build_generation(root: Path, location: str, generated: dict[str, str]) -> tuple[str | None, str]:
    """(current file content, new file content): generated sections replaced, everything else kept."""
    knowledge = read_knowledge(root, location)
    updates = {name: body for name, body in generated.items() if name in GENERATED_SECTIONS}
    if not parse_sections(knowledge):
        return file_content_with(root, location, render_knowledge(updates, location))
    for name in GENERATED_SECTIONS:
        if name in updates:
            knowledge = _spliced(knowledge, location, name, body=updates[name])
    return file_content_with(root, location, knowledge)


def with_entry(root: Path, location: str, section: str, entry: str) -> tuple[str | None, str]:
    """(current file content, new file content) with "- entry" appended to the section. Applied to the file as it is
    at that moment (a confirmation re-splices into the current text: the user's later edits are kept)."""
    knowledge = read_knowledge(root, location)
    line = entry if entry.lstrip().startswith("- ") else f"- {entry.strip()}"
    if not parse_sections(knowledge):
        return file_content_with(root, location, render_knowledge({section: line}, location))
    return file_content_with(root, location, _spliced(knowledge, location, section, line=line))


def _hash(text: str | None) -> str:
    from engine.coding.workspace.worktrees import text_hash
    return text_hash(text)


async def _store_and_show(services: ChatMemory, proposal_fields: dict, user_id, conversation_id, emit) -> dict:
    from engine.memory.proposals import KIND_KNOWLEDGE, attach_to_last_answer, proposal_card, proposal_store

    text = proposal_fields.pop("text")
    proposal = proposal_store(services).create(KIND_KNOWLEDGE, user_id, conversation_id, text, **proposal_fields)
    if conversation_id and emit is not None:
        await attach_to_last_answer(services, conversation_id, proposal_card(proposal), emit)
    return proposal


async def propose_generation(services: ChatContext, root: Path, user_id: str | None, conversation_id: str | None,
                             emit=None, model_name: str = "") -> dict | None:
    """Generates / refreshes the knowledge base and PROPOSES it (diff); None when nothing would change."""
    import asyncio

    root = Path(root).resolve()
    location = _location(services, root)
    generated = await generate_sections(services, root, model_name)
    current, updated = await asyncio.to_thread(build_generation, root, location, generated)
    if current == updated:
        return None
    label = _label(root, location)
    from engine.memory.proposals import KIND_KNOWLEDGE, PENDING, WITHDRAWN, proposal_store

    store = proposal_store(services)
    for old in store.list(user_id, PENDING, KIND_KNOWLEDGE):
        # Superseded by this newer generation; an /init draft (section "all" too) is another proposal and stays
        if old.get("project_root") == str(root) and old.get("section") == "all" and not old.get("init"):
            store.resolve(old["id"], WITHDRAWN)
    return await _store_and_show(services, {
        "text": f"Engineering knowledge of {root.name}", "section": "all", "target": str(knowledge_path(root, location)),
        "target_label": label, "project_root": str(root), "location": location, "new_content": updated,
        "base_hash": _hash(current), "diff": unified_diff(current, updated, label)[:60_000]}, user_id, conversation_id, emit)


async def propose_entry(services: ChatMemory, root: Path, section: str, text: str, user_id: str | None,
                        conversation_id: str | None, emit=None, reason: str = "") -> dict | None:
    """A Decisions / Incidents entry as a proposal (diff); None when already there or already proposed."""
    if section not in APPENDED_SECTIONS:
        raise ValueError(f"unknown section {section}")
    text = " ".join(str(text or "").split())[:400]
    if not text:
        return None
    root = Path(root).resolve()
    location = _location(services, root)
    if text in read_knowledge(root, location):
        return None
    from engine.memory.proposals import KIND_KNOWLEDGE, proposal_store

    if proposal_store(services).find_pending(user_id, KIND_KNOWLEDGE, text, project_root=str(root)) is not None:
        return None
    current, updated = with_entry(root, location, section, text)
    label = _label(root, location)
    return await _store_and_show(services, {
        "text": text, "section": section, "entry": True, "target": str(knowledge_path(root, location)),
        "target_label": label, "project_root": str(root), "location": location, "reason": reason,
        "diff": unified_diff(current, updated, label)[:20_000]}, user_id, conversation_id, emit)


def apply_knowledge_proposal(services: MemoryKnowledge, proposal_id: str, user_id: str | None,
                             text: str | None = None) -> dict:
    """Writes the confirmed proposal into the project (an entry may be edited first). KnowledgeError otherwise."""
    from engine.core.atomic_write import atomic_write
    from engine.core.i18n import msg
    from engine.memory.proposals import CONFIRMED, KIND_KNOWLEDGE, PENDING, proposal_store

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id or proposal.get("kind") != KIND_KNOWLEDGE:
        raise KnowledgeError(msg("Proposal not found"))
    if proposal.get("status") != PENDING:
        raise KnowledgeError(msg("This proposal is no longer pending ({status})", status=proposal.get("status")))
    root = Path(str(proposal.get("project_root") or ""))
    if not root.is_dir():
        raise KnowledgeError(msg("Project folder not found: {path}", path=root))
    location = str(proposal.get("location") or "file")
    target = knowledge_path(root, location)
    if proposal.get("entry"):
        entry = " ".join(str(text if text is not None and text.strip() else proposal.get("text") or "").split())
        if not entry:
            raise KnowledgeError(msg("The entry is empty"))
        current, updated = with_entry(root, location, str(proposal.get("section")), entry)
    else:
        current = _read(target, 2_000_000) if target.is_file() else None
        if _hash(current) != proposal.get("base_hash"):
            raise KnowledgeError(msg("{file} changed after the proposal: generate it again", file=proposal.get("target_label")))
        updated = str(proposal.get("new_content") or "")
    if store.resolve(proposal_id, CONFIRMED) is None:
        raise KnowledgeError(msg("This proposal is no longer pending ({status})", status="confirmed"))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, updated)
    except Exception:
        store.update(proposal_id, status=PENDING, resolved_at=None)
        raise
    return store.update(proposal_id, written=str(target)) or proposal


async def propose_from_turn(services: ChatMemory, loop, context, user_text: str, emit) -> list[dict]:
    """
    Decisions / Incidents worth remembering from a coding turn, as proposals (at most one card per kind):
    a strategy reset (the first approach failed: what was abandoned and why) and regressions found by the tests.
    """
    root = getattr(context, "project_root", None)
    if root is None or getattr(context, "agent_label", ""):
        return []
    created = []
    today = date.today().isoformat()
    request = " ".join(str(user_text or "").split())[:120]
    attempts = getattr(loop, "attempts", None)
    if attempts is not None and getattr(attempts, "resets", 0):
        reason = " ".join(str(getattr(attempts, "last_reason", "") or "repeated failures").split())[:200]
        text = f"{today}: while working on \"{request}\" the first approach was abandoned ({reason})."
        proposal = await propose_entry(services, root, "Decisions", text, context.user_id, context.conversation_id, emit,
                                       reason="strategy reset")
        if proposal:
            created.append(proposal)
    try:
        from engine.agents.review.evidence_port import collect_evidence
        evidence = collect_evidence(loop, verification=getattr(loop, "verification", None))
        regressions = list(evidence.regressions or [])
    except Exception:
        regressions = []
    if regressions:
        text = (f"{today}: a change for \"{request}\" broke {', '.join(regressions[:3])}"
                + (f" (+{len(regressions) - 3} more)" if len(regressions) > 3 else "") + ".")
        proposal = await propose_entry(services, root, "Incidents", text, context.user_id, context.conversation_id, emit,
                                       reason="regression found")
        if proposal:
            created.append(proposal)
    return created
