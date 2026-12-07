"""
Photo formats (engine/formats/photos): the reading used by inspect_file / summarize_document (inspect_photo) and the
convert_photo tool.

inspect_photo: the description (PSD layers, RAW EXIF and previews, EXR attributes and channels, HEIF structure)
plus a preview PNG / JPEG in the chat's outputs folder, attached to the result (none when the pixels cannot be
decoded, e.g. HEIC without pillow-heif).

convert_photo writes NEW files into the chat's outputs folder (never overwriting, the original untouched):
  - format png / jpeg / tiff / webp: the preview image (PSD composite, RAW embedded camera JPEG, EXR tone map,
    HEIC / AVIF through an installed decoder) at full size or max_px, upright, with the source's EXIF (orientation
    set to normal, maker note dropped, GPS position only with keep_gps=true) and its ICC profile when it matches the
    saved pixels (convert.output_metadata). Orientation: always applied to the pixels and reset to 1, never kept
    as a tag over unrotated pixels. Nothing else of the source is copied (XMP, comments: the result says so);
  - format exr: an OpenEXR file (half floats, ZIP or uncompressed): EXR channels are kept (re-compressed),
    other images are converted from sRGB to linear values; the result says when the source's EXIF / ICC profile
    could not be written;
  - layers=true on a PSD: every pixel layer as its own PNG (transparency kept), with a list of names and offsets;
  - develop=true on a RAW: a full development of the sensor data with rawpy (LibRaw) when installed;
    otherwise a clear message, and the embedded preview stays available.
Like create_document it only writes into the chat's own folder (policy in settings.yaml: tool_policies).

convert_photo is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names these
formats (PSD, Photoshop, RAW / CR2 / NEF / DNG..., EXR, HEIC / HEIF / AVIF), never as a semantic extra, so the
prompts of unrelated turns stay byte-identical.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

FORMATS = ("png", "jpeg", "tiff", "webp", "exr")


def _stem(text: str) -> str:
    return clean_stem(text, "photo", limit=80, dots=False)


def free_target(folder: Path, stem: str, suffix: str) -> Path:
    """outputs/<stem><suffix>, or <stem>_2... when it exists: an earlier result is never overwritten."""
    return free_file(folder, stem, suffix, mkdir=False)


async def inspect_photo(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + preview image of a PSD / RAW / EXR / HEIF file (inspect_file, summarize_document)."""
    from engine.formats.photos import PhotoError
    from engine.formats.photos.convert import config, describe, encode, preview_image

    cfg = config()
    try:
        text = await asyncio.to_thread(describe, path, cfg)
    except (PhotoError, OSError, ValueError, MemoryError) as exc:
        return ToolResult.failure(f"photo file not read: {exc}")
    files: list[Path] = []
    if preview:
        try:
            image, note = await asyncio.to_thread(preview_image, path, cfg)
            data, media = await asyncio.to_thread(encode, image, int(cfg.preview_px))
            outputs = context.workspace / "outputs"
            outputs.mkdir(parents=True, exist_ok=True)
            target = free_target(outputs, f"{_stem(path.stem)}_preview", ".png" if media == "image/png" else ".jpg")
            target.write_bytes(data)
            files.append(target)
            text += f"\nPreview ({note}): {target}"
        except (PhotoError, OSError, ValueError, MemoryError) as exc:
            text += f"\n(No preview image: {exc})"
    services: SettingsView = context.services
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


class ConvertPhotoTool(Tool):
    name = "convert_photo"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # the source is only read: the results go into the outputs folder
    path_arguments = ("path",)
    description = (
        "Converts photos other tools cannot open - PSD/PSB, camera RAW (CR2, CR3, NEF, ARW, DNG, ORF, RAF, RW2), "
        "OpenEXR, HEIC/HEIF/AVIF (with an installed decoder) - "
        "into NEW files in the outputs folder. png / jpeg / tiff / webp: the visible image (PSD composite, EXR "
        "tone-mapped); exr: half floats, linear. RAW gives the camera's embedded JPEG preview, not a development: say "
        "so (develop=true: rawpy, when installed). Layers, EXIF: inspect_file; ordinary images: convert_graphic."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "PSD / RAW / EXR / HEIC file"},
            "format": {"type": "string", "enum": [*FORMATS, "jpg", "tif"], "default": "png", "description": "Output"},
            "layers": {"type": "boolean", "default": False, "description": "PSD: also each layer as PNG"},
            "develop": {"type": "boolean", "default": False, "description": "RAW: develop with rawpy"},
            "max_px": {"type": "integer", "minimum": 0, "description": "Longest side px (0: full)"},
            "keep_gps": {"type": "boolean", "description": "Keep EXIF GPS position"},
            "exr_compression": {"type": "string", "default": "zip", "description": "exr: zip or none (else zip)"},
            "filename": {"type": "string", "description": "Output name"},
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Convert {path} to {format}", path=arguments.get("path"), format=arguments.get("format") or "png")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.photos import PhotoError, photo_family

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        family = photo_family(path)
        if family is None:
            return ToolResult.failure("convert_photo reads PSD/PSB, camera RAW, EXR and HEIC/HEIF/AVIF files; "
                                      "for other images use run_python with Pillow")
        output_format = str(arguments.get("format") or "png").lower().lstrip(".")
        output_format = {"jpg": "jpeg", "tif": "tiff"}.get(output_format, output_format)
        if output_format not in FORMATS:
            return ToolResult.failure(f"unknown format {output_format}: {', '.join(FORMATS)}")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        stem = _stem(str(arguments.get("filename") or path.stem))
        await context.status(msg("Converting {name}", name=path.name))
        try:
            lines, files = await asyncio.to_thread(self._convert, path, family, output_format, arguments, outputs, stem)
        except (PhotoError, OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"not converted: {exc}")
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)

    @staticmethod
    def _convert(path: Path, family: str, output_format: str, arguments: dict, outputs: Path, stem: str):
        from PIL import Image

        from engine.formats.photos.convert import config, output_metadata, preview_image

        cfg = config()
        lines: list[str] = []
        files: list[Path] = []
        max_px = int(arguments.get("max_px") or 0)
        compression = "none" if str(arguments.get("exr_compression") or "zip").lower() == "none" else "zip"
        if output_format == "exr":
            target = free_target(outputs, stem, ".exr")
            lines.append(_write_exr(path, family, target, compression, cfg, max_px))
            files.append(target)
        else:
            image, note = preview_image(path, cfg, develop=bool(arguments.get("develop")) and family == "raw")
            if max_px and max(image.size) > max_px:
                image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
            suffix = {"png": ".png", "jpeg": ".jpg", "tiff": ".tif", "webp": ".webp"}[output_format]
            target = free_target(outputs, stem, suffix)
            if output_format == "jpeg":
                image = image.convert("RGB")
            keep_gps = arguments.get("keep_gps") is True
            exif, icc, kept = output_metadata(path, image, image.mode, cfg, keep_gps=keep_gps)
            # Only the metadata decided above is written: Pillow would otherwise copy some of the decoder's own
            # (a JPEG comment, a PNG / TIFF profile left out for its colour space)
            image.info = {key: value for key, value in image.info.items() if key == "transparency"}
            extra = {"exif": exif} if exif else {}
            if icc:
                extra["icc_profile"] = icc
            if output_format == "jpeg":
                image.save(target, "JPEG", quality=92, **extra)
            else:
                image.save(target, output_format.upper(), **extra)
            files.append(target)
            lines.append(f"Saved {target} ({image.width}x{image.height}, {note}" + "".join(f"; {k}" for k in kept) + ").")
        if arguments.get("layers"):
            if family != "psd":
                lines.append("layers=true applies to PSD files only.")
            else:
                lines += _export_layers(path, outputs, stem, cfg, files)
        return lines, files


def _write_exr(path: Path, family: str, target: Path, compression: str, cfg, max_px: int) -> str:
    import numpy as np
    from PIL import Image

    from engine.formats.photos.convert import output_metadata, preview_image
    from engine.formats.photos.exr import exr_planes, write_exr

    if family == "exr":
        _exr, planes = exr_planes(path, cfg.max_bytes, cfg.max_pixels)
        float_planes = {k: v for k, v in planes.items() if v.dtype != np.uint32}
        if not float_planes:
            write_exr(target, planes, compression, "uint")
            return f"Saved {target} ({len(planes)} uint channels, {compression} compression)."
        write_exr(target, float_planes, compression, "half")
        dropped = sorted(set(planes) - set(float_planes))
        extra = f"; uint channels not kept: {', '.join(dropped)}" if dropped else ""
        return f"Saved {target} ({', '.join(sorted(float_planes))} as half floats, {compression} compression{extra})."
    image, note = preview_image(path, cfg)
    if max_px and max(image.size) > max_px:
        image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    exif, icc, _kept = output_metadata(path, image, image.mode, cfg)
    dropped = " and ".join(name for name, value in (("EXIF", exif), ("ICC profile", icc)) if value)
    dropped = f"; the source's {dropped} not written (this EXR writer keeps neither)" if dropped else ""
    rgba = np.asarray(image.convert("RGBA")).astype(np.float32) / 255
    linear = np.where(rgba[..., :3] <= 0.04045, rgba[..., :3] / 12.92, ((rgba[..., :3] + 0.055) / 1.055) ** 2.4)
    planes = {"R": linear[..., 0], "G": linear[..., 1], "B": linear[..., 2]}
    if image.mode in ("RGBA", "LA"):
        planes["A"] = rgba[..., 3]
    write_exr(target, planes, compression, "half")
    return (f"Saved {target} ({image.width}x{image.height}, linear half floats from the {note}, "
            f"{compression} compression; an 8-bit source has no extra dynamic range{dropped}).")


def _export_layers(path: Path, outputs: Path, stem: str, cfg, files: list[Path]) -> list[str]:
    from engine.formats.photos.psd import layer_images

    _psd, layers = layer_images(path, cfg.max_bytes, cfg.max_pixels, int(cfg.max_layers_exported))
    lines = [f"Layers exported as PNG ({len(layers)}; offsets are the layer's position in the document):"]
    for number, (layer, image) in enumerate(reversed(layers), 1):
        label = layer.name or f"layer {layer.index}"
        if image is None:
            lines.append(f"  - {label}: not exported (empty, {layer.kind}, or over the pixel limit)")
            continue
        target = free_target(outputs, f"{stem}_layer{number:02d}_{_stem(label)[:40]}", ".png")
        image.save(target, "PNG")
        files.append(target)
        state = "" if layer.visible else ", hidden"
        lines.append(f"  - {label}: {target.name} ({image.width}x{image.height} at {layer.left},{layer.top}, "
                     f"{layer.blend}, opacity {round(layer.opacity * 100 / 255)}%{state})")
    return lines
