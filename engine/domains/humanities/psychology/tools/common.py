"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path

from engine.formats.health.privacy import mark_health_data
from engine.domains.humanities.psychology import SUPPORT_NOTE
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, finish, megabytes, readable_file
from engine.core.service_views import SettingsView


SAFE_ARGUMENTS = frozenset({"action", "scale", "case", "kind", "format", "proposal", "decision", "flag", "source",
                            "code", "query", "training_case", "reveal", "scope", "retention_days", "row",
                            "media", "export"})
MASK = "[health data: not logged]"


def _agent():
    from engine.domains.humanities.psychology.agent import AGENT
    return AGENT


def psychology_settings(settings):
    from engine.core.settings import PsychologySettings

    return getattr(settings, "psychology", None) or PsychologySettings()


def network_access(settings, user_id: str | None) -> bool:
    """DomainAgent.network_access: the owner listed this network user as a professional."""
    users = psychology_settings(settings).professional_users or []
    return bool(user_id) and str(user_id) in {str(u) for u in users}


def online_model(name: str) -> bool:
    """Ollama cloud models (name ending in "-cloud" / ":cloud") run on someone else's computer."""
    lowered = str(name or "").lower()
    return lowered.endswith("-cloud") or lowered.endswith(":cloud") or ":cloud-" in lowered


def _store(context: ToolContext):
    from engine.domains.humanities.psychology.store import CaseStore

    services: SettingsView = context.services
    return CaseStore(services.settings.paths.data_dir, context.user_id,
                     psychology_settings(services.settings).key_file)


def _finish(context: ToolContext, text: str, files: list[Path] | None = None, note: bool = True) -> ToolResult:
    if note:
        text = f"{text}\n\n{SUPPORT_NOTE}"
    return finish(context, text, files)


def _readable(raw: str, context: ToolContext) -> Path:
    services: SettingsView = context.services
    return readable_file(raw, context,
                         max_bytes=megabytes(psychology_settings(services.settings).max_file_mb),
                         too_large="{name} is larger than psychology.max_file_mb")


class _PsychTool(DomainTool):
    group = "health"
    owner_only = False                 # the agent decides who may run it: the owner and psychology.professional_users
    patient_data = True                # False only for psych_reference

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        """Patient answers, transcripts, notes and file names never reach CarlEgid's general audit log."""
        return {key: (value if key in SAFE_ARGUMENTS else MASK) for key, value in (arguments or {}).items()}

    def audit_summary(self, result: ToolResult) -> str:
        """Clinical results stay out of CarlEgid's general audit log (the case store keeps its own, encrypted)."""
        return "result withheld: health data" if result.ok else "error (details withheld: health data)"

    def gate(self, context: ToolContext, need_declaration: bool = True) -> str:
        """"" when this call may go on; otherwise the refusal."""
        services: SettingsView = context.services
        settings = services.settings
        if context.restricted and not network_access(settings, context.user_id):
            return "the clinical psychology tools are reserved to the owner and the professionals the owner listed"
        if self.patient_data:
            from engine.formats.medical_imaging.health import remote_chat_model

            # a cloud model, or an Ollama server that is not on this computer / its local network (ollama.base_url)
            remote = "online model" if online_model(context.model_name) else remote_chat_model(settings,
                                                                                               context.model_name)
            if remote:
                return ("patient data are never sent to an online model (" + remote + "): switch this chat to a "
                        "model that runs here, then ask again")
        if need_declaration:
            try:
                declared = _store(context).declaration(context.conversation_id)
            except Exception as exc:
                return f"the encrypted case store cannot be opened: {exc}"
            if not declared:
                return ("no professional declaration in this chat: ask the user whether they are a qualified "
                        "professional (psychologist / psychiatrist), then psych_session action=declare with their "
                        "name, profession and optional registration number. Until then only general "
                        "psychoeducation (psych_reference) is available.")
        return ""

    def mark(self, context: ToolContext) -> None:
        mark_health_data(context, source="clinical psychology data")

    def case_with(self, context: ToolContext, case_id: str, scope: str) -> tuple[object, dict]:
        """The store and the case, checked against the patient's consent for `scope`."""
        from engine.domains.humanities.psychology.store import StoreError

        store = _store(context)
        if not case_id:
            raise StoreError("give the case id (psych_session action=status lists the cases)")
        case = store.get(case_id)
        consent = store.consent(case)
        if scope not in (consent.get("scope") or []):
            raise StoreError(f"the patient's consent for case {case_id} does not cover {scope!r} (consented: "
                             f"{', '.join(consent.get('scope') or []) or 'nothing'}): no analysis without consent. "
                             "Record the updated consent first (psych_session action=consent).")
        return store, case


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _risk_flag(context: ToolContext, store, case_id: str, signs: list[dict], items: list[dict]) -> str:
    """Stores a risk flag in the session (when there is a case) and returns the alert block."""
    from engine.domains.humanities.psychology import risk

    services: SettingsView = context.services
    text = risk.alert(signs, list(psychology_settings(services.settings).emergency_numbers), items)
    if text and store is not None and case_id:
        categories = sorted({s["category"] for s in signs} | {i["category"] for i in items})
        flag = store.add(case_id, context.conversation_id, "risk",
                         {"categories": categories, "signs": signs[:20], "scale_items": items},
                         audit_detail="risk flagged: " + ", ".join(categories))
        text += f"\n(flag {flag['id']} stored in case {case_id}: only the professional's review records an outcome)"
    return text
