"""
The health agent's main-loop tools (health.md `main_tools`, I217 M2 g): health_red_flags and health_units, and the
base class and helpers every health tool shares (engine/domains/everyday/health/tools.py imports them from here).
Kept apart so that creating the main-loop tools at startup imports this module only, not the lab, import, trend,
medicine, calendar and visit tools; the triage and the unit rules are imported when a tool runs.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.health import tool_schemas as ts
from engine.domains.framework import dependencies
from engine.domains.framework.domain_tool import DomainTool, finish
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, mark_health_data
from engine.tools.files.files import is_sensitive_path
from engine.tools.framework.base import ToolContext, ToolResult
from engine.core.service_views import SettingsView

READING_KEYS = ("systolic", "diastolic", "glucose", "glucose_mmol", "spo2", "temperature", "pulse")
SAFE_ARGUMENTS = {"action", "target", "unit", "chart", "ocr", "dry_run", "section", "country", "months", "sex"}
WITHHELD = "[withheld: health data]"


def _agent():
    from engine.domains.everyday.health.agent import AGENT
    return AGENT


def health_settings(settings):
    from engine.core.settings import HealthSettings

    return getattr(settings, "health", None) or HealthSettings()


def online_model_reason(context: ToolContext) -> str:
    """Why the model of this run is not on this computer ("" = it is local / on the local network)."""
    from engine.formats.medical_imaging.health import remote_chat_model
    from engine.domains.humanities.psychology.tools import online_model

    if online_model(context.model_name):
        return f"the model {context.model_name} is an online (cloud) model"
    services: SettingsView = context.services
    return remote_chat_model(services.settings, context.model_name)


def _record(context: ToolContext):
    from engine.formats.health.records import HealthRecord

    services: SettingsView = context.services
    return HealthRecord(services.settings.paths.data_dir, context.user_id,
                        health_settings(services.settings).key_file)


def _finish(context: ToolContext, text: str, files: list[Path] | None = None) -> ToolResult:
    if not text.startswith(NOT_A_MEDICAL_DEVICE):
        text = f"{NOT_A_MEDICAL_DEVICE}\n{text}"
    return finish(context, text, files)


class _HealthTool(DomainTool):
    group = "health"
    owner_only = True
    read_only = False
    personal = True                    # reads or writes the user's health data: refused to an online model
    marks_chat = True                  # what it handles is health data: the chat is marked

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        """Values, symptoms, names of medicines and file names never reach CarlEgid's general audit log."""
        return {key: (value if key in SAFE_ARGUMENTS else WITHHELD) for key, value in (arguments or {}).items()}

    def audit_summary(self, result: ToolResult) -> str:
        return "result withheld: health data" if result.ok else "error (details withheld: health data)"

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        path = arguments.get("path")
        return bool(path) and is_sensitive_path(path, context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if self.personal:
            remote = online_model_reason(context)
            if remote:
                return ToolResult.failure(
                    f"{NOT_A_MEDICAL_DEVICE} Health data are never sent to an online model ({remote}): switch this "
                    "chat to a model that runs on this computer, then ask again.")
        if self.marks_chat:
            mark_health_data(context)          # before reading: whatever comes out of it is health data
        action = str(arguments.get("action") or "")
        try:
            return await self.act(action, arguments, context)
        except Exception as exc:               # a damaged file / record must not end the run with a traceback
            from engine.formats.health.devices import DeviceError
            from engine.formats.health.documents import DocumentError
            from engine.formats.health.medicines import MedicineDataError
            from engine.formats.health.records import RecordError
            from engine.formats.health.schedules import ScheduleError
            from engine.formats.health.units import UnitError

            known = (ValueError, TypeError, KeyError, FileNotFoundError, OSError, RecordError, DeviceError,
                     DocumentError, MedicineDataError, ScheduleError, UnitError)
            if not isinstance(exc, known):
                raise
            return ToolResult.failure(f"{NOT_A_MEDICAL_DEVICE} {self.name} {action}: {exc}".rstrip(": "))

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:   # pragma: no cover
        raise NotImplementedError

    def _require_record(self, context: ToolContext) -> str:
        services: SettingsView = context.services
        return dependencies.require(_agent(), ["cryptography"], services.settings)


# --------------------------------------------------------------------------- #
# Units (also in the main loop)
# --------------------------------------------------------------------------- #

class HealthUnitsTool(_HealthTool):
    name = "health_units"
    read_only = True
    personal = False
    marks_chat = False
    description = ts.UNITS_DESCRIPTION
    input_schema = ts.UNITS_SCHEMA
    annotations = ts.OFFLINE_READ

    async def act(self, action, a, context):
        from engine.formats.health import units

        value = float(a.get("value"))
        result = units.convert(value, str(a.get("from_unit") or ""), str(a.get("to_unit") or ""),
                               str(a.get("analyte") or ""), a.get("molar_mass") or None)
        return ToolResult(f"{value:g} {a.get('from_unit')} = {units.rounded(result.value, 4):g} {result.unit} "
                          f"({result.rule})")


# --------------------------------------------------------------------------- #
# Red flags (also in the main loop)
# --------------------------------------------------------------------------- #

class HealthRedFlagsTool(_HealthTool):
    name = "health_red_flags"
    read_only = True
    personal = False
    description = ts.RED_FLAGS_DESCRIPTION
    input_schema = ts.RED_FLAGS_SCHEMA
    annotations = ts.OFFLINE_READ

    async def act(self, action, a, context):
        from engine.formats.health import triage

        readings = a.get("readings") if isinstance(a.get("readings"), dict) else {}
        readings = {k: v for k, v in readings.items() if k in READING_KEYS}
        result = triage.check(str(a.get("text") or ""), readings)
        return ToolResult(triage.answer_text(result) + "\n\nPut the advice above FIRST in your answer, in the "
                          "user's language; do not name a disease, do not reassure.")
