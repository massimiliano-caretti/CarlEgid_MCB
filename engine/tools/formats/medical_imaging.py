"""
Medical images (engine/formats/medical_imaging) as tools: DICOM files / series / DICOMDIR folders and the research volumes
NIfTI, NRRD, MetaImage, Analyze.

  medical_image     describe (studies, series, metadata, a three-plane / image / frames preview), slices (PNG of
                    chosen slices of a plane, a window preset or center / width), cine (an ultrasound /
                    angiography cine as GIF, and MP4 through ffmpeg when installed)
  anonymize_dicom   anonymized COPIES (DICOM PS3.15 basic profile; engine/formats/medical_imaging/anonymize.py) of a file, a
                    folder or a DICOMDIR in the chat's outputs folder, verified tag by tag, with the burned-in text
                    warnings; the originals are never changed

inspect_medical(): what inspect_file / summarize_document give for these files. Every result starts with the notice
"CarlEgid is not a medical device and does not give diagnoses" and the local-data line (health.result_header). The
patient's name, ID and birth date never reach the model unless the user asked for them (show_identifiers). A chat
that read such a file is marked (health.mark_chat): its expert calls follow medimaging.remote_calls. The tools do
not answer a chat model that runs on another computer (health.remote_chat_model).

With medimaging.open_canvas the right panel opens the slice viewer (interface/js/components/medimage_view.js: plane,
slider, window presets, center / width), fed by GET /api/medimaging/volumes/{token}/slice.png (per chat owner).

Neither tool is a core tool: engine/agents/tool_choice/tool_selector/ offers them only when the request names DICOM, NIfTI,
NRRD, MetaImage, CT / MRI / ultrasound images or anonymization of exams (several languages), so the prompt of
unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, truncate
from engine.tools.files.files import is_sensitive_path
from engine.tools.formats import medical_imaging_schemas as schemas
from engine.core.service_views import SettingsView

MAX_SHEET_SLICES = 16
PLANE_NAMES = ("axial", "coronal", "sagittal")


def _settings(context: ToolContext):
    from engine.formats.medical_imaging.health import medimaging_settings

    services: SettingsView = context.services
    return medimaging_settings(services.settings)


def _stem(text: str) -> str:
    return clean_stem(text, "image", limit=60, dots=False)


def unique_path(folder: Path, stem: str, suffix: str) -> Path:
    return free_file(folder, stem, suffix)


def remote_refusal(context: ToolContext) -> ToolResult | None:
    """A failure when the chat model runs on another computer: nothing derived from the files is handed to it."""
    from engine.formats.medical_imaging.health import remote_chat_model

    services: SettingsView = context.services
    reason = remote_chat_model(services.settings, context.model_name)
    if not reason:
        return None
    return ToolResult.failure(
        f"medical images not read: {reason}. Medical images are health data and stay on this computer: use a "
        "model that runs here to read them. (CarlEgid is not a medical device and does not give diagnoses.)")


def explicit_yes(value) -> bool:
    """True only for an explicit yes (true, 1, "true", "yes", "on"): a model's "false" string never reveals the
    patient's identifiers nor weakens the anonymization (bool("false") is True)."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "on")
    return value is True or (isinstance(value, (int, float)) and value == 1)


def _float(value) -> float | None:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #

def _window_for(opened, arguments: dict):
    """The window of the request for this target (computed on the middle axial slice / middle frame)."""
    from engine.formats.medical_imaging.render import choose_window

    if opened.volume is not None:
        image, _, _ = opened.volume.plane("axial")
        file_window = opened.volume.window
    else:
        image = opened.frames[len(opened.frames) // 2]
        file_window = opened.file_window
    return choose_window(image, opened.modality or getattr(opened.volume, "modality", ""), file_window,
                         arguments.get("window"), _float(arguments.get("center")), _float(arguments.get("width")))


def _invert(opened) -> bool:
    if opened.volume is not None:
        return opened.volume.photometric == "MONOCHROME1"
    return opened.invert


def draw_overview(opened, arguments: dict, target: Path, max_px: int) -> tuple[Path, str]:
    """The preview PNG: three planes of a volume, the image, or first / middle / last frame of a cine."""
    from engine.formats.medical_imaging.render import apply_window, montage, save_png, to_pil, with_footer

    window = _window_for(opened, arguments)
    invert = _invert(opened)
    caption = [window.text()]
    if opened.volume is not None:
        pictures, captions = [], []
        for plane in PLANE_NAMES:
            image, row_mm, col_mm = opened.volume.plane(plane)
            pictures.append(to_pil(apply_window(image, window, invert), row_mm, col_mm, max_px // 2 + 64))
            captions.append(f"{plane} {opened.volume.plane_count(plane) // 2 + 1}/{opened.volume.plane_count(plane)}")
        picture = montage(pictures, captions, caption + ["radiological convention: patient's right on the image left"])
    elif opened.kind == "cine":
        frames = opened.frames
        chosen = sorted({0, len(frames) // 2, len(frames) - 1})
        pictures = [to_pil(apply_window(frames[i], window, invert), *opened.pixel_mm, max_px // 2) for i in chosen]
        picture = montage(pictures, [f"frame {opened.frame_indices[i] + 1}/{opened.total_frames}" for i in chosen], caption)
    else:
        image = opened.frames[0]
        picture = with_footer(to_pil(apply_window(image, window, invert), *opened.pixel_mm, max_px), caption)
    return save_png(picture, target), window.text()


def draw_slices(opened, arguments: dict, folder: Path, stem: str, max_px: int) -> tuple[list[Path], list[str]]:
    """PNG sheets of chosen slices (1-based numbers, or `count` evenly spaced) of one or all planes."""
    from engine.formats.medical_imaging import MedImagingError
    from engine.formats.medical_imaging.render import apply_window, montage, save_png, to_pil

    if opened.volume is None:
        raise MedImagingError("slices need a volume (a series of slices or a 3-D file); this is a single image / cine: "
                              "use action describe or cine")
    window = _window_for(opened, arguments)
    invert = _invert(opened)
    plane_argument = str(arguments.get("plane") or "axial").lower()
    planes = PLANE_NAMES if plane_argument == "all" else (plane_argument,)
    if any(plane not in PLANE_NAMES for plane in planes):
        raise MedImagingError(f"plane must be axial, coronal, sagittal or all (not {plane_argument!r})")
    files, lines = [], [window.text()]
    for plane in planes:
        count = opened.volume.plane_count(plane)
        wanted = arguments.get("slices") or []
        if isinstance(wanted, (int, str)):
            wanted = [wanted]
        numbers = [int(n) for n in wanted if str(n).strip().lstrip("-").isdigit()]
        if numbers:
            bad = [n for n in numbers if not 1 <= n <= count]
            if bad:
                raise MedImagingError(f"{plane} slices go from 1 to {count} (not {bad})")
        else:
            many = max(1, min(int(arguments.get("count") or 9), MAX_SHEET_SLICES, count))
            numbers = sorted({int(round(i * (count - 1) / max(many - 1, 1))) + 1 for i in range(many)})
        numbers = numbers[:MAX_SHEET_SLICES]
        pictures, captions = [], []
        size = max_px if len(numbers) == 1 else max(128, max_px // min(len(numbers), 4))
        for number in numbers:
            image, row_mm, col_mm = opened.volume.plane(plane, number - 1)
            pictures.append(to_pil(apply_window(image, window, invert), row_mm, col_mm, size))
            captions.append(f"{plane} {number}/{count}")
        rows = [pictures[i:i + 4] for i in range(0, len(pictures), 4)]
        sheet = _grid(rows, [captions[i:i + 4] for i in range(0, len(captions), 4)])
        target = unique_path(folder, f"{stem}_{plane}" + (f"_{numbers[0]}" if len(numbers) == 1 else ""), ".png")
        save_png(montage([sheet], [f"{plane}: slices {', '.join(map(str, numbers))}"], lines[:1]), target)
        files.append(target)
        lines.append(f"{plane}: slices {', '.join(map(str, numbers))} of {count} -> {target}")
    return files, lines


def _grid(rows: list[list], captions: list[list[str]]):
    from PIL import Image, ImageDraw

    from engine.formats.medical_imaging.render import _font

    gap, caption_px = 6, 16
    width = max(sum(p.width for p in row) + gap * (len(row) - 1) for row in rows)
    heights = [max(p.height for p in row) + caption_px for row in rows]
    sheet = Image.new("RGB", (width, sum(heights) + gap * (len(rows) - 1)), (0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    y = 0
    for row, row_captions, height in zip(rows, captions, heights):
        x = 0
        for picture, caption in zip(row, row_captions):
            draw.text((x + 3, y + 1), caption, fill=(230, 230, 230), font=_font(12))
            sheet.paste(picture.convert("RGB"), (x, y + caption_px))
            x += picture.width + gap
        y += height + gap
    return sheet


def viewer_preview(context: ToolContext, opened, title: str, png: Path | None) -> dict | None:
    """The slice viewer of the right panel (medimaging.open_canvas): the voxels cached for the per-owner route."""
    from engine.core.ids import new_id
    from engine.formats.medical_imaging.viewer import store

    settings = _settings(context)
    if not settings.open_canvas or (opened.volume is None and opened.frames is None):
        return None
    from engine.core.temporary_scope import keeps_nothing
    if keeps_nothing():              # a temporary chat: the viewer's voxel cache (data/cache) would outlive it
        return None
    services: SettingsView = context.services
    if opened.volume is not None:
        fields = store(services.settings, context.conversation_id, title, volume=opened.volume,
                       cache_mb=int(settings.cache_mb))
    else:
        fields = store(services.settings, context.conversation_id, title, frames=opened.frames,
                       pixel_mm=opened.pixel_mm, modality=opened.modality, window=opened.file_window,
                       invert=opened.invert, frame_ms=opened.frame_ms, cache_mb=int(settings.cache_mb))
    preview = {"id": new_id(), "kind": "preview", "preview_kind": "medimage", **fields}
    files = getattr(context.services, "files", None)
    if png is not None and files is not None:
        preview["png_id"] = files.register(context.conversation_id, png, origin="generated")["id"]
    return preview


# --------------------------------------------------------------------------- #
# Reading (inspect_file, summarize_document, medical_image describe)
# --------------------------------------------------------------------------- #

def _decoders_line() -> str:
    from engine.formats.medical_imaging.dicom import decodable_syntaxes

    _, missing = decodable_syntaxes()
    return ("Not decodable here (pylibjpeg / GDCM not installed): " + ", ".join(missing)) if missing else ""


async def inspect_medical(path: Path, context: ToolContext, arguments: dict | None = None,
                          preview: bool = True) -> ToolResult:
    """Description + preview + slice viewer of a medical image target."""
    from engine.formats.medical_imaging import MedImagingError
    from engine.formats.medical_imaging.health import mark_chat, result_header
    from engine.formats.medical_imaging.reading import open_target

    refused = remote_refusal(context)
    if refused is not None:
        return refused
    arguments = arguments or {}
    services: SettingsView = context.services
    mark_chat(services.settings, context.conversation_id)
    settings = _settings(context)
    try:
        opened = await asyncio.to_thread(open_target, path, services.settings, arguments.get("series"),
                                         explicit_yes(arguments.get("show_identifiers")), preview)
    except (MedImagingError, OSError, MemoryError) as exc:
        return ToolResult.failure(f"medical image not read: {exc}")
    lines = [result_header(), f"Medical image {path.name}:"] + opened.lines + [f"Note: {n}" for n in opened.notes]
    result = ToolResult("")
    if preview and (opened.volume is not None or opened.frames is not None):
        target = unique_path(context.workspace / "outputs", f"{_stem(path.stem)}_preview", ".png")
        try:
            png, window_text = await asyncio.to_thread(draw_overview, opened, arguments, target, int(settings.preview_px))
            result.files = [png]
            lines.append(f"Preview ({window_text}): {png}")
            result.preview = await asyncio.to_thread(viewer_preview, context, opened, path.name, png)
            if result.preview is not None:
                lines.append("The slice viewer is open in the side panel (planes, slider, window presets).")
        except (MedImagingError, OSError, ValueError, MemoryError) as exc:
            lines.append(f"(No preview: {exc})")
    if opened.kind == "cine":
        lines.append("This is a cine: medical_image action=cine writes it as GIF / MP4.")
    decoders = _decoders_line()
    if decoders and any("NOT decodable" in line or "pixels not decoded" in line for line in lines):
        lines.append(decoders)
    result.output = truncate("\n".join(lines), services.settings.agent.max_tool_output_chars)
    return result


# --------------------------------------------------------------------------- #
# medical_image
# --------------------------------------------------------------------------- #

class MedicalImageTool(Tool):
    name = "medical_image"
    group = "files"
    path_scope = PATH_SCOPE_READ           # the images are only read: the PNG / GIF / MP4 go to the outputs folder
    description = schemas.IMAGE_DESCRIPTION
    input_schema = schemas.IMAGE_INPUT_SCHEMA
    operations, operation_key = schemas.IMAGE_OPERATIONS, "action"
    annotations = schemas.ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        return f"medical_image {arguments.get('action') or 'describe'}: {arguments.get('path') or '?'}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.medical_imaging import MedImagingError
        from engine.formats.medical_imaging.health import mark_chat, result_header
        from engine.formats.medical_imaging.reading import open_target

        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.exists():
            return ToolResult.failure(f"not found: {path}")
        action = str(arguments.get("action") or "describe").lower()
        await context.status(msg("Reading the medical images {name}", name=path.name))
        if action == "describe":
            return await inspect_medical(path, context, arguments)
        refused = remote_refusal(context)
        if refused is not None:
            return refused
        services: SettingsView = context.services
        mark_chat(services.settings, context.conversation_id)
        settings = _settings(context)
        try:
            opened = await asyncio.to_thread(open_target, path, services.settings, arguments.get("series"),
                                             explicit_yes(arguments.get("show_identifiers")))
            if opened.volume is None and opened.frames is None:
                raise MedImagingError("; ".join(opened.notes) or "no pixels to draw")
            folder = context.workspace / "outputs"
            stem = _stem(path.stem if path.is_file() else path.name)
            if action == "slices":
                files, lines = await asyncio.to_thread(draw_slices, opened, arguments, folder, stem, int(settings.preview_px))
            elif action == "cine":
                files, lines = await self._cine(opened, arguments, folder, stem, settings, context)
            else:
                return ToolResult.failure(f"unknown action {action!r}: describe, slices or cine")
        except (MedImagingError, OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"medical image not drawn: {exc}")
        result = ToolResult(truncate("\n".join([result_header(), f"Medical image {path.name} ({opened.title}):", *lines]),
                                     services.settings.agent.max_tool_output_chars), files=files)
        if action == "slices":
            result.preview = await asyncio.to_thread(viewer_preview, context, opened, path.name, files[0] if files else None)
        return result

    async def _cine(self, opened, arguments: dict, folder: Path, stem: str, settings, context: ToolContext):
        from engine.formats.medical_imaging import MedImagingError
        from engine.formats.medical_imaging.render import apply_window, frame_delay_ms, to_pil, with_footer, write_gif, write_mp4

        if opened.kind != "cine":
            raise MedImagingError("not a cine (a multi-frame ultrasound / angiography file): use describe or slices")
        window = _window_for(opened, arguments)
        size = min(int(settings.preview_px), 512)
        frames = [with_footer(to_pil(apply_window(f, window, opened.invert), *opened.pixel_mm, size)) for f in opened.frames]
        delay = frame_delay_ms(opened.frame_ms, None)
        formats = [str(f).lower() for f in (arguments.get("formats") or ["gif", "mp4"])]
        files, lines = [], [f"Cine: {len(frames)} frames, {delay} ms per frame, {window.text()}"]
        if "gif" in formats:
            gif = await asyncio.to_thread(write_gif, frames, unique_path(folder, f"{stem}_cine", ".gif"), delay)
            files.append(gif)
            lines.append(f"GIF: {gif}")
        if "mp4" in formats:
            try:
                mp4 = await asyncio.to_thread(write_mp4, frames, unique_path(folder, f"{stem}_cine", ".mp4"), delay,
                                              context.workspace / "scripts")
                files.append(mp4)
                lines.append(f"MP4: {mp4}")
            except Exception as exc:                       # ffmpeg missing or failed: the GIF stays
                lines.append(f"(No MP4: {exc})")
        return files, lines


# --------------------------------------------------------------------------- #
# anonymize_dicom
# --------------------------------------------------------------------------- #

class AnonymizeDicomTool(Tool):
    name = "anonymize_dicom"
    group = "files"
    path_scope = PATH_SCOPE_READ           # the originals are only read: the copies go to the outputs folder
    description = schemas.ANONYMIZE_DESCRIPTION
    input_schema = schemas.ANONYMIZE_INPUT_SCHEMA
    annotations = schemas.ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        return f"anonymize_dicom: copies of {arguments.get('path') or '?'} into the outputs folder"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.medical_imaging import MedImagingError, NOTICE
        from engine.formats.medical_imaging.anonymize import Options, anonymize
        from engine.formats.medical_imaging.detect import is_dicomdir
        from engine.formats.medical_imaging.health import LOCAL_LINE, mark_chat
        from engine.formats.medical_imaging.series import collect

        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.exists():
            return ToolResult.failure(f"not found: {path}")
        refused = remote_refusal(context)
        if refused is not None:
            return refused
        services: SettingsView = context.services
        mark_chat(services.settings, context.conversation_id)
        settings = _settings(context)
        max_bytes = int(settings.max_file_mb) * 1024 * 1024
        try:
            regions = [_region(r) for r in (arguments.get("mask_regions") or [])]
        except (TypeError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"mask_regions must be [{{x, y, width, height}}] in pixels: {exc}")
        await context.status(msg("Anonymizing {name}", name=path.name))
        try:
            if path.is_file() and not is_dicomdir(path):
                sources = [path]
                has_dicomdir = False
            else:
                collection = await asyncio.to_thread(collect, path, max_bytes, int(settings.max_files))
                sources = [image.path for series in collection.all_series() for image in series.images]
                has_dicomdir = collection.source == "dicomdir"
            if not sources:
                raise MedImagingError("no DICOM file found")
            options = Options(explicit_yes(arguments.get("keep_patient_characteristics")),
                              explicit_yes(arguments.get("keep_dates")), regions)
            target = unique_path(context.workspace / "outputs", _output_name(path, arguments.get("name")), "")
            wants_dicomdir = arguments.get("dicomdir")
            report = await asyncio.to_thread(anonymize, sources, target, max_bytes, options,
                                             has_dicomdir if wants_dicomdir is None else bool(wants_dicomdir))
        except (MedImagingError, OSError) as exc:
            return ToolResult.failure(f"not anonymized: {exc}")
        lines = [NOTICE, LOCAL_LINE,
                 f"Anonymized copies: {len(report.written)} of {len(sources)} files written into {target} "
                 "(the originals are unchanged)" + (f", with a DICOMDIR {report.dicomdir}" if report.dicomdir else ""),
                 f"Profile: DICOM PS3.15 basic application confidentiality profile; {report.uids_remapped} UIDs "
                 f"remapped consistently, {report.patients} patient(s) renamed Anonymous^N / ANON000N"
                 + ("; patient characteristics kept" if options.keep_patient_characteristics else "")
                 + ("; dates kept" if options.keep_dates else "; dates removed or replaced")
                 + (f"; {len(regions)} region(s) blacked out in every frame" if regions else "")]
        if report.residues:
            lines.append("VERIFICATION FAILED - do not share these files: " + "; ".join(report.residues[:10]))
        else:
            lines.append("Verified: no original identifier, UID or private tag is left in the copies' tags.")
        if report.burned_in:
            lines.append("WARNING - burned-in text: the pixels are not cleaned by the tag profile. Look at these "
                         "images and black out the text (mask_regions) before sharing:")
            lines += [f"  - {w}" for w in report.burned_in[:20]]
            if len(report.burned_in) > 20:
                lines.append(f"  - ... {len(report.burned_in) - 20} more files")
        lines += [f"Not written: {f}" for f in report.failed[:10]]
        files = []
        if report.written:
            archive = await asyncio.to_thread(_zip_folder, target)
            files.append(archive)
            lines.append(f"Zip of the anonymized folder, ready to share after the checks above: {archive}")
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                          ok=bool(report.written), files=files)


def _region(value) -> tuple[int, int, int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 4:
        x, y, width, height = (int(v) for v in value)
    else:
        x, y, width, height = (int(value[k]) for k in ("x", "y", "width", "height"))
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    return x, y, width, height


def _output_name(path: Path, name) -> str:
    """
    The output folder's name: the given one, else "dicom_anonymized" - never the source's name, which is often the
    patient's (exports named "ROSSI_MARIO_CT"); the copies inside are named S001/IMG00001.dcm for the same reason.
    """
    return _stem(str(name)) if name else "dicom_anonymized"


def _zip_folder(folder: Path) -> Path:
    import zipfile

    archive = unique_path(folder.parent, folder.name, ".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as handle:
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                handle.write(file, f"{folder.name}/{file.relative_to(folder).as_posix()}")
    return archive
