"""
Tools of the "psychology" domain agent (engine/domains/humanities/psychology/agent.py; the logic is in engine/domains/humanities/psychology).
They exist only in the agent's runs: the main loop never sees them.

  psych_reference  read-only, no patient data: the scales (catalogue, patient-facing items), ICD-11 lookup, the
                   fictional training cases and their evaluation. Available without the professional's declaration
                   (general psychoeducation and training).
  psych_session    the gates and decisions: status, declare (the professional: name, profession, registration; per
                   chat, audited; shows the legal note), consent (the patient's informed consent: what may be
                   analysed, how data are kept, retention; creates the case), decide (the professional confirms /
                   corrects / rejects a proposed diagnosis), risk_review, retention, delete_case (to CarlEgid's
                   trash), audit
  psych_scale      scores a scale from answers or from a questionnaire export (CSV / Excel), stores it in the case
  psych_criteria   criteria mapping with verbatim evidence check and threshold rule; propose (a PROPOSED diagnosis
                   with confidence, uncertainty and differentials, pending the professional's decision)
  psych_risk       risk screen of a transcript / notes: alert with the emergency numbers, the session flagged
  psych_observe    measurable behaviour from a session video (MediaPipe, sandboxed helper) or recording (voice)
  psych_case       trend (SVG chart), report drafts (Markdown / DOCX), anonymised research export (CSV), FHIR export

The gates, in every call that touches a patient: (1) the professional declared themselves in THIS chat, otherwise
only psych_reference works; (2) the case exists with the patient's consent covering what is analysed (no covert
analysis); (3) outputs are proposals for the professional. Health data rule: every call that reads or writes patient
data marks the chat as holding health data (engine/formats/health/privacy.py), so nothing derived from it leaves this computer
without an explicit approval; patient data are refused when the chat's model is an online (cloud) model; the
arguments and results are masked in CarlEgid's audit log (redact_arguments, audit_summary) and the clinical audit is
the encrypted one of the case store. Owner only, plus the network users listed in psychology.professional_users (their own cases only).
"""

from __future__ import annotations

# Split by responsibility into: common, case, criteria, observe, reference, risk, scale, session. Every name of the
# old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.formats.health.privacy": ("mark_health_data",),
    "engine.domains.humanities.psychology": ("LEGAL_NOTE", "SUPPORT_NOTE"),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult"),
    "engine.domains.framework.domain_tool": ("DomainTool", "finish", "megabytes", "readable_file", "to_json"),
    "engine.domains.humanities.psychology.tool_schemas": (
        "CASE_DESCRIPTION", "CASE_OPERATIONS", "CASE_SCHEMA", "CRITERIA_DESCRIPTION", "CRITERIA_OPERATIONS",
        "CRITERIA_SCHEMA", "OBSERVE_DESCRIPTION", "OBSERVE_SCHEMA", "OFFLINE_APPEND", "OFFLINE_READ",
        "OFFLINE_REPLACING", "REFERENCE_DESCRIPTION", "REFERENCE_OPERATIONS", "REFERENCE_SCHEMA", "RISK_DESCRIPTION",
        "RISK_SCHEMA", "SCALE_DESCRIPTION", "SCALE_SCHEMA", "SCOPES", "SESSION_DESCRIPTION", "SESSION_OPERATIONS",
        "SESSION_SCHEMA",
    ),
    "engine.tools.media.subtitles": ("unique_output",),
    "engine.domains.humanities.psychology.tools.common": (
        "MASK", "SAFE_ARGUMENTS", "_PsychTool", "_agent", "_finish", "_readable", "_require", "_risk_flag", "_store",
        "network_access", "online_model", "psychology_settings",
    ),
    "engine.domains.humanities.psychology.tools.case": ("PsychCaseTool",),
    "engine.domains.humanities.psychology.tools.criteria": ("PsychCriteriaTool", "_dsm_available"),
    "engine.domains.humanities.psychology.tools.observe": (
        "AUDIO", "HELPER", "OBSERVE_MARKER", "PsychObserveTool", "VIDEO", "_safe_stem",
    ),
    "engine.domains.humanities.psychology.tools.reference": ("PsychReferenceTool",),
    "engine.domains.humanities.psychology.tools.risk": ("PsychRiskTool",),
    "engine.domains.humanities.psychology.tools.scale": ("PsychScaleTool", "_table_rows"),
    "engine.domains.humanities.psychology.tools.session": ("CONFIRMED_ACTIONS", "PsychSessionTool"),
}, modules=("asyncio", "json"))
