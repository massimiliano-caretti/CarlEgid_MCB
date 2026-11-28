"""
Multi-frame raster images: GIF, APNG and animated WebP (frames, timing, loop), multi-page TIFF (pages, compression,
resolution) and JPEG XL (through pillow-jxl-plugin when installed) — read with Pillow, frame by frame,
with the pixel and frame limits; contact sheets of frames / pages; animations written as GIF, APNG or WebP and
pages as a multi-page TIFF.

Pillow gives every frame of a GIF / APNG / WebP already composited over the previous ones (disposal and blending
applied), so an exported frame is what a viewer shows at that moment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_pixels, check_size, guarded, limits

TIFF_COMPRESSIONS = {"raw": "none", "tiff_lzw": "LZW", "tiff_adobe_deflate": "Deflate", "tiff_deflate": "Deflate",
                     "packbits": "PackBits", "jpeg": "JPEG", "group3": "CCITT G3", "group4": "CCITT G4",
                     "tiff_ccitt": "CCITT", "webp": "WebP", "lzma": "LZMA", "zstd": "Zstandard"}
SHEET_CELL = 240
SHEET_COLUMNS = 6
MAX_SHEET_FRAMES = 36


def jxl_available() -> bool:
    try:
        import pillow_jxl  # noqa: F401  (registers the JXL format in Pillow)
    except ImportError:
        return False
    return True


@dataclass
class Frame:
    index: int
    width: int
    height: int
    duration_ms: int = 0
    mode: str = ""
    extra: str = ""


@dataclass
class MultiImage:
    format: str
    width: int
    height: int
    frames: list[Frame] = field(default_factory=list)
    frame_count: int = 0
    loop: int | None = None            # 0 = forever
    mode: str = ""
    info: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return sum(frame.duration_ms for frame in self.frames)


def _open(path: Path):
    from PIL import Image

    if Path(path).suffix.lower() == ".jxl" and not jxl_available():
        raise GraphicsError("JPEG XL needs pillow-jxl-plugin in CarlEgid's Python (not installed)")
    elif Path(path).suffix.lower() == ".jxl":
        import pillow_jxl  # noqa: F401
    check_size(path)
    try:
        picture = Image.open(path)
    except (OSError, SyntaxError) as exc:
        raise GraphicsError(f"image not readable: {exc}") from exc
    check_pixels(*picture.size)
    return picture


@guarded
def read_multi(path: Path) -> MultiImage:
    picture = _open(path)
    with picture:
        count = getattr(picture, "n_frames", 1)
        name = {"GIF": "GIF", "PNG": "APNG" if count > 1 else "PNG", "WEBP": "animated WebP" if count > 1 else "WebP",
                "TIFF": "TIFF", "JXL": "JPEG XL"}.get(picture.format, picture.format or "image")
        image = MultiImage(name, picture.width, picture.height, frame_count=count, mode=picture.mode)
        image.loop = picture.info.get("loop")
        if picture.format == "TIFF":
            dpi = picture.info.get("dpi")
            if dpi:
                image.info["resolution"] = f"{float(dpi[0]):g} x {float(dpi[1]):g} dpi"
        for index in range(min(count, limits().max_frames)):
            try:
                picture.seek(index)
            except EOFError:
                image.notes.append(f"the file ends after {index} frames")
                break
            if picture.format == "WEBP":
                picture.load()                         # WebP gives a frame's duration once it is decoded
            extra = ""
            if picture.format == "TIFF":
                compression = TIFF_COMPRESSIONS.get(picture.info.get("compression", ""),
                                                    picture.info.get("compression", ""))
                extra = ", ".join(filter(None, [compression and f"{compression} compression",
                                                _tiff_page_name(picture)]))
            image.frames.append(Frame(index, picture.width, picture.height, int(picture.info.get("duration", 0) or 0),
                                      picture.mode, extra))
        if count > limits().max_frames:
            image.notes.append(f"only the first {limits().max_frames} frames are listed")
    return image


def _tiff_page_name(picture) -> str:
    try:
        tags = picture.tag_v2
    except AttributeError:
        return ""
    name = tags.get(285) or tags.get(270)                    # PageName, ImageDescription
    return f"\"{str(name)[:60]}\"" if name else ""


def frames(path: Path, start: int = 0, count: int | None = None) -> list:
    """RGBA images of the frames / pages from start (bounded by graphics.max_frames)."""
    with _open(path) as picture:
        total = getattr(picture, "n_frames", 1)
    last = min(total, start + (count or total), start + limits().max_frames)
    images = frames_at(path, range(start, last))
    if not images:
        raise GraphicsError(f"no frame {start + 1} (the file has {total})")
    return images


def frames_at(path: Path, indices) -> list:
    """RGBA images of the frames / pages at the given indices (ascending); the others are never converted."""
    images = []
    with _open(path) as picture:
        total = getattr(picture, "n_frames", 1)
        for index in sorted(set(indices)):
            if not 0 <= index < total:
                continue
            picture.seek(index)
            check_pixels(*picture.size)
            images.append(picture.convert("RGBA"))
    return images


def sheet_indices(count: int) -> list[int]:
    """The frames a contact sheet shows: all of them, or MAX_SHEET_FRAMES evenly picked (as contact_sheet picks)."""
    if count <= MAX_SHEET_FRAMES:
        return list(range(count))
    step = count / MAX_SHEET_FRAMES
    return [int(i * step) for i in range(MAX_SHEET_FRAMES)]


def describe(path: Path, image: MultiImage) -> str:
    kind = "pages" if image.format == "TIFF" else "frames"
    head = f"{image.format} {Path(path).name}: {image.width}x{image.height}, {image.mode}, {image.frame_count} {kind}"
    if image.format != "TIFF" and image.frame_count > 1:
        seconds = image.duration_ms / 1000
        head += f", {seconds:.2f} s" + (", loops forever" if image.loop == 0 else
                                        f", plays {image.loop + 1} times" if isinstance(image.loop, int) else "")
        if image.duration_ms:
            head += f", about {len(image.frames) / max(seconds, 1e-3):.1f} frames per second"
    lines = [head + "."]
    for key, value in image.info.items():
        lines.append(f"{key}: {value}")
    if image.frame_count > 1 or image.format == "TIFF":
        shown = image.frames[:60]
        for frame in shown:
            parts = [f"{frame.width}x{frame.height}", frame.mode]
            if frame.duration_ms:
                parts.append(f"{frame.duration_ms} ms")
            if frame.extra:
                parts.append(frame.extra)
            lines.append(f"  {kind[:-1]} {frame.index + 1}: " + ", ".join(parts))
        if len(image.frames) > len(shown):
            lines.append(f"  ... {len(image.frames) - len(shown)} more")
    lines += image.notes
    return "\n".join(lines)


def short_description(path: Path) -> str:
    image = read_multi(path)
    if image.frame_count > 1 and image.format != "TIFF":
        return f"{image.format} {image.width}x{image.height}, {image.frame_count} frames, {image.duration_ms / 1000:.1f} s"
    if image.format == "TIFF":
        return f"TIFF {image.width}x{image.height} {image.mode}, {image.frame_count} pages"
    return f"{image.format} {image.width}x{image.height} {image.mode}"


def contact_sheet(images: list, labels: list[str] | None = None, cell: int = SHEET_CELL):
    """A grid of thumbnails (at most MAX_SHEET_FRAMES, evenly picked) on a checkerboard, with labels."""
    from PIL import Image, ImageDraw

    from engine.formats.graphics.raster import font

    if not images:
        raise GraphicsError("no frames")
    picked = sheet_indices(len(images))
    columns = min(SHEET_COLUMNS, len(picked))
    rows = (len(picked) + columns - 1) // columns
    label_h = 18
    sheet = Image.new("RGBA", (columns * cell, rows * (cell + label_h)), (255, 255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    face = font(12)
    for slot, index in enumerate(picked):
        x, y = (slot % columns) * cell, (slot // columns) * (cell + label_h)
        for cy in range(0, cell, 16):                 # checkerboard: transparency stays visible
            for cx in range(0, cell, 16):
                if (cx // 16 + cy // 16) % 2:
                    draw.rectangle((x + cx, y + cy, x + cx + 15, y + cy + 15), fill=(232, 232, 232, 255))
        thumb = images[index].convert("RGBA").copy()
        thumb.thumbnail((cell - 8, cell - 8))
        sheet.alpha_composite(thumb, (x + (cell - thumb.width) // 2, y + (cell - thumb.height) // 2))
        text = labels[index] if labels and index < len(labels) else str(index + 1)
        draw.text((x + 4, y + cell + 2), text, fill=(50, 50, 50, 255), font=face)
    return sheet.convert("RGB")


def write_animation(images: list, target: Path, fmt: str, durations: list[int] | int = 100, loop: int = 0,
                    max_px: int | None = None) -> Path:
    """GIF / APNG / WebP from RGBA frames (all fitted to the first frame's size)."""
    from PIL import Image

    if not images:
        raise GraphicsError("no frames to write")
    if len(images) > limits().max_frames:
        raise GraphicsError(f"too many frames (at most {limits().max_frames})")
    size = images[0].size
    if max_px and max(size) > max_px:
        factor = max_px / max(size)
        size = (max(1, round(size[0] * factor)), max(1, round(size[1] * factor)))
    prepared = []
    for picture in images:
        frame = picture.convert("RGBA")
        if frame.size != size:
            canvas = Image.new("RGBA", size, (0, 0, 0, 0))
            frame = frame.copy()
            frame.thumbnail(size, Image.Resampling.LANCZOS)
            canvas.paste(frame, ((size[0] - frame.width) // 2, (size[1] - frame.height) // 2))
            frame = canvas
        prepared.append(frame)
    timing = durations if isinstance(durations, list) else [int(durations)] * len(prepared)
    timing = [max(10, int(t)) for t in (timing + [timing[-1] if timing else 100] * len(prepared))[:len(prepared)]]
    if fmt == "gif":
        frames_out = [_gif_frame(frame) for frame in prepared]
        frames_out[0].save(target, "GIF", save_all=True, append_images=frames_out[1:], duration=timing, loop=loop,
                           disposal=2, optimize=False)
    elif fmt == "apng":
        prepared[0].save(target, "PNG", save_all=True, append_images=prepared[1:], duration=timing, loop=loop,
                         disposal=1)
    elif fmt == "webp":
        prepared[0].save(target, "WEBP", save_all=True, append_images=prepared[1:], duration=timing, loop=loop,
                         lossless=False, quality=90)
    else:
        raise GraphicsError("animation formats: gif, apng, webp")
    return target


def _gif_frame(frame):
    """A palette frame with index 255 kept for transparency (alpha below 128)."""
    from PIL import Image

    alpha = frame.getchannel("A")
    paletted = frame.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    if alpha.getextrema()[0] < 128:
        mask = alpha.point(lambda value: 255 if value < 128 else 0)
        paletted.paste(255, mask=mask)
        paletted.info["transparency"] = 255
    return paletted


def write_pages(images: list, target: Path, compression: str = "tiff_deflate") -> Path:
    if not images:
        raise GraphicsError("no pages to write")
    pages = [picture.convert("RGBA") if picture.mode in ("RGBA", "LA", "PA") else picture.convert("RGB")
             for picture in images]
    pages[0].save(target, "TIFF", save_all=True, append_images=pages[1:], compression=compression)
    return target
