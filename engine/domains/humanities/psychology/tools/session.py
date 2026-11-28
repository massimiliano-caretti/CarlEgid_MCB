"""The PsychSessionTool tool."""

from __future__ import annotations

import asyncio

from engine.core.i18n import msg
from engine.domains.humanities.psychology import LEGAL_NOTE
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.humanities.psychology.tool_schemas import (
    OFFLINE_REPLACING, SCOPES,
    SESSION_DESCRIPTION, SESSION_OPERATIONS, SESSION_SCHEMA)

from engine.domains.humanities.psychology.tools.common import _PsychTool, _finish, _require, _store


# --------------------------------------------------------------------------- #
# Session: declaration, consent, decisions, retention
# --------------------------------------------------------------------------- #

CONFIRMED_ACTIONS = ("consent", "decide", "risk_review", "delete_case")


class PsychSessionTool(_PsychTool):
    name = "psych_session"
    read_only = False
    description = SESSION_DESCRIPTION
    input_schema = SESSION_SCHEMA
    operations = SESSION_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE_REPLACING

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        # the patient's consent, the professional's decisions and deletions: always the user's explicit OK
        return str(arguments.get("action") or "") in CONFIRMED_ACTIONS

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "")
        if action == "consent":
            return msg("Record the patient's informed consent (analysis of: {scope}; retention {days} days, 0 = until "
                       "you delete it). Confirm only if the patient agreed.",
                       scope=", ".join(arguments.get("scope") or []) or "-",
                       days=int(arguments.get("retention_days") or 0))
        if action == "decide":
            return msg("Record your decision on the proposed diagnosis: {decision}",
                       decision=str(arguments.get("decision") or ""))
        if action == "risk_review":
            return msg("Record your review of a risk flag (the flag stays in the case history)")
        if action == "delete_case":
            return msg("Move the case {case} to CarlEgid's trash (restorable from the Trash view)",
                       case=str(arguments.get("case") or ""))
        return super().permission_summary(arguments)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology.store import StoreError

        action = str(arguments.get("action") or "")
        refusal = self.gate(context, need_declaration=action not in ("status", "declare"))
        if refusal:
            return ToolResult.failure(refusal)
        problem = _require(context, ["cryptography"])
        if problem:
            return ToolResult.failure(problem)
        store = _store(context)
        try:
            return await asyncio.to_thread(self._act, action, arguments, context, store)
        except StoreError as exc:
            return ToolResult.failure(str(exc))

    def _act(self, action: str, arguments: dict, context: ToolContext, store) -> ToolResult:
        chat = context.conversation_id
        if action == "status":
            declared = store.declaration(chat)
            return _finish(context, to_json({"professional_declared_in_this_chat": declared or False,
                                           "cases": store.cases() if declared else "hidden until declared"}))
        if action == "declare":
            name, profession = str(arguments.get("name") or "").strip(), str(arguments.get("profession") or "")
            if not name or not profession.strip():
                return ToolResult.failure("the declaration needs the professional's name and profession")
            declaration = store.declare(chat, name, profession, str(arguments.get("registration") or ""))
            return _finish(context, f"Declaration recorded for this chat (audited): {to_json(declaration)}\n\n"
                                    f"{LEGAL_NOTE}\n\nData: cases are kept only on this computer, encrypted; the key "
                                    "is psychology.key_file (keep a copy: without it the cases cannot be read).")
        self.mark(context)
        if action == "consent":
            scope = [s for s in arguments.get("scope") or [] if s in SCOPES]
            if not scope:
                return ToolResult.failure(f"the consent must say what may be analysed: {', '.join(SCOPES)}")
            consent = {"scope": scope, "how_kept": str(arguments.get("how_kept") or
                                                        "encrypted on this computer, professional-only access"),
                       "retention_days": int(arguments.get("retention_days") or 0),
                       "confirmed_by": (store.declaration(chat) or {}).get("name", "")}
            if arguments.get("case"):
                case = store.add_consent(str(arguments["case"]), consent, chat)
                return _finish(context, f"Consent updated for case {case['id']}: {', '.join(scope)}.")
            case = store.create_case(str(arguments.get("label") or "case"), consent, chat)
            return _finish(context, f"Case {case['id']} ({case['label']}) created with the patient's consent to "
                                    f"analyse: {', '.join(scope)}.")
        if action == "decide":
            proposal = store.decide(str(arguments.get("case") or ""), str(arguments.get("proposal") or ""),
                                    str(arguments.get("decision") or ""), str(arguments.get("text") or ""), chat)
            return _finish(context, f"Decision recorded: {proposal['decision']['decision']} "
                                    f"({proposal.get('code', '')} {proposal.get('title', '')}).")
        if action == "risk_review":
            text = str(arguments.get("text") or "").strip()
            if not text:
                return ToolResult.failure("the review needs the professional's own note")
            store.review_risk(str(arguments.get("case") or ""), str(arguments.get("flag") or ""), text, chat)
            return _finish(context, "The professional's risk review is recorded; the flag stays in the history.")
        if action == "retention":
            return _finish(context, to_json({"past_retention": store.overdue(),
                                           "note": "nothing is deleted automatically: delete_case moves a case to "
                                                   "CarlEgid's trash only on the professional's confirmation"}))
        if action == "delete_case":
            from engine.storage.trash import Trash

            case_id = str(arguments.get("case") or "")
            store.get(case_id)                                  # unknown ids fail here
            entry = Trash.for_services(context.services).keep(store.case_path(case_id), reason="psychology case "
                                                              "deleted by the professional", conversation_id=chat,
                                                              source="psych_session")
            if entry is None:
                return ToolResult.failure("the case could not be moved to the trash: it was left where it is")
            store.audit("case moved to the trash", chat, case_id)
            return _finish(context, f"Case {case_id} moved to CarlEgid's trash (restorable from the Trash view).")
        if action == "audit":
            return _finish(context, to_json(store.audit_entries()))
        return ToolResult.failure(f"unknown action {action!r}")
