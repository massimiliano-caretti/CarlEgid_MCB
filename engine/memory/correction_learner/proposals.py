"""The user's answer to a rule proposal: confirmed or dismissed."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from engine.core.service_views import MemoryKnowledge
from engine.memory.correction_learner.common import ORIGIN_CONFIRMED
from engine.memory.correction_learner.rules import feedback_content, save_feedback
from engine.memory.correction_learner.signals import heuristic_rule

if TYPE_CHECKING:
    from engine.memory.correction_learner.rules import LearnedRule


# --------------------------------------------------------------------------- #
# Confirmation of a rule proposal (API: Save / Edit / Dismiss of the card)
# --------------------------------------------------------------------------- #

class ProposalError(ValueError):
    """Error to show to the user (created with msg())."""


async def confirm_rule_proposal(services: MemoryKnowledge, proposal_id: str, user_id: str | None,
                                text: str | None = None) -> LearnedRule:
    """Saves the proposed (or edited) rule as a feedback memory with origin "confirmed"."""
    from engine.core.i18n import msg
    from engine.memory.proposals import CONFIRMED, KIND_RULE, PENDING, proposal_store

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id or proposal.get("kind") != KIND_RULE:
        raise ProposalError(msg("Proposal not found"))
    if proposal.get("status") != PENDING:
        raise ProposalError(msg("This proposal is no longer pending ({status})", status=proposal.get("status")))
    rule = " ".join(str(text if text is not None and text.strip() else proposal.get("text") or "").split())
    if not rule:
        raise ProposalError(msg("The rule is empty"))
    rule = heuristic_rule(rule)
    project_scope = proposal.get("scope") == "project" and proposal.get("project_root")
    label = proposal.get("project_label") or Path(str(proposal.get("project_root") or "")).name
    scope = f"project {label} ({proposal['project_root']})" if project_scope else ""
    description = f"[project {label}] {rule}" if project_scope else rule
    if store.resolve(proposal_id, CONFIRMED) is None:          # double click / another tab: only one save
        raise ProposalError(msg("This proposal is no longer pending ({status})", status="confirmed"))
    try:
        learned = await save_feedback(services.long_term_memory, rule,
                                      feedback_content(rule, str(proposal.get("why") or ""), str(proposal.get("how") or ""),
                                                       scope, origin=ORIGIN_CONFIRMED),
                                      user_id, proposal.get("conversation_id"), description,
                                      actor="proposal")              # history.ACTOR_PROPOSAL (P32)
    except Exception:
        store.update(proposal_id, status=PENDING, resolved_at=None)
        raise
    store.update(proposal_id, memory_id=learned.memory["id"], text=rule)
    return learned


def dismiss_proposal(services: MemoryKnowledge, proposal_id: str, user_id: str | None) -> dict:
    from engine.core.i18n import msg
    from engine.memory.proposals import DISMISSED, proposal_store

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id:
        raise ProposalError(msg("Proposal not found"))
    return store.resolve(proposal_id, DISMISSED) or proposal
