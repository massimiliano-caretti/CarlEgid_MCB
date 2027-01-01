"""
What a permission dialog of a replay gets (SG-4), chosen when the replay starts:

  ask               (the default) the person answers the dialog in the new chat, as in any turn
  same_as_original  the original turn's outcome for the same action (tool + arguments) is re-applied: it ran there ->
                    allowed once here, it was refused there -> refused; anything new is refused, and noted

IRREVERSIBLE actions are never replayed unless the person allowed them for this replay (allow_irreversible): the
outward actions full access never approves (permission_manager.EXTERNAL_TOOLS: sending an e-mail, a push, a pull
request, a calendar write, a scheduled task, a message to an external agent), package installs, and every explicit
confirmation (the destructive guard's "destructive" dialogs: deleting or overwriting files, a purchase, a booking, a
send or a log-in in the browser or on the desktop). Without allow_irreversible they are refused at once. With it, an
outward action or an install follows the policy; an explicit confirmation is ALWAYS left to the person (the guard's
rule: never confirmed automatically, so in same_as_original it waits for the person like in "ask").

Every replay request also carries {"ask": the outward tools} as its permission rules (request_rules.py): a dialog is
shown for them even where the settings made one "auto", so this policy always sees them. Nothing is removed from the
turn's tools (the replay offers the model the same tools as the original turn).
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.agents.runs.task_store.common import action_signature
from engine.security.permissions.permission_manager import (ALLOW_ONCE, DENY, EXTERNAL_TOOLS, INSTALL_FIELD,
                                                            INSTALL_TOOL)

ASK, SAME_AS_ORIGINAL = "ask", "same_as_original"
POLICIES = (ASK, SAME_AS_ORIGINAL)
# Reasons of a decision (the record's codes, translated by the interface's card)
LEFT_TO_PERSON = "left_to_person"                  # the person answers the dialog
REAPPLIED = "reapplied"                            # the original turn's outcome
NEW_DENIED = "new_denied"                          # not in the original turn: refused
IRREVERSIBLE_REFUSED = "irreversible_refused"      # irreversible and not allowed for this replay
CONFIRMATION_LEFT = "confirmation_left"            # an explicit confirmation: always the person's


@dataclass(frozen=True)
class Decision:
    """What the replay does with one dialog: answer it (decision) or leave it to the person (decision None)."""

    tool: str
    decision: str | None
    reason: str
    irreversible: str = ""                          # "outward" | "install" | "confirmation" | ""

    def note(self) -> dict:
        return {"tool": self.tool, "decision": self.decision or "", "reason": self.reason,
                "irreversible": self.irreversible}


def request_rules() -> dict[str, list[str]]:
    """The permission rules every replay request carries: the outward tools always show their dialog."""
    return {"ask": sorted(EXTERNAL_TOOLS)}


def irreversible_kind(event: dict) -> str:
    """"confirmation" | "outward" | "install" for a dialog that cannot be taken back, "" otherwise."""
    if event.get("destructive"):
        return "confirmation"
    tool = str(event.get("tool") or "")
    if tool in EXTERNAL_TOOLS:
        return "outward"
    if event.get(INSTALL_FIELD) or tool == INSTALL_TOOL:
        return "install"
    return ""


def decide(event: dict, policy: str, allow_irreversible: bool, allowed: set[str], denied: set[str]) -> Decision:
    """The decision for one permission_request event of the replay (module docstring)."""
    tool = str(event.get("tool") or "")
    kind = irreversible_kind(event)
    if kind and not allow_irreversible:
        return Decision(tool, DENY, IRREVERSIBLE_REFUSED, kind)
    if kind == "confirmation":
        return Decision(tool, None, CONFIRMATION_LEFT, kind)
    if policy != SAME_AS_ORIGINAL:
        return Decision(tool, None, LEFT_TO_PERSON, kind)
    signature = action_signature(tool, event.get("arguments") or {})
    if signature in allowed:
        return Decision(tool, ALLOW_ONCE, REAPPLIED, kind)
    if signature in denied:
        return Decision(tool, DENY, REAPPLIED, kind)
    return Decision(tool, DENY, NEW_DENIED, kind)
