"""
Drawing of medical images (Pillow): window level / width to 8-bit, slices with their true proportions, the
three-plane preview, frame strips, cine to GIF (Pillow) and MP4 (ffmpeg in the sandbox, when installed).

Window: the DICOM linear VOI function (PS3.3 C.11.2.1.2): below center - width/2 black, above center + width/2
white. The window comes from the request (a preset or center / width), else the file (WindowCenter / WindowWidth),
else the 1st-99th percentile of the image ("auto"). MONOCHROME1 images are inverted after the window. Presets exist
for CT in Hounsfield units (WINDOW_PRESETS); the other modalities have "auto" and "full" (minimum .. maximum).

Every preview carries the line "Not a medical device - not for diagnosis" under the image.
"""

from __future__ import annotations

import io
import shutil
import tempfile
from pathlib import Path

import numpy as np

FOOTER = "CarlEgid - not a medical device, not for diagnosis"
# CT windows (center, width) in Hounsfield units
WINDOW_PRESETS: dict[str, dict[str, tuple[float, float]]] = {
    "CT": {"brain": (40, 80), "subdural": (75, 215), "stroke": (40, 40), "soft_tissue": (40, 400),
           "abdomen": (60, 400), "liver": (60, 160), "mediastinum": (50, 350), "lung": (-600, 1500),
           "bone": (400, 1800), "temporal_bone": (600, 2800)},
}
GENERIC_PRESETS = ("file", "auto", "full")
MAX_GIF_PX = 512


class Window:
    """A window (center, width) with the name it came from."""

    def __init__(self, center: float, width: float, source: str):
        self.center, self.width, self.source = float(center), max(float(width), 1e-6), source

    def text(self) -> str:
        return f"window {self.source}: center {self.center:.6g}, width {self.width:.6g}"


def presets_for(modality: str) -> list[str]:
    return [*GENERIC_PRESETS, *WINDOW_PRESETS.get((modality or "").upper(), {})]


def choose_window(image: np.ndarray, modality: str, file_window: tuple[float, float] | None,
                  preset: str | None = None, center: float | None = None, width: float | None = None) -> Window:
    """The window of a request (see the module text); an unknown preset name falls back to the file / auto."""
    if center is not None and width is not None:
        return Window(center, width, "given")
    name = (preset or "").strip().lower().replace(" ", "_").replace("-", "_")
    table = WINDOW_PRESETS.get((modality or "").upper(), {})
    if name in table:
        return Window(*table[name], name)
    finite = image[np.isfinite(image)] if np.issubdtype(image.dtype, np.floating) else image.reshape(-1)
    if finite.size == 0:
        return Window(0, 1, "empty")
    if name == "full":
        low, high = float(finite.min()), float(finite.max())
        return Window((low + high) / 2, max(high - low, 1), "full")
    if file_window is not None and name in ("", "file"):
        return Window(file_window[0], file_window[1], "from the file")
    sample = finite.reshape(-1)
    if sample.size > 2_000_000:
        sample = sample[:: sample.size // 2_000_000 + 1]
    low, high = (float(v) for v in np.percentile(sample, [1, 99]))
    if high <= low:
        low, high = float(sample.min()), float(sample.max())
    return Window((low + high) / 2, max(high - low, 1), "auto")


def apply_window(image: np.ndarray, window: Window, invert: bool = False) -> np.ndarray:
    """8-bit grey (or RGB unchanged when the image already has colour channels)."""
    if image.ndim == 3 and image.shape[-1] in (3, 4):
        return np.clip(image, 0, 255).astype(np.uint8) if image.dtype != np.uint8 else image
    low = window.center - window.width / 2
    scaled = (image.astype(np.float32) - low) / window.width
    out = np.clip(np.nan_to_num(scaled) * 255.0, 0, 255).astype(np.uint8)
    return 255 - out if invert else out


def to_pil(pixels: np.ndarray, row_mm: float = 1.0, col_mm: float = 1.0, max_px: int = 512):
    """An 8-bit array as an image with square millimetres, the longer side at most max_px (never enlarged x4+)."""
    from PIL import Image

    image = Image.fromarray(pixels)
    height_mm, width_mm = pixels.shape[0] * (row_mm or 1.0), pixels.shape[1] * (col_mm or 1.0)
    scale = min(max_px / max(height_mm, width_mm, 1e-6), 4.0 / min(row_mm or 1.0, col_mm or 1.0))
    size = (max(1, round(width_mm * scale)), max(1, round(height_mm * scale)))
    return image.resize(size, Image.Resampling.BILINEAR) if size != image.size else image


def _font(size: int = 13):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:                      # an old Pillow without sizes
        return ImageFont.load_default()


def with_footer(image, lines: list[str] | None = None):
    """The image on a dark canvas with its caption lines and FOOTER underneath."""
    from PIL import Image, ImageDraw

    text_lines = [*(lines or []), FOOTER]
    line_px = 17
    canvas = Image.new("RGB", (max(image.width, 360), image.height + line_px * len(text_lines) + 8), (0, 0, 0))
    canvas.paste(image.convert("RGB"), ((canvas.width - image.width) // 2, 0))
    draw = ImageDraw.Draw(canvas)
    for number, line in enumerate(text_lines):
        colour = (255, 200, 80) if line == FOOTER else (230, 230, 230)
        draw.text((6, image.height + 4 + number * line_px), line[:120], fill=colour, font=_font())
    return canvas


def save_png(image, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG", optimize=True)
    return target


def montage(images: list, captions: list[str], lines: list[str] | None = None):
    """Images side by side with a caption above each, then the footer."""
    from PIL import Image, ImageDraw

    gap, caption_px = 8, 18
    width = sum(i.width for i in images) + gap * (len(images) - 1)
    height = max(i.height for i in images) + caption_px
    sheet = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    x = 0
    for image, caption in zip(images, captions):
        draw.text((x + 4, 2), caption[:60], fill=(230, 230, 230), font=_font())
        sheet.paste(image.convert("RGB"), (x, caption_px))
        x += image.width + gap
    return with_footer(sheet, lines)


def png_bytes(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def frame_delay_ms(frame_time_ms: float | None, cine_rate: float | None) -> int:
    if frame_time_ms and frame_time_ms > 0:
        return int(min(max(frame_time_ms, 10), 1000))
    if cine_rate and cine_rate > 0:
        return int(min(max(1000.0 / cine_rate, 10), 1000))
    return 40


def write_gif(frames: list, target: Path, delay_ms: int) -> Path:
    """An animated GIF of the frames (8-bit grey or RGB images), looping."""
    first, *rest = [f.convert("P", palette=0) if f.mode == "RGB" else f.convert("L") for f in frames]
    target.parent.mkdir(parents=True, exist_ok=True)
    first.save(target, format="GIF", save_all=True, append_images=rest, duration=delay_ms, loop=0, optimize=False)
    return target


def find_ffmpeg() -> str | None:
    from engine.core.platform.program_paths import which

    return which("ffmpeg")


def write_mp4(frames: list, target: Path, delay_ms: int, work_parent: Path, timeout_s: float = 300.0) -> Path:
    """
    An MP4 (H.264, or MPEG-4 part 2 when this ffmpeg has no libx264) through ffmpeg in the sandbox: the frames are
    written as PNG into a temporary folder that is the only writable place, network off.
    """
    from engine.formats.common.programs import ConversionFailed, run_program

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg is not installed: the cine is written as GIF only")
    work_parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="cine_", dir=work_parent))
    try:
        for number, frame in enumerate(frames):
            frame.convert("RGB").save(work / f"frame_{number:05d}.png", format="PNG")
        rate = f"{1000.0 / max(delay_ms, 1):.4f}"
        base = [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-framerate", rate, "-i", "frame_%05d.png",
                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p", "-an"]
        last_error: Exception | None = None
        for codec in (["-c:v", "libx264", "-crf", "18"], ["-c:v", "mpeg4", "-q:v", "3"]):
            try:
                run_program([*base, *codec, "cine.mp4"], work, timeout_s=timeout_s)
                if (work / "cine.mp4").is_file() and (work / "cine.mp4").stat().st_size > 0:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(work / "cine.mp4"), target)
                    return target
            except ConversionFailed as exc:
                last_error = exc
        raise ConversionFailed(f"ffmpeg wrote no video: {last_error}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
