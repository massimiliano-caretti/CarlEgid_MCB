"""
A pause of a script's graph (carlegid_sdk.graph, PC-6.2) decided through CarlEgid's permission path.

A graph built with the SDK runs in the script; when it reaches a step marked for a human decision it asks here
(POST /api/graphs/interrupt). The question becomes a permission dialog of the graph's chat, through the same
PermissionManager.request() as every tool call, always asked (always_ask: no full access, chat grant, rule, hook,
guardian or scope approves it, and nothing of the answer is remembered for later calls). Its answer is

  allow_once (any allowing decision)  the step goes on; the dialog's content {"edits": {...}} are the state changes
                                      the person made (validated by the SDK against the graph's state schema)
  deny                                the step is refused; content {"reason": "..."} optional

A dialog nobody answered (it expired, the chat was stopped, the person is away: the away desk holds it for his
return card) is NO decision: the graph stays paused and resumes later, it is never taken as a refusal. A held pause
the person approved on the return card is approved when the graph asks it again (the same run, step and state). The decision is written to the
audit log (tool "graph_interrupt", agent "graph", decided_by who settled it). The approval covers the pause only:
every tool call of the steps that follow keeps its own policy and dialogs.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from engine.core import stream_events
from engine.core.i18n import msg
from engine.security.permissions.away_hold import BATCH
from engine.security.permissions.permission_manager import ALLOW_ONCE, ALLOWING_DECISIONS, DENY, EventEmitter

if TYPE_CHECKING:
    from engine.core.service_views.groups import PermissionsSandbox

logger = logging.getLogger(__name__)

PERMISSION_TOOL = "graph_interrupt"          # the name the dialog, the audit log and the stream carry
AGENT_LABEL = "graph"
WHEN = ("before", "after")
MAX_STATE_CHARS = 20_000                     # the state shown in the dialog (the SDK sends at most this much)
MAX_CONTENT_CHARS = 20_000                   # the edits a decision may carry
RESULT_EVENT = "graph_decision"


# --------------------------------------------------------------------------- #
# The dialog
# --------------------------------------------------------------------------- #

def dialog_arguments(graph: str, run_id: str, node: str, when: str, question: str, state: dict,
                     editable: list[str]) -> dict[str, Any]:
    """What the dialog shows (and the audit log keeps, without the state)."""
    return {"graph": graph, "run_id": run_id, "node": node, "when": when, "question": question,
            "editable": list(editable), "state": state}


def summary_of(graph: str, node: str, when: str, question: str) -> str:
    if when == "after":
        return msg("Graph {graph}: review the result of step {node}. {question}", graph=graph, node=node,
                   question=question)
    return msg("Graph {graph}: approve step {node} before it runs. {question}", graph=graph, node=node,
               question=question)


def _content(report: dict) -> dict:
    """The dialog's content, when it is a small JSON object; anything else is dropped (logged)."""
    content = report.get("content")
    if not isinstance(content, dict):
        return {}
    try:
        if len(json.dumps(content, ensure_ascii=False)) <= MAX_CONTENT_CHARS:
            return content
    except (TypeError, ValueError):
        pass
    logger.warning("Graph interrupt: the decision's content was dropped (not a small JSON object)")
    return {}


async def decide(services: PermissionsSandbox, conversation_id: str, user_id: str | None, arguments: dict[str, Any],
                 emit: EventEmitter) -> stream_events.StreamEvent:
    """Opens the dialog, waits for its answer and returns the graph_decision event (also written to the audit log)."""
    summary = summary_of(arguments["graph"], arguments["node"], arguments["when"], arguments["question"])
    report: dict[str, Any] = {}
    allowed = await services.permissions.request(conversation_id, PERMISSION_TOOL, arguments, summary, emit,
                                                 always_ask=True, report=report)
    answered = bool(report.get("answered"))
    decision = str(report.get("decision") or "")
    if allowed and report.get("by") == BATCH:                   # approved on the away return card (SG-9)
        answered, decision = True, ALLOW_ONCE
    if allowed and decision not in ALLOWING_DECISIONS:          # settled without a dialog: never expected here
        allowed, answered = False, False
    result = {"allowed": bool(allowed and answered), "answered": answered,
              "decision": decision if answered else "", "by": str(report.get("by") or ""),
              "content": _content(report) if answered else {}}
    if answered and not allowed and decision != DENY:
        result["decision"] = DENY
    _audit(services, conversation_id, user_id, arguments, summary, result)
    return stream_events.StreamEvent(RESULT_EVENT, result)


def _audit(services: PermissionsSandbox, conversation_id: str, user_id: str | None, arguments: dict, summary: str, result: dict) -> None:
    """The decision in the audit log (a log error never changes the answer)."""
    from engine.maintenance.audit_log import OUTCOME_DENIED, OUTCOME_OK

    audit = getattr(services, "audit", None)
    if audit is None:
        return
    shown = {key: value for key, value in arguments.items() if key != "state"}
    outcome = OUTCOME_OK if result["allowed"] else OUTCOME_DENIED
    try:
        audit.record(PERMISSION_TOOL, shown, outcome, summary, conversation_id, user_id, AGENT_LABEL,
                     decided_by=result["by"] or None)
    except Exception as exc:
        logger.warning("Audit log not updated for a graph interrupt: %s", exc)
