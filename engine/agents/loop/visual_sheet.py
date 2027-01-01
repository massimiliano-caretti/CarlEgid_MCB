"""
The one picture a look sends for each kind of visual output (visual_kinds.py): prepared(loop, item, side).

  image     the file, at most `side` pixels a side (visual_look.encoded)
  video     a CONTACT SHEET: the clip's length read by ffprobe, the picture changes found by ffmpeg's scene score
            (video_watch.scene_cuts, reference frames at 160 px: a fraction of a second for a short clip; skipped
            over SCENE_MAX_S), FRAMES moments chosen by video_watch.pick_moments (the middle of each shot; evenly
            spaced when there is no cut), decoded by ONE ffmpeg run (one pass over a short clip, a fast seek per
            moment over a long one), tiled in time order in
            the grid that leaves each frame biggest within side x side, each labelled "<n>  <m:ss.s>"
  page      a screenshot of the top of the page (at most PAGE_HEIGHT px) by kinds/page_media.page_png_top: the PNG
            export's own headless browser, offline, a throw-away profile; an html file is opened with the files of its
            folder (at most PAGE_FILES, PAGE_BYTES), an AppliCE with its version's files from the store, after the
            same ownership check as the artifact tools
  document  the first DOC_PAGES pages side by side, rendered by the document loader's sandboxed pdftoppm (a pptx,
            odp, docx or odt first converted to PDF by LibreOffice, when it is installed)

Each returns a Sheet (the base64 PNG, the frame times, a line for the prompt) or the reason there is none, said in the
"not looked at" note. Every program runs in a worker thread or as a subprocess, bounded in time; the scratch files go
in a private temporary folder removed at the end.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.loop.visual_kinds import DOCUMENT, PAGE, VIDEO, Made

logger = logging.getLogger(__name__)

FRAMES = 6                       # frames of a contact sheet
SCENE_THRESHOLD = 0.3            # ffmpeg's scene score for a picture change (settings.video's default)
SCENE_MAX_S = 180.0              # a longer clip skips the scene search: evenly spaced frames
SCENE_TIMEOUT_S = 30.0
FRAMES_TIMEOUT_S = 40.0
PAGE_HEIGHT = 1600
PAGE_FILES, PAGE_BYTES = 200, 32 * 1024 * 1024
DOC_PAGES = 2
GAP = 4                          # pixels between the tiles


@dataclass
class Sheet:
    image: str                                    # base64 PNG
    detail: str                                   # what the picture is, for the prompt
    frames: list[float] = field(default_factory=list)   # a video: the time of each tile (s)
    duration: float = 0.0


def _png64(picture: Any, side: int) -> str:
    picture = picture.convert("RGB")
    picture.thumbnail((side, side))
    out = io.BytesIO()
    picture.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def stamp(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


# --------------------------------------------------------------------------- #
# The tiles
# --------------------------------------------------------------------------- #

def grid(count: int, width: int, height: int, side: int) -> tuple[int, int, int]:
    """(columns, rows, tile width): the layout that leaves each tile biggest inside side x side."""
    best = (1, count, 1)
    for columns in range(1, count + 1):
        rows = -(-count // columns)
        tile = min((side - GAP * (columns - 1)) / columns, (side - GAP * (rows - 1)) / rows * width / max(1, height))
        if tile > best[2]:
            best = (columns, rows, int(tile))
    return best


def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                             # an old Pillow: the fixed bitmap font
        return ImageFont.load_default()


def tiled(pictures: list, labels: list[str], side: int):
    """The pictures in a grid (time order, left to right, top to bottom), each with its label in a dark box."""
    from PIL import Image, ImageDraw

    width, height = pictures[0].size
    columns, rows, tile = grid(len(pictures), width, height, side)
    tile_h = max(1, int(tile * height / max(1, width)))
    sheet = Image.new("RGB", (columns * tile + GAP * (columns - 1), rows * tile_h + GAP * (rows - 1)), (24, 24, 24))
    font = _font(max(12, tile // 18))
    for index, (picture, label) in enumerate(zip(pictures, labels)):
        x, y = (index % columns) * (tile + GAP), (index // columns) * (tile_h + GAP)
        sheet.paste(picture.convert("RGB").resize((tile, tile_h)), (x, y))
        if label:
            draw = ImageDraw.Draw(sheet)
            box = draw.textbbox((x + 4, y + 4), label, font=font)
            draw.rectangle((box[0] - 3, box[1] - 2, box[2] + 3, box[3] + 2), fill=(0, 0, 0))
            draw.text((x + 4, y + 4), label, fill=(255, 255, 0), font=font)
    return sheet


# --------------------------------------------------------------------------- #
# A video: frames where the picture changes, one contact sheet
# --------------------------------------------------------------------------- #

def even(duration: float, count: int) -> list[float]:
    return [round(duration * (index + 0.5) / count, 2) for index in range(count)]


async def moments(path: Path, duration: float, scratch: Path, count: int = FRAMES) -> list[float]:
    """The times of the frames: the shots' middles where ffmpeg finds picture changes, else evenly spaced."""
    count = max(1, min(count, int(duration / 0.4) or 1))
    if duration <= SCENE_MAX_S:
        from engine.tools.media import video_watch
        try:
            cuts = await video_watch.scene_cuts(path, scratch, SCENE_THRESHOLD, scratch, SCENE_TIMEOUT_S)
        except Exception as exc:                  # the search is an optimisation: evenly spaced frames instead
            logger.info("Visual check: no scene search for %s (%s)", path.name, type(exc).__name__)
            cuts = []
        if cuts:
            return video_watch.pick_moments(duration, cuts, count)
    return even(duration, count)


async def frames(path: Path, times: list[float], scratch: Path, width: int, one_pass: bool = False) -> list[Path]:
    """The frames at `times` by one ffmpeg run, those it could write: a short clip is decoded once and the first frame
    at or after each time kept (0.5 s for a 20 s 720p clip, against 0.9 s for six seeks back to its rare keyframes);
    a long one gets one fast seek per moment. A pass that does not give one frame a moment falls back to the seeks."""
    from engine.core.platform import os_support
    from engine.tools.code.execution import run_process

    targets = [scratch / f"frame_{index + 1:02d}.png" for index in range(len(times))]
    if one_pass:
        chosen = "+".join(f"lt(prev_t\\,{moment:.3f})*gte(t\\,{moment:.3f})" for moment in times)
        await run_process([os_support.program("ffmpeg"), "-y", "-loglevel", "error", "-i", str(path), "-an", "-vf",
                           f"select='{chosen}',scale={width}:-2", "-fps_mode", "passthrough",
                           str(scratch / "frame_%02d.png")], scratch, FRAMES_TIMEOUT_S)
        made = sorted(scratch.glob("frame_*.png"))
        if len(made) == len(times):
            return made
        for stray in made:
            stray.unlink(missing_ok=True)
    command = [os_support.program("ffmpeg"), "-y", "-loglevel", "error"]
    for moment in times:
        command += ["-ss", f"{moment:.2f}", "-i", str(path)]
    for index, target in enumerate(targets):
        command += ["-map", f"{index}:v:0", "-frames:v", "1", "-vf", f"scale={width}:-2", str(target)]
    await run_process(command, scratch, FRAMES_TIMEOUT_S)
    return [target for target in targets if target.is_file()]


async def video_sheet(path: Path, side: int) -> Sheet | str:
    from engine.core.platform import os_support
    if not os_support.find_program("ffmpeg") or not os_support.find_program("ffprobe"):
        return "ffmpeg is not installed here"
    from engine.tools.media.video_editing import probe_media
    try:
        info = await probe_media(path)
    except Exception:                             # not a video ffprobe can read
        return "the file could not be read as a video"
    if not info.duration or info.duration <= 0:
        return "the video has no length"
    with tempfile.TemporaryDirectory(prefix="carlegid-look-") as folder:
        scratch = Path(folder)
        times = await moments(path, float(info.duration), scratch)
        found = set(await frames(path, times, scratch, min(640, side), float(info.duration) <= SCENE_MAX_S))
        shown = [(moment, scratch / f"frame_{index + 1:02d}.png") for index, moment in enumerate(times)
                 if scratch / f"frame_{index + 1:02d}.png" in found]
        if not shown:
            return "no frame of the video could be decoded"

        def build() -> str:
            from PIL import Image
            pictures = []
            for _, target in shown:
                with Image.open(target) as picture:
                    pictures.append(picture.convert("RGB"))
            labels = [f"{number}  {stamp(moment)}" for number, (moment, _) in enumerate(shown, 1)]
            return _png64(tiled(pictures, labels, side), side)
        image = await asyncio.to_thread(build)
        shown = [moment for moment, _ in shown]
    detail = (f"a contact sheet of {len(shown)} frames of the video {path.name} ({info.duration:.1f} s, the whole "
              f"video: frames at {', '.join(stamp(moment) for moment in shown)})")
    return Sheet(image, detail, shown, float(info.duration))


# --------------------------------------------------------------------------- #
# A page: the top of it in the offline headless browser
# --------------------------------------------------------------------------- #

def folder_files(page: Path) -> dict[str, bytes]:
    """The html file as index.html with the files of its folder (what it links to), bounded."""
    files, total = {"index.html": page.read_bytes()}, 0
    for item in sorted(page.parent.rglob("*"))[:PAGE_FILES * 4]:
        if len(files) >= PAGE_FILES or not item.is_file() or item == page:
            continue
        size = item.stat().st_size
        if total + size > PAGE_BYTES:
            continue
        total += size
        files[item.relative_to(page.parent).as_posix()] = item.read_bytes()
    return files


def artifact_files(loop: Any, card: dict) -> dict[str, bytes] | str:
    """The published version's files, for its owner only (the artifact tools' own check)."""
    from engine.tools.artifacts.common import service_of, viewer_of
    service = service_of(loop._ctx)
    try:
        record = service.get(str(card.get("id")), viewer_of(loop._ctx))
    except Exception:
        return "the AppliCE could not be opened"
    number, store = int(card.get("version") or record["current_version"]), service.store
    return {path: store.read_file(record["id"], number, path)[0] for path in store.manifest(record["id"], number)}


async def page_sheet(loop: Any, item: Made, side: int) -> Sheet | str:
    from engine.assistant.artifacts.kinds import page_media
    if page_media.missing_browser():
        return "no Chrome or Chromium on this computer"
    if item.artifact is not None:
        files = await asyncio.to_thread(artifact_files, loop, item.artifact)
    else:
        files = await asyncio.to_thread(folder_files, item.path)
    if isinstance(files, str):
        return files
    if "index.html" not in files:
        return "the page has no index.html"
    shot = await asyncio.to_thread(page_media.page_png_top, files, "look.png", page_media.WIDTH, PAGE_HEIGHT)
    if not shot.ok or not shot.content:
        return f"the page could not be shown ({shot.message or 'no picture'})"[:200]

    def build() -> str:
        from PIL import Image
        with Image.open(io.BytesIO(shot.content)) as picture:
            return _png64(picture, side)
    image = await asyncio.to_thread(build)
    return Sheet(image, f"a screenshot of the page {item.name}")


# --------------------------------------------------------------------------- #
# A document: its first pages
# --------------------------------------------------------------------------- #

def _document(path: Path, side: int) -> Sheet | str:
    """Blocking: run in a worker thread."""
    from PIL import Image

    from engine.knowledge.loaders.documents.pdf import render_page_png
    with tempfile.TemporaryDirectory(prefix="carlegid-look-") as folder:
        pdf = path
        if path.suffix.lower() != ".pdf":
            from engine.formats.common.programs import libreoffice_convert
            try:
                pdf = libreoffice_convert(path, "pdf", Path(folder))
            except Exception as exc:               # no LibreOffice, or it could not convert: no look
                return f"it could not be turned into pages ({str(exc).splitlines()[0][:120] if str(exc) else 'no PDF'})"
        pages = [data for data in (render_page_png(pdf, number) for number in range(1, DOC_PAGES + 1)) if data]
        if not pages:
            return "its pages could not be rendered"
        pictures = [Image.open(io.BytesIO(data)).convert("RGB") for data in pages]
        image = _png64(tiled(pictures, [f"page {n}" for n in range(1, len(pictures) + 1)], side), side)
    shown = "its first page" if len(pages) == 1 else f"its first {len(pages)} pages side by side"
    return Sheet(image, f"the document {path.name}, {shown}")


# --------------------------------------------------------------------------- #
# The entry point
# --------------------------------------------------------------------------- #

async def prepared(loop: Any, item: Made, side: int) -> Sheet | str:
    """The picture a look sends for `item`, or why there is none (never raises)."""
    try:
        if item.kind == VIDEO:
            return await video_sheet(item.path, side)
        if item.kind == PAGE:
            return await page_sheet(loop, item, side)
        if item.kind == DOCUMENT:
            return await asyncio.to_thread(_document, item.path, side)
        from engine.agents.loop.visual_look import encoded
        image = await encoded(item.path, side)
        return Sheet(image, item.name) if image else "the file could not be read as an image"
    except asyncio.CancelledError:
        raise
    except Exception as exc:                      # a look is a check: the turn goes on without it
        logger.info("Visual check: %s not prepared (%s)", item.name, type(exc).__name__)
        return f"it could not be prepared for a look ({type(exc).__name__})"


__all__ = ["FRAMES", "Sheet", "grid", "tiled", "even", "moments", "frames", "video_sheet", "page_sheet",
           "folder_files", "prepared", "stamp"]
