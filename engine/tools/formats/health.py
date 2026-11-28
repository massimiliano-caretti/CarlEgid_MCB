"""
Health files (engine/formats/health) as a tool, and the reading used by inspect_file / summarize_document (inspect_health)
and by uploads (a one-line description).

read_health_file (read-only): biosignals (EDF / EDF+ / BDF, WFDB .hea/.dat with its annotations, HL7 aECG XML) are
described (channels, sampling, physical units, statistics, annotations) and a window of their traces is drawn into
the chat's outputs folder (time axis, per-channel scaling; ECG paper for ECGs). Health records (HL7 v2 messages, FHIR
JSON / XML / NDJSON resources and Bundles) are shown readably: message types, patient, visit, orders, results,
resources per type; view="segments" lists every HL7 segment with its named fields.

Safety, for every path into these files:
  - every result starts with "CarlEgid is not a medical device and does not give diagnoses";
  - the identifiers of the patient (names, ids, birth dates, addresses, phone numbers...) are shown to the model as
    "present (masked)"; show_identifiers=true (only when the user asks to see them) shows them;
  - the chat is marked as holding health data (engine/formats/health/privacy.py): an expert call / remote model then always
    asks first with an explicit health-data warning, whatever agent.expert_calls_approval says.

The tool is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names the formats (EDF,
BDF, WFDB, PhysioNet, aECG, HL7, FHIR, ECG / EEG files...), so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, mark_health_data
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, truncate
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView


def health_settings(settings):
    from engine.core.settings import HealthSettings

    return getattr(settings, "health", None) or HealthSettings()


def _size_checked(path: Path, settings) -> None:
    check_size(path, int(settings.max_file_mb) * 1024 * 1024, ValueError, f"{{name}} is larger than {settings.max_file_mb} MB (health.max_file_mb)")


def _number(value, default: float | None) -> float | None:
    try:
        return float(value) if value is not None and str(value).strip() != "" else default
    except (TypeError, ValueError):
        return default


def read_biosignal_file(path: Path, arguments: dict, settings, outputs: Path | None) -> tuple[str, list[Path]]:
    """The description of a recording and (with an outputs folder) the PNG of a window of its traces."""
    from engine.formats.health import read_biosignal
    from engine.formats.health.plot import plot_recording
    from engine.formats.health.signals import describe_recording, select_channels

    _size_checked(path, settings)
    recording = read_biosignal(path, str(arguments.get("annotator") or ""))
    show = arguments.get("show_identifiers") is True
    text = describe_recording(recording, path.name, show_identifiers=show)
    files: list[Path] = []
    if outputs is None or arguments.get("plot") is False or not recording.channels:
        return text, files
    chosen = select_channels(recording, arguments.get("channels"))
    limit = max(1, int(settings.plot_max_channels))
    drawn = [i for i in chosen if recording.channels[i].samples > 0][:limit]
    start = max(0.0, _number(arguments.get("start_s"), 0.0) or 0.0)
    duration = _number(arguments.get("duration_s"), None) or float(settings.plot_seconds)
    duration = max(0.05, min(duration, max(0.05, recording.duration_s - start) if recording.duration_s else duration))
    if start >= recording.duration_s > 0:
        return text + f"\n(No plot: start_s {start:g} is after the end of the recording.)", files
    if drawn:
        stem = re.sub(r"[^\w\-]+", "_", path.stem)[:60] or "signals"
        target = unique_output(outputs, f"{stem}_traces", ".png")
        plot_recording(recording, target, drawn, start, duration, int(settings.plot_px),
                       title=f"{path.name}  {start:g}-{start + duration:g} s")
        files.append(target)
        text += f"\nTraces {start:g}-{start + duration:g} s of {len(drawn)} channels: {target}"
        if len(chosen) > len(drawn):
            text += (f" (first {len(drawn)} of {len(chosen)} channels; health.plot_max_channels, or choose them "
                     "with channels)")
    return text, files


def read_record_file(path: Path, arguments: dict, settings) -> str:
    """An HL7 v2 or FHIR file in words (identifiers masked unless show_identifiers)."""
    from engine.formats.health.hl7v2 import describe_hl7, is_hl7v2_file, read_hl7_file

    _size_checked(path, settings)
    show = arguments.get("show_identifiers") is True
    listed = max(1, int(settings.max_listed))
    if is_hl7v2_file(path):
        view = "segments" if str(arguments.get("view") or "") == "segments" else "summary"
        return describe_hl7(read_hl7_file(path), path.name, show, view, listed)
    from engine.formats.health.fhir import describe_fhir, read_fhir

    return describe_fhir(read_fhir(path), path.name, show, listed)


async def inspect_health(path: Path, context: ToolContext, arguments: dict | None = None) -> ToolResult:
    """inspect_file / summarize_document / read_health_file on a health file: masked, marked, with the notice."""
    from engine.formats.health import is_health_record_file
    from engine.formats.health.signals import SignalError
    from engine.formats.common.safety import UnsafeDocument

    arguments = arguments or {}
    mark_health_data(context)                     # before reading: whatever comes out of it is health data
    services: SettingsView = context.services
    settings = health_settings(services.settings)
    try:
        if is_health_record_file(path):
            text, files = await asyncio.to_thread(read_record_file, path, arguments, settings), []
        else:
            text, files = await asyncio.to_thread(read_biosignal_file, path, arguments, settings,
                                                  context.workspace / "outputs")
    except (SignalError, UnsafeDocument, ValueError, OSError, MemoryError, RecursionError) as exc:
        return ToolResult.failure(f"{NOT_A_MEDICAL_DEVICE} {path.name} not read: {exc}")
    if not text.startswith(NOT_A_MEDICAL_DEVICE):
        text = f"{NOT_A_MEDICAL_DEVICE}\n{text}"
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def short_description(path: Path) -> str:
    """One line for an uploaded health file, without identifiers."""
    from engine.formats.health import read_biosignal
    from engine.formats.health.fhir import is_fhir_file
    from engine.formats.health.hl7v2 import is_hl7v2_file
    from engine.formats.health.signals import short_description as describe

    path = Path(path)
    if is_hl7v2_file(path):
        from engine.formats.health.hl7v2 import read_hl7_file, short_description as describe_hl7

        return describe_hl7(read_hl7_file(path))
    if is_fhir_file(path):
        from engine.formats.health.fhir import read_fhir, short_description as describe_fhir

        return describe_fhir(read_fhir(path))
    return describe(read_biosignal(path), path.name)


class ReadHealthFileTool(Tool):
    name = "read_health_file"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    group = "files"
    description = (
        "Reads a health file locally (it stays on this computer): biosignals EDF / EDF+ / BDF (EEG, sleep), WFDB "
        "records (.hea + .dat, annotations), HL7 aECG XML -> channels, sampling, units, statistics, annotations, and "
        "a PNG of a window of the traces (ECG paper for ECGs); HL7 v2 messages (ADT, ORU, ORM...) and FHIR JSON / "
        "XML / NDJSON resources and Bundles shown readably. Patient identifiers are masked: show_identifiers true "
        "ONLY when the user explicitly asks for names / ids / birth dates. CarlEgid is not a medical device: describe "
        "values as recorded, never give a diagnosis. Medical images: medical_image."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The file (.edf, .bdf, .hea / .dat, aECG .xml, .hl7, FHIR "
                                                      ".json / .xml / .ndjson)"},
            "view": {"type": "string", "default": "summary",
                     "description": "HL7 v2: summary or segments (every field; another value = summary)"},
            "channels": {"type": "array", "items": {"type": "string"},
                         "description": "Channel names or 1-based numbers to plot (omitted: all, up to "
                                        "health.plot_max_channels)"},
            "start_s": {"type": "number", "default": 0, "description": "Plot window start, s (negative = 0)"},
            "duration_s": {"type": "number", "description": "Plot window length, s (omitted / 0: health.plot_seconds; "
                                                           "0.05 to the end, clamped)"},
            "plot": {"type": "boolean", "default": True, "description": "false = no picture"},
            "annotator": {"type": "string", "description": "WFDB annotation extension (omitted: atr, qrs... found)"},
            "show_identifiers": {"type": "boolean", "default": False,
                                 "description": "true ONLY if the user asks for the patient's identifiers"},
        },
        "required": ["path"],
    }
    # Read-only: the traces PNG is a new file in the outputs folder; nothing leaves the computer
    annotations = ToolAnnotations(open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)     # relative = from the project, as run() reads it

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        from engine.formats.health import is_health_file

        if not is_health_file(path):
            return ToolResult.failure(f"{path.name} is not a health file this tool reads (EDF/BDF, WFDB .hea/.dat, "
                                      "HL7 aECG XML, HL7 v2 messages, FHIR JSON/XML)")
        await context.status(msg("Reading the health file {name} (stays on this computer)", name=path.name))
        return await inspect_health(path, context, arguments)
