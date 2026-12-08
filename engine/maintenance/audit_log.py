"""
Log of the agent's actions (audit log).

Every execution of a tool is recorded: when, in which chat, for which user,
with which arguments, with which outcome (ok, error, denied), and who settled it when a permission step did
(decided_by, S2): "deny rule <rule> (<source>)", "allow rule ...", "ask rule ... -> user", "script callback", "user",
a grant... (engine/agents/loop/rule_check.audit_label). It makes it always possible to know what CarlEgid did on the
computer and which automatic decision let it. SEC-2: every row is also linked into a keyed hash chain beside the
database (audit_chain.py), so a row changed or deleted afterwards is found by the doctor. A temporary chat's rows are
not chained: they are removed with the chat (docs/TEMPORARY_CHAT.md).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.core.temporary_scope import keeps_nothing
from engine.storage.database import Database

logger = logging.getLogger(__name__)
MAX_ARGUMENTS_CHARS = 2000
MAX_SUMMARY_CHARS = 500
MAX_DECIDED_BY_CHARS = 300

OUTCOME_OK = "ok"
OUTCOME_ERROR = "error"
OUTCOME_DENIED = "denied"
# Outcomes written by earlier versions: database.py converts the old rows once, readers still accept them
LEGACY_OUTCOMES = {"eseguito": OUTCOME_OK, "errore": OUTCOME_ERROR, "negato": OUTCOME_DENIED}


def normalize_outcome(outcome: str) -> str:
    """Current name of an outcome (a row written by an earlier version may still carry the legacy name)."""
    return LEGACY_OUTCOMES.get(outcome, outcome)


class AuditLog:
    def __init__(self, database: Database):
        self._db = database

    def record(
        self,
        tool_name: str,
        arguments: dict,
        outcome: str,
        summary: str,
        conversation_id: str | None,
        user_id: str | None,
        agent: str | None = None,
        decided_by: str | None = None,
    ) -> None:
        # A secret the model put in the arguments (a token in a command, a password in a URL) never reaches the log
        # in clear (security review gap #9): the same masking as the tool outputs
        from engine.coding.verification.security.secret_scan import mask_secrets
        shown_arguments = mask_secrets(json.dumps(arguments, ensure_ascii=False)[:MAX_ARGUMENTS_CHARS])[0]
        shown_summary = mask_secrets((summary or "")[:MAX_SUMMARY_CHARS])[0]
        row = {"id": new_id(), "created_at": utc_now_iso(), "user_id": user_id, "conversation_id": conversation_id,
               "agent": agent, "tool": tool_name, "arguments": shown_arguments, "outcome": outcome,
               "summary": shown_summary, "decided_by": (decided_by or None) and decided_by[:MAX_DECIDED_BY_CHARS]}
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO audit_log (id, created_at, user_id, conversation_id, agent, tool, arguments, outcome, summary,
                   decided_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(row[name] for name in ("id", "created_at", "user_id", "conversation_id", "agent", "tool",
                                             "arguments", "outcome", "summary", "decided_by")),
            )
        if keeps_nothing():                            # a temporary chat's row goes with the chat (removal.delete_rows):
            return                                     # a chain line would name a removed row (audit_chain.verify)
        try:                                           # SEC-2: the row linked into the tamper-evident chain
            from engine.maintenance.audit_chain import link
            link(self._db, row)
        except (OSError, RuntimeError, ValueError) as exc:     # never fails the tool call; verify() will say so
            logger.warning("Audit row %s not chained: %s", row["id"], exc)

    def list(self, user_id: str | None, limit: int = 200, tool: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM audit_log WHERE user_id IS ?"
        params: list[Any] = [user_id]
        if tool:
            sql += " AND tool = ?"
            params.append(tool)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        return [{**dict(row), "outcome": normalize_outcome(row["outcome"])} for row in self._db.query(sql, tuple(params))]
