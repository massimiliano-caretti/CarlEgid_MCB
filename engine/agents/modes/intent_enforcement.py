"""
What the Intent Contract of a turn ENFORCES, decided before the first request of
the turn (prompt-cache contract: the tool list and the turn note are fixed there).

  read-only turn   the user asked not to change anything ("explain only", "don't change anything", "propose first"):
                   the contract's read_only flag. The loop gets the read-only tools only (the rules of "Plan first",
                   engine/agents/modes/plan_mode.py) and the turn runs with ToolContext.plan_mode set, so every writing tool
                   is refused at run time too (also tools enabled later with find_tools, and in sub-agents); the
                   turn note gets READ_ONLY_TURN_NOTE. The detector is conservative: nothing is restricted unless
                   read_only is True, and nothing at all changes with agent.intent_contract off. The next turn has
                   its own contract ("ok, do it" is not read-only).
  external tools   EXTERNAL_TOOLS act outside this computer or cannot be taken back (engine/security/permissions/
                   permission_manager.py: full access / "approve all" never approves them while
                   agent.confirm_external_actions is on).
  intent card      long tasks show once, at the start of the turn, what was understood (attachment kind "intent").
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from engine.agents.modes.plan_mode import plan_tools
from engine.core.service_views import ToolCatalogue
from engine.tools.framework.base import plan_mode_allows

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool

logger = logging.getLogger(__name__)

# Model-facing (English): one line of the turn note of a read-only turn
READ_ONLY_TURN_NOTE = ("The user asked not to change anything: read-only tools only; propose changes in the answer.")
# Result of a writing tool called in a read-only turn (model-facing)
READ_ONLY_REFUSAL = (
    "the tool {name} is not available in this turn: the user asked not to change anything, so only read-only tools "
    "(read, search, list, web reading) can be used. Do not try to change anything now: answer, and describe the "
    "changes you would propose; the user can ask you to make them in the next message."
)

# Card of long tasks: deep / heavy effort, or this many requirements, or this many files named in the request
CARD_KIND = "intent"
CARD_MIN_REQUIREMENTS = 4
CARD_MIN_FILES = 3


def contract_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "intent_contract", True))


def read_only_turn(settings: Any, request_text: str, *, plan_turn: bool, plan_approved: bool, has_tools: bool) -> bool:
    """
    Whether the turn's contract is read-only: exactly the read_only field build_contract() gives the request
    (detectors.read_only_of), decided before the first request. Never in "Plan first" turns (already read-only),
    never when an approved plan is carried out (the user approved the changes), never with the contract off.
    """
    if plan_turn or plan_approved or not has_tools or not contract_enabled(settings):
        return False
    try:
        from engine.agents.intent.detectors import read_only_of
        return bool(read_only_of(request_text or ""))
    except Exception as exc:                          # a help: when in doubt nothing is restricted
        logger.warning("Read-only intent not detected: %s", exc)
        return False


def read_only_tools(services: ToolCatalogue, tools: list["Tool"], computer_access: bool, *, coding: bool,
                    allowed: set[str] | None = None) -> list["Tool"]:
    """
    Tools of a read-only turn. Coding turns get the exploration set of "Plan first" (plan_tools); other turns keep
    only the read-only tools chosen for the request (fewer tool schemas, shorter prompt) and the plan-safe ones
    (delegate_task: its sub-agents inherit the plan mode). `allowed` limits the names
    (assistant with its own tools, fixed tools of a bridge).
    """
    if coding:
        return plan_tools(services, tools, computer_access, allowed=allowed)
    return [tool for tool in tools if plan_mode_allows(tool) and (allowed is None or tool.name in allowed)]


def refusal_for(context: Any, name: str) -> str | None:
    """The refusal text of a non-read-only call in a read-only turn (None: not a read-only intent turn)."""
    return READ_ONLY_REFUSAL.format(name=name) if getattr(context, "read_only_request", False) else None


def wants_intent_card(contract: Any, effort: str, request_text: str) -> bool:
    """Long task: a contract AND (deep / heavy effort OR >= 4 requirements OR >= 3 files named in the request)."""
    if contract is None:
        return False
    if effort in ("deep", "heavy"):
        return True
    requirements = getattr(contract, "requirements", None)
    if requirements is not None and len(getattr(requirements, "items", None) or []) >= CARD_MIN_REQUIREMENTS:
        return True
    try:
        from engine.agents.modes.requirements import files_in
        return len(files_in(request_text or "")) >= CARD_MIN_FILES
    except Exception:
        return False


def intent_card(contract: Any, card_id: str) -> dict:
    """File-less attachment {"kind": "intent", ...} (IntentContract.card when available)."""
    card = getattr(contract, "card", None)
    if callable(card):
        return card(card_id)
    return {"id": card_id, "kind": CARD_KIND, "name": CARD_KIND, "goal": getattr(contract, "goal", ""),
            "action": getattr(contract, "action", ""), "constraints": list(getattr(contract, "constraints", []) or []),
            "assumptions": list(getattr(contract, "assumptions", []) or []),
            "unknowns": list(getattr(contract, "unknowns", []) or []),
            "format": getattr(contract, "answer_format", None) or ""}
