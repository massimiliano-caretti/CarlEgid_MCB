"""
Scientific files (engine/formats/scientific_files) as tools: the reading used by inspect_file / summarize_document (inspect_science)
and by uploads (a one-line description), and read_slide for whole-slide images.

inspect_science describes FASTA / FASTQ, SAM / BAM / CRAM, VCF / BCF, BED / GFF / GTF, AnnData / loom / 10x .mtx,
PDB / mmCIF, FITS, infrared spectra and whole-slide images, with the previews written into the chat's outputs folder
(never overwriting): a spectrum plot with its peak table, a FITS image (zscale) or spectrum, a slide thumbnail.

Whole-slide images are health data, on every path into them:
  - the chat is marked as holding health data BEFORE the file is read (engine/formats/health/privacy.py): an expert call /
    a remote model then always asks first with a health-data warning;
  - every result starts with "CarlEgid is not a medical device and does not give diagnoses";
  - the label / macro images are never read unless the user explicitly asks (read_slide associated_images), and
    the slide properties that can identify the patient or the case are masked unless the user asks
    (show_identifiers); the text also goes through the shared identifier masking (engine/security/privacy/sensitive.py).

read_slide is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names whole-slide
images, histology slides or their formats (several languages), so the prompt of unrelated turns stays byte-identical.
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
from engine.core.service_views import SettingsView

ASSOCIATED_WARNING = ("Associated image(s) saved ONLY because the user asked: the label / macro images can show the "
                      "patient's name or barcode. Do not describe or copy any identifier you are not asked about.")


def science_settings(settings):
    from engine.formats.scientific_files import science_settings as settings_of

    return settings_of(settings)


def _finish_health(text: str, show_identifiers: bool) -> str:
    from engine.security.privacy.sensitive import IDENTIFIERS_MASKED_NOTE, mask_identifiers

    masked = mask_identifiers(text, show=show_identifiers)
    text = masked.text
    if masked.counts and not show_identifiers:
        text += "\n" + IDENTIFIERS_MASKED_NOTE
    return text if text.startswith(NOT_A_MEDICAL_DEVICE) else f"{NOT_A_MEDICAL_DEVICE}\n{text}"


async def inspect_science(path: Path, context: ToolContext, arguments: dict | None = None,
                          preview: bool = True) -> ToolResult:
    """inspect_file / summarize_document / read_slide on a scientific file (slides: marked, masked, the notice)."""
    from engine.formats.scientific_files import ScienceError, science_family
    from engine.formats.scientific_files.describe import describe

    arguments = arguments or {}
    family = science_family(path)
    slide = family == "slide"
    show = arguments.get("show_identifiers") is True
    if slide:
        mark_health_data(context, source=f"whole-slide image {path.name}")      # before reading
    services: SettingsView = context.services
    settings = science_settings(services.settings)
    outputs = context.workspace / "outputs" if preview else None
    try:
        text, files = await asyncio.to_thread(describe, path, settings, outputs, show)
    except (ScienceError, OSError, ValueError, MemoryError, RecursionError, EOFError) as exc:
        prefix = f"{NOT_A_MEDICAL_DEVICE} " if slide else ""
        return ToolResult.failure(f"{prefix}{path.name} not read: {exc}")
    except Exception as exc:                        # an optional library's own parse error on an untrusted file
        prefix = f"{NOT_A_MEDICAL_DEVICE} " if slide else ""
        return ToolResult.failure(f"{prefix}{path.name} not read: {type(exc).__name__}: {exc}")
    if slide:
        text = _finish_health(text, show)
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def short_description(path: Path, settings) -> str:
    """One line for an uploaded scientific file (slides: without identifiers)."""
    from engine.formats.scientific_files.describe import short_description as describe_line

    return describe_line(Path(path), science_settings(settings))


def _image_names(value) -> list[str]:
    """associated_images as a list of names: a single name given as a string is one name, not its letters."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)):
        return []
    return [str(name).strip() for name in value if str(name).strip()]


def _associated(path: Path, names: list[str], outputs: Path) -> tuple[list[str], list[Path]]:
    from engine.formats.scientific_files import ScienceError
    from engine.formats.scientific_files.plot import save_image, unique_output
    from engine.formats.scientific_files.slides import associated_image

    lines, files = [], []
    for name in names[:4]:
        clean = re.sub(r"[^\w\-]+", "_", str(name)).strip("_")[:30] or "associated"
        try:
            pixels = associated_image(path, str(name))
            target = save_image(pixels, unique_output(outputs, f"{path.stem}_{clean}", ".png"), 2048)
        except (ScienceError, OSError, ValueError) as exc:     # one unreadable image never loses the others
            lines.append(f"{name}: {exc}")
            continue
        files.append(target)
        lines.append(f"{name}: saved as {target}")
    return lines, files


class ReadSlideTool(Tool):
    name = "read_slide"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    group = "files"
    description = (
        "Reads a whole-slide image (digital pathology: .svs, .ndpi, .mrxs, .scn, .vms, .bif, pyramidal TIFF / "
        "OME-TIFF) locally: vendor, dimensions, pyramid levels, microns per pixel, objective power, a thumbnail PNG, "
        "the tissue fraction and an approximate H&E stain check. .mrxs / .vms need openslide. Health data: label / "
        "macro images and identifying properties only when the user explicitly asks. CarlEgid is not a medical "
        "device: never give a diagnosis. Other scientific files: inspect_file."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The slide file"},
            "associated_images": {"type": ["array", "string"], "items": {"type": "string"},
                                  "description": "ONLY if the user explicitly asks: images to save, e.g. label, "
                                                 "macro (max 4)"},
            "show_identifiers": {"type": "boolean", "default": False,
                                 "description": "true ONLY if the user explicitly asks to see identifying "
                                                "properties"},
        },
        "required": ["path"],
    }
    # Read-only: the thumbnail / associated PNGs are new files in the outputs folder; nothing leaves the computer
    annotations = ToolAnnotations(open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.scientific_files import science_family

        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if science_family(path) != "slide":
            return ToolResult.failure(f"{path.name} is not a whole-slide image this tool reads (.svs, .ndpi, .mrxs, "
                                      ".scn, .vms, .bif, pyramidal TIFF / OME-TIFF)")
        await context.status(msg("Reading the slide {name} (stays on this computer)", name=path.name))
        result = await inspect_science(path, context, arguments)
        names = _image_names(arguments.get("associated_images"))
        if result.ok and names:
            lines, files = await asyncio.to_thread(_associated, path, names, context.workspace / "outputs")
            result.output += "\n" + ASSOCIATED_WARNING + "\n" + "\n".join(lines)
            result.files = list(result.files or []) + files
        return result
