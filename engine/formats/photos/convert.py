"""
The photo formats for the rest of CarlEgid: descriptions, previews, and the conversions that let the image tools
accept them.

  describe()          the full text of inspect_file / summarize_document (structure, layers, EXIF, channels)
  short_description() one line (the note next to an image attachment)
  preview_image()     an RGB(A) PIL image: PSD composite, RAW embedded JPEG (EXIF orientation applied), EXR tone
                      map, HEIF / AVIF through an installed decoder; with the note saying what it is
  vision_bytes()      PNG / JPEG bytes sent to a vision model instead of the file (encode_image, setting
                      photos.vision_previews): models get pixels they can decode, never a raw PSD / CR2 / EXR
  browser_preview()   a cached JPEG / PNG for the web chat (GET /api/files/{id}?preview=1)
  png_for_tools()     a PNG copy for edit_image / upscale_image (ComfyUI cannot read these formats)
  output_metadata()   the EXIF (orientation reset: the pixels are upright) and ICC profile saved with a convert_photo
                      result

configure() is called once at start-up with the `photos` settings; until then the dataclass defaults apply.
"""

from __future__ import annotations

import hashlib
import io
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from engine.formats.photos import PhotoError, guarded, photo_family

logger = logging.getLogger(__name__)


@dataclass
class PhotoConfig:
    vision_previews: bool = True
    vision_max_px: int = 2048
    preview_px: int = 1600
    max_file_mb: int = 2048
    max_megapixels: int = 120
    max_layers_listed: int = 300
    max_layers_exported: int = 200

    @property
    def max_bytes(self) -> int:
        return int(self.max_file_mb) * 1024 * 1024

    @property
    def max_pixels(self) -> int:
        return int(self.max_megapixels) * 1_000_000


_CONFIG = PhotoConfig()
_NOTES: "OrderedDict[tuple, str]" = OrderedDict()
_NOTES_LOCK = threading.Lock()


def configure(settings) -> None:
    """Applies the `photos` settings section (engine/core/settings/ PhotoSettings)."""
    global _CONFIG
    give_to_the_context_builder()                      # the vision previews of the chat context, configured or not
    if settings is None:
        return
    _CONFIG = PhotoConfig(**{k: getattr(settings, k) for k in PhotoConfig.__dataclass_fields__ if hasattr(settings, k)})


def config() -> PhotoConfig:
    return _CONFIG


# --------------------------------------------------------------------------- #
# Preview images
# --------------------------------------------------------------------------- #

@guarded
def preview_image(path: Path, cfg: PhotoConfig | None = None, develop: bool = False):
    """(PIL image, note) of a photo file; PhotoError with the reason when it cannot be shown."""
    cfg = cfg or _CONFIG
    family = photo_family(path)
    if family == "psd":
        from engine.formats.photos.psd import composite_image

        return composite_image(path, cfg.max_bytes, cfg.max_pixels)
    if family == "raw":
        from engine.formats.photos import raw

        failed = ""
        if develop:                                # the slow path, only on request; the preview stays the fallback
            try:
                return (raw.develop(path, cfg.max_bytes, cfg.max_pixels),
                        "full development of the RAW sensor data by rawpy (LibRaw), camera white balance")
            except PhotoError as exc:
                failed = f" (full development not possible: {exc})"
        data, info = raw.preview_jpeg(path, cfg.max_bytes)
        if info.preview.pixels > cfg.max_pixels:            # the SOF size, checked before Pillow decodes anything
            raise PhotoError(f"the embedded preview ({info.preview.width}x{info.preview.height}) is over the pixel "
                             f"limit ({cfg.max_megapixels} MP)")
        return _oriented_jpeg(data, info.exif.get("orientation")), raw.PREVIEW_NOTE + failed
    if family == "exr":
        from engine.formats.photos.exr import exr_preview

        return exr_preview(path, cfg.max_bytes, cfg.max_pixels)
    if family == "heif":
        from engine.formats.photos.heif import decode_heif, read_heif

        info = read_heif(path, cfg.max_bytes)
        return decode_heif(path, info), f"{info.format} image decoded"
    raise PhotoError("not a photo format handled here")


def _oriented_jpeg(data: bytes, orientation):
    from PIL import Image, ImageOps

    image = Image.open(io.BytesIO(data))
    image.load()
    own = image.getexif().get(0x0112)
    if own:
        return ImageOps.exif_transpose(image)
    methods = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
               5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
               8: Image.Transpose.ROTATE_90}
    if isinstance(orientation, int) and orientation in methods:
        return image.transpose(methods[orientation])
    return image


def encode(image, max_px: int) -> tuple[bytes, str]:
    """(bytes, media type): JPEG for opaque images, PNG when there is transparency; longest side at most max_px."""
    from PIL import Image

    image = image.copy()
    if max_px and max(image.size) > max_px:
        image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
        image.convert("RGBA").save(buffer, "PNG", optimize=False)
        return buffer.getvalue(), "image/png"
    image.convert("RGB").save(buffer, "JPEG", quality=90)
    return buffer.getvalue(), "image/jpeg"


def vision_bytes(path: Path) -> bytes | None:
    """What a vision model receives for a photo file (None: it cannot be shown). Other files: not called."""
    try:
        image, _note = preview_image(Path(path))
        return encode(image, _CONFIG.vision_max_px)[0]
    except (PhotoError, OSError, ValueError, MemoryError) as exc:
        logger.info("Photo not converted for the vision model (%s): %s", Path(path).name, exc)
        return None


def browser_preview(path: Path, cache_dir: Path) -> tuple[Path, str] | None:
    """A cached JPEG / PNG of a photo file for the web chat (None: it cannot be converted)."""
    path = Path(path)
    stat = path.stat()
    key = hashlib.sha256(f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{_CONFIG.preview_px}".encode()).hexdigest()[:32]
    for suffix, media in ((".jpg", "image/jpeg"), (".png", "image/png")):
        cached = cache_dir / f"{key}{suffix}"
        if cached.is_file():
            return cached, media
    try:
        image, _note = preview_image(path)
        data, media = encode(image, _CONFIG.preview_px)
    except (PhotoError, OSError, ValueError, MemoryError) as exc:
        logger.info("Photo preview not made (%s): %s", path.name, exc)
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{key}{'.png' if media == 'image/png' else '.jpg'}"
    partial = target.with_suffix(f".{threading.get_ident()}.partial")
    partial.write_bytes(data)
    partial.replace(target)
    return target, media


def png_for_tools(path: Path, folder: Path) -> Path:
    """The photo as a full-size PNG in folder (edit_image, upscale_image); other files are returned unchanged."""
    path = Path(path)
    if photo_family(path) is None:
        return path
    image, _note = preview_image(path)
    target = Path(folder) / f"{path.stem}.png"
    image.save(target, "PNG")
    return target


# --------------------------------------------------------------------------- #
# Metadata of converted images (convert_photo)
# --------------------------------------------------------------------------- #

ICC_SPACES = {"RGB": b"RGB ", "RGBA": b"RGB ", "L": b"GRAY", "LA": b"GRAY"}
# Decoder metadata (Pillow info keys) convert_photo never writes: XMP packets and comments are free text
UNCOPIED_INFO = (("xmp", "XMP"), ("XML:com.adobe.xmp", "XMP"), ("comment", "comment"))


def output_metadata(path: Path, image, mode: str, cfg: PhotoConfig | None = None, *,
                    keep_gps: bool = False) -> tuple[bytes | None, bytes | None, list[str]]:
    """
    (EXIF block, ICC profile, notes) to save with an image of `mode` converted from a photo file (convert_photo:
    png / jpeg / tiff / webp; Pillow's save(exif=..., icc_profile=...)).

    The pixels of preview_image() are upright (the RAW and HEIF orientation is applied), so the EXIF Orientation is
    written as 1: a viewer never rotates them a second time. The other EXIF tags come from the decoded image (the
    embedded camera JPEG, the HEIF decoder), then from the PSD resource or the RAW container (tiff.portable_exif:
    the maker note, thumbnails, XMP and pointers into the source are left out; PixelX/YDimension give the new size).
    The GPS position is left out (with a note) unless keep_gps=True: converted files can end up in shared artifacts.
    The ICC profile (the decoder's, else the PSD's) is kept when its colour space matches the saved pixels: the
    CMYK or grayscale profile of a document whose pixels became RGB would be wrong, so it is left out with a note.
    The decoder's XMP packet and comment are never copied (a note says so): they are free text, and an XMP packet
    can repeat the GPS position. EXR files have neither.
    """
    from engine.formats.photos.tiff import has_gps, portable_exif_from_blocks

    cfg = cfg or _CONFIG
    family = photo_family(path)
    notes: list[str] = []
    icc = image.info.get("icc_profile") or None
    blocks = [image.info["exif"]] if isinstance(image.info.get("exif"), (bytes, bytearray)) else []
    try:
        if family == "psd":
            from engine.formats.photos.psd import embedded_metadata

            psd_icc, psd_exif = embedded_metadata(path, cfg.max_bytes)
            icc = icc or psd_icc
            blocks += [psd_exif] if psd_exif else []
        elif family == "raw":
            from engine.formats.photos.raw import container_exif

            container = container_exif(path, cfg.max_bytes, keep_gps=True)        # filtered below
            blocks += [container] if container else []
    except PhotoError as exc:
        notes.append(f"source metadata not read: {exc}")
    exif = portable_exif_from_blocks(blocks, image.size, keep_gps=keep_gps) if blocks else None
    if not keep_gps and blocks and has_gps(blocks):
        notes.append("GPS position not kept (keep_gps=true keeps it)")
    if icc is not None and (len(icc) < 128 or ICC_SPACES.get(mode) != bytes(icc[16:20])):
        space = bytes(icc[16:20]).decode("latin-1").strip() or "unknown"
        notes.append(f"ICC profile not kept: it describes {space} colours, the saved pixels are {mode}")
        icc = None
    if exif:
        notes.append("EXIF kept, orientation set to normal (the pixels are saved upright)")
    if icc:
        notes.append("ICC profile kept")
    uncopied = sorted({name for key, name in UNCOPIED_INFO if image.info.get(key)})      # "XMP" before "comment"
    if uncopied:
        notes.append(f"{' and '.join(uncopied)} not copied (free text that can repeat the location)")
    return exif, icc, notes


# --------------------------------------------------------------------------- #
# Descriptions
# --------------------------------------------------------------------------- #

@guarded
def describe(path: Path, cfg: PhotoConfig | None = None) -> str:
    cfg = cfg or _CONFIG
    family = photo_family(path)
    if family == "psd":
        return _describe_psd(path, cfg)
    if family == "raw":
        return _describe_raw(path, cfg)
    if family == "exr":
        return _describe_exr(path, cfg)
    if family == "heif":
        return _describe_heif(path, cfg)
    raise PhotoError("not a photo format handled here")


def _describe_psd(path: Path, cfg: PhotoConfig) -> str:
    from engine.formats.photos.psd import read_psd

    psd = read_psd(path, cfg.max_bytes)
    head = (f"Photoshop {psd.format} file {Path(path).name}: {psd.width}x{psd.height} pixels, {psd.mode_name}, "
            f"{psd.depth} bit, {psd.channels} channels")
    if psd.resolution:
        head += f", {psd.resolution:g} ppi"
    if psd.icc:
        head += ", ICC profile embedded"
    lines = [head + "."]
    shown = [layer for layer in reversed(psd.layers) if layer.kind != "group end"]          # top layer first
    if shown:
        hidden = sum(1 for layer in shown if not layer.visible)
        groups = sum(1 for layer in shown if layer.kind == "group")
        lines.append(f"Layers ({len(shown) - groups} layers, {groups} groups, {hidden} hidden; top first):")
        for layer in shown[:cfg.max_layers_listed]:
            parts = [layer.kind]
            if layer.kind != "group":
                parts.append(f"{layer.width}x{layer.height} at ({layer.left}, {layer.top})")
            parts.append(layer.blend)
            parts.append(f"opacity {round(layer.opacity * 100 / 255)}%")
            if not layer.visible:
                parts.append("hidden")
            if layer.clipping:
                parts.append("clipping mask")
            if layer.mask_bounds:
                parts.append("layer mask")
            lines.append(f"{'  ' * (layer.depth + 1)}- {layer.name or '(unnamed)'}: {', '.join(parts)}")
        if len(shown) > cfg.max_layers_listed:
            lines.append(f"  ... {len(shown) - cfg.max_layers_listed} more layers")
    else:
        lines.append("No layers (a flat image).")
    if psd.mode == 4:
        lines.append("CMYK is converted to RGB with a simple formula (no ICC colour management).")
    return "\n".join(lines)


def _describe_raw(path: Path, cfg: PhotoConfig) -> str:
    from engine.formats.photos import raw
    from engine.formats.photos.tiff import facts_text

    info = raw.read_raw(path, cfg.max_bytes)
    lines = [f"{info.format} camera RAW file {Path(path).name} ({info.container} container)."]
    lines += facts_text(info.exif)
    if info.sensor:
        lines.append(f"Sensor data: {info.sensor[0]}x{info.sensor[1]}" + (f", {info.bits} bit" if info.bits else ""))
    if info.previews:
        sizes = ", ".join(f"{p.width}x{p.height}" for p in info.previews[:6])
        lines.append(f"Embedded JPEG previews: {sizes} (the largest is used).")
        lines.append(f"The image shown is {raw.PREVIEW_NOTE}.")
    else:
        lines.append("No embedded JPEG preview found.")
    if raw.rawpy_available():
        lines.append("rawpy (LibRaw) is installed: convert_photo with develop=true makes a full development.")
    else:
        lines.append("A full development of the sensor data needs rawpy (LibRaw), not installed.")
    return "\n".join(lines)


def _describe_exr(path: Path, cfg: PhotoConfig) -> str:
    import numpy as np

    from engine.formats.photos.exr import LINE_ORDERS, exr_planes, read_exr

    exr = read_exr(path, cfg.max_bytes)
    first = exr.parts[0]
    lines = [f"OpenEXR file {Path(path).name}: {first.width}x{first.height} pixels, {first.kind}, "
             f"{first.compression_name} compression" + (f", {len(exr.parts)} parts" if exr.multipart else "") + "."]
    for number, part in enumerate(exr.parts):
        prefix = f"Part {number} ({part.value('name') or 'unnamed'}): " if exr.multipart else ""
        channels = ", ".join(f"{c.name} ({c.type_name}" + (f", sampling {c.x_sampling}x{c.y_sampling}"
                                                            if (c.x_sampling, c.y_sampling) != (1, 1) else "") + ")"
                             for c in part.channels[:64])
        more = f" and {len(part.channels) - 64} more" if len(part.channels) > 64 else ""
        lines.append(f"{prefix}{len(part.channels)} channels: {channels}{more}")
    attributes = []
    for name, (kind, value) in first.attributes.items():
        if name in ("channels",):
            continue
        if kind == "preview" and isinstance(value, tuple):
            value = f"{value[0]}x{value[1]} RGBA"
        elif kind == "lineOrder":
            value = LINE_ORDERS.get(value, value)
        elif kind == "compression":
            value = first.compression_name
        text = str(value)
        attributes.append(f"  {name} ({kind}): {text[:200]}")
    lines.append("Header attributes:")
    lines += attributes[:80]
    try:
        _exr, planes = exr_planes(path, cfg.max_bytes, cfg.max_pixels)
        stats = []
        for name, plane in list(planes.items())[:16]:
            finite = plane[np.isfinite(plane)] if plane.dtype != np.uint32 else plane
            if finite.size:
                with np.errstate(over="ignore", invalid="ignore"):
                    mean = float(finite.astype(np.float64).mean())
                stats.append(f"  {name}: min {float(finite.min()):.4g}, max {float(finite.max()):.4g}, "
                             f"mean {mean:.4g}")
        lines.append("Pixel values:")
        lines += stats
    except PhotoError as exc:
        lines.append(f"Pixels not decoded: {exc}")
    return "\n".join(lines)


def _describe_heif(path: Path, cfg: PhotoConfig) -> str:
    from engine.formats.photos.heif import decoder_for, missing_decoder_message, read_heif
    from engine.formats.photos.tiff import facts_text

    info = read_heif(path, cfg.max_bytes)
    head = f"{info.format} image {Path(path).name} (brand {info.major_brand}): {info.coding}"
    if info.width:
        head += f", {info.width}x{info.height} pixels"
    if info.tiles:
        head += f" in {info.tiles} tiles"
    if info.bit_depth:
        head += f", {info.bit_depth} bit"
    if info.rotation:
        head += f", rotated {info.rotation} degrees on display"
    if info.mirrored:
        head += ", mirrored"
    if info.alpha:
        head += ", alpha channel"
    lines = [head + ".", f"Images: {info.images}, thumbnails: {info.thumbnails}."]
    lines += facts_text(info.exif)
    decoder = decoder_for(info)
    lines.append(f"Pixels decoded with {decoder}." if decoder else f"Pixels not decoded: {missing_decoder_message(info)}.")
    return "\n".join(lines)


@guarded
def short_description(path: Path, cfg: PhotoConfig | None = None) -> str:
    """One line: format, size, the key fact, and what a model is shown."""
    cfg = cfg or _CONFIG
    family = photo_family(path)
    if family == "psd":
        from engine.formats.photos.psd import read_psd

        psd = read_psd(path, cfg.max_bytes)
        layers = sum(1 for layer in psd.layers if layer.kind not in ("group", "group end"))
        return (f"Photoshop {psd.format} {psd.width}x{psd.height} {psd.mode_name} {psd.depth}-bit, {layers} layers; "
                "shown as its composite image")
    if family == "raw":
        from engine.formats.photos import raw

        info = raw.read_raw(path, cfg.max_bytes)
        camera = f", {info.exif['camera']}" if info.exif.get("camera") else ""
        if info.preview is None:
            return f"{info.format} camera RAW{camera}; no embedded preview to show"
        return f"{info.format} camera RAW{camera}; shown as {raw.PREVIEW_NOTE}"
    if family == "exr":
        from engine.formats.photos.exr import read_exr

        exr = read_exr(path, cfg.max_bytes)
        part = exr.parts[0]
        names = "".join(c.name for c in part.channels) if len(part.channels) <= 6 else f"{len(part.channels)} channels"
        return (f"OpenEXR {part.width}x{part.height} {names} {part.compression_name}; "
                "shown as a tone-mapped preview")
    if family == "heif":
        from engine.formats.photos.heif import decoder_for, missing_decoder_message, read_heif

        info = read_heif(path, cfg.max_bytes)
        size = f" {info.width}x{info.height}" if info.width else ""
        if decoder_for(info):
            return f"{info.format}{size} {info.coding}"
        return f"{info.format}{size} {info.coding}; cannot be shown: {missing_decoder_message(info)}"
    raise PhotoError("not a photo format handled here")


def vision_note(path: Path) -> str:
    """The note added to an image attachment line for a photo file ("" for other files), cached per file version."""
    path = Path(path)
    if photo_family(path) is None or not _CONFIG.vision_previews:
        return ""
    try:
        stat = path.stat()
    except OSError:
        return ""
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _NOTES_LOCK:
        if key in _NOTES:
            return _NOTES[key]
    try:
        note = short_description(path)
    except (PhotoError, OSError, ValueError, MemoryError) as exc:
        note = f"photo file not readable: {exc}"
    with _NOTES_LOCK:
        _NOTES[key] = note
        while len(_NOTES) > 256:
            _NOTES.popitem(last=False)
    return note


# --------------------------------------------------------------------------- #
# The vision model's side (engine/llm/context/context_builder/attachments.py)
# --------------------------------------------------------------------------- #

def vision_preview(path: str) -> bytes | None:
    """A photo file's preview for the vision model (photos.vision_previews; b"" = not convertible); None = not a photo
    file, or the setting off: the file is sent as it is."""
    if photo_family(path) is None or not _CONFIG.vision_previews:
        return None
    return vision_bytes(Path(path)) or b""


def give_to_the_context_builder() -> None:
    from engine.llm.context.context_builder import attachments

    attachments.PHOTOS = (vision_preview, lambda path: vision_note(Path(path)))
