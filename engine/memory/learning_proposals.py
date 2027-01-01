"""
Proposals for what CarlEgid would learn by itself from a coding turn.

A script that solved the task (a candidate skill) and the workflow of a verified turn (a candidate example for
later turns) are PROPOSED on a card attached to the answer, never saved silently: the user confirms or dismisses
(engine/api/routes/knowledge/proposals.py). Explicit requests stay immediate: the save_skill tool, "remember this as a
skill", the automations (they call services.skills.save directly).
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.i18n import msg
from engine.memory.proposals import CONFIRMED, PENDING, attach_to_last_answer, proposal_card, proposal_store
from engine.core.service_views import ChatMemory


logger = logging.getLogger(__name__)

KIND_SKILL, KIND_WORKFLOW = "skill", "workflow"
LEARNING_KINDS = (KIND_SKILL, KIND_WORKFLOW)
MAX_CODE_CHARS = 20_000


class LearningProposalError(Exception):
    pass


async def propose_skill(services: ChatMemory, conversation_id: str | None, user_id: str | None, name: str,
                        description: str, code: str, emit, language: str = "python") -> dict | None:
    """A card "Save this script as a skill?" (none when the same skill is already proposed)."""
    store = proposal_store(services)
    name = " ".join((name or "").split())[:80]
    if not name or not code.strip() or store.find_pending(user_id, KIND_SKILL, name):
        return None
    proposal = store.create(KIND_SKILL, user_id, conversation_id, name, description=(description or "")[:300],
                            code=code[:MAX_CODE_CHARS], language=language)
    await attach_to_last_answer(services, conversation_id, proposal_card(proposal), emit)
    return proposal


async def propose_workflow(services: ChatMemory, conversation_id: str | None, user_id: str | None, run_id: str | None,
                           request: str, steps: list[str], model: str, embedding_model: str, embedding: list[float],
                           emit) -> dict | None:
    """A card "Remember how this was done?" with the compact steps of the verified turn."""
    store = proposal_store(services)
    text = " ".join((request or "").split())[:300]
    if not text or not steps or store.find_pending(user_id, KIND_WORKFLOW, text):
        return None
    proposal = store.create(KIND_WORKFLOW, user_id, conversation_id, text, run_id=run_id, request=request[:2000],
                            steps=list(steps)[:40], model=model, embedding_model=embedding_model, embedding=list(embedding))
    await attach_to_last_answer(services, conversation_id, proposal_card(proposal), emit)
    return proposal


async def confirm_learning_proposal(services: ChatMemory, proposal_id: str, user_id: str | None,
                                    text: str | None = None) -> dict:
    """Saves the proposed skill or workflow example (text: an edited name / request); the proposal becomes confirmed."""
    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id or proposal.get("kind") not in LEARNING_KINDS:
        raise LearningProposalError(msg("Proposal not found"))
    if proposal.get("status") != PENDING:
        raise LearningProposalError(msg("This proposal is no longer pending ({status})", status=proposal.get("status")))
    title = " ".join(str(text if text is not None and text.strip() else proposal.get("text") or "").split())
    if store.resolve(proposal_id, CONFIRMED) is None:          # double click / another tab: only one save
        raise LearningProposalError(msg("This proposal is no longer pending ({status})", status="confirmed"))
    try:
        if proposal["kind"] == KIND_SKILL:
            skill = await services.skills.save(title, str(proposal.get("description") or title)[:300],
                                               str(proposal.get("code") or ""), user_id,
                                               language=str(proposal.get("language") or "python"))
            store.update(proposal_id, text=title, skill_id=(skill or {}).get("id"))
        else:
            from engine.agents.tool_choice.workflow_examples import WorkflowExampleStore

            example_id = WorkflowExampleStore(services.database).add(
                user_id, proposal.get("conversation_id"), proposal.get("run_id"), str(proposal.get("request") or title),
                list(proposal.get("steps") or []), str(proposal.get("model") or ""), str(proposal.get("embedding_model") or ""),
                list(proposal.get("embedding") or []))
            store.update(proposal_id, text=title, example_id=example_id)
    except Exception:
        store.update(proposal_id, status=PENDING, resolved_at=None)
        raise
    return store.get(proposal_id) or proposal


def is_learning_proposal(proposal: dict[str, Any] | None) -> bool:
    return bool(proposal) and proposal.get("kind") in LEARNING_KINDS
