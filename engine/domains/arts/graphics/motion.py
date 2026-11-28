"""
Motion graphics: animated logos and kinetic typography, computed frame by frame.

A preset is a function of the time t (0-1 over the animated part; the rest of the clip holds the last frame) giving
the opacity, scale, offset (share of the canvas), rotation and reveal (share shown, left to right) of the artwork.
Easing curves are the standard Penner equations (cubic out, back out with overshoot 1.70158, bounce out).

Outputs:
- frames drawn by Pillow -> GIF / APNG / WebP (engine/formats/graphics/animation.py) or MP4 (H.264) / WebM (VP9) through
  FFmpeg when installed (frames piped through a temporary folder, sandboxed);
- Lottie JSON (Bodymovin 5.7 schema): the artwork as an embedded image layer whose opacity, scale, position and
  rotation carry one linear keyframe per frame (exactly the drawn motion; wipe and text presets have no Lottie form);
- an SVG animated with CSS @keyframes (fade / pop / slide / spin / pulse, and "draw" = the strokes drawn on with
  stroke-dashoffset over pathLength 1), for the web; it plays in browsers without JavaScript.
"""

from __future__ import annotations

import base64
import io
import json
import math
import shutil
import tempfile
from pathlib import Path

from engine.domains.arts.graphics import DesignError

IMAGE_PRESETS = ("fade_in", "pop", "slide_left", "slide_right", "slide_up", "slide_down", "spin", "wipe", "pulse",
                 "bounce")
TEXT_PRESETS = ("typewriter", "words")
CSS_PRESETS = ("fade_in", "pop", "slide_left", "slide_right", "slide_up", "slide_down", "spin", "pulse", "draw")
LOOPING = ("pulse",)
MAX_FRAMES = 1000
FFMPEG_TIMEOUT_S = 600


def ease_out_cubic(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_out_back(t: float, overshoot: float = 1.70158) -> float:
    return 1 + (overshoot + 1) * (t - 1) ** 3 + overshoot * (t - 1) ** 2


def ease_out_bounce(t: float) -> float:
    n, d = 7.5625, 2.75
    if t < 1 / d:
        return n * t * t
    if t < 2 / d:
        t -= 1.5 / d
        return n * t * t + 0.75
    if t < 2.5 / d:
        t -= 2.25 / d
        return n * t * t + 0.9375
    t -= 2.625 / d
    return n * t * t + 0.984375


def state(preset: str, t: float) -> dict:
    """The artwork's state at time t (0-1) of the preset."""
    t = max(0.0, min(1.0, t))
    s = {"opacity": 1.0, "scale": 1.0, "dx": 0.0, "dy": 0.0, "rotation": 0.0, "reveal": 1.0}
    eased = ease_out_cubic(t)
    if preset == "fade_in":
        s["opacity"] = eased
    elif preset == "pop":
        s["scale"] = max(0.0, ease_out_back(t))
        s["opacity"] = min(1.0, t * 4)
    elif preset.startswith("slide_"):
        distance = 1 - eased
        s.update({"slide_left": {"dx": distance}, "slide_right": {"dx": -distance}, "slide_up": {"dy": distance},
                  "slide_down": {"dy": -distance}}[preset])
        s["opacity"] = min(1.0, t * 3)
    elif preset == "spin":
        s["rotation"] = 360 * (1 - eased)
        s["scale"] = eased
    elif preset == "wipe":
        s["reveal"] = eased
    elif preset == "pulse":
        s["scale"] = 1 + 0.06 * math.sin(2 * math.pi * t)
    elif preset == "bounce":
        s["dy"] = -(1 - ease_out_bounce(t))
    else:
        raise DesignError(f"preset: one of {', '.join(IMAGE_PRESETS + TEXT_PRESETS)}")
    return s


def timeline(duration_s: float, fps: int, animated_share: float = 0.7, preset: str = "") -> list[float]:
    """The t of every frame: the animated part, then the hold (a looping preset is animated all along)."""
    frames = int(round(float(duration_s) * int(fps)))
    if not 2 <= frames <= MAX_FRAMES:
        raise DesignError(f"duration x fps must give 2-{MAX_FRAMES} frames (now {frames})")
    share = 1.0 if preset in LOOPING else max(0.1, min(1.0, float(animated_share)))
    moving = max(1, round(frames * share))
    return [min(1.0, index / max(1, moving - 1)) if index < moving else 1.0 for index in range(frames)]


def fitted(art, canvas: tuple[int, int], scale_percent: float):
    from PIL import Image

    picture = art.convert("RGBA")
    share = max(5.0, min(100.0, float(scale_percent))) / 100
    factor = min(canvas[0] * share / picture.width, canvas[1] * share / picture.height)
    return picture.resize((max(1, round(picture.width * factor)), max(1, round(picture.height * factor))),
                          Image.Resampling.LANCZOS)


def draw_frame(art, canvas: tuple[int, int], s: dict, background=None):
    """One frame: the (already fitted) artwork transformed by the state on the canvas."""
    from PIL import Image

    fill = (0, 0, 0, 0) if background is None else tuple(background)[:3] + (255,)
    frame = Image.new("RGBA", canvas, fill)
    picture = art
    if s["reveal"] < 1.0:
        shown = max(0, round(picture.width * s["reveal"]))
        mask = Image.new("L", picture.size, 0)
        mask.paste(255, (0, 0, shown, picture.height))
        alpha = Image.composite(picture.getchannel("A"), mask, mask)
        picture = picture.copy()
        picture.putalpha(alpha)
    if abs(s["scale"] - 1.0) > 1e-6:
        size = (max(1, round(picture.width * s["scale"])), max(1, round(picture.height * s["scale"])))
        if s["scale"] <= 0.001:
            return frame
        picture = picture.resize(size, Image.Resampling.BICUBIC)
    if s["rotation"]:
        picture = picture.rotate(s["rotation"], resample=Image.Resampling.BICUBIC, expand=True)
    if s["opacity"] < 1.0:
        alpha = picture.getchannel("A").point(lambda a: round(a * max(0.0, s["opacity"])))
        picture = picture.copy()
        picture.putalpha(alpha)
    x = round((canvas[0] - picture.width) / 2 + s["dx"] * canvas[0])
    y = round((canvas[1] - picture.height) / 2 + s["dy"] * canvas[1])
    layer = Image.new("RGBA", canvas, (0, 0, 0, 0))
    layer.paste(picture, (x, y), picture)
    frame.alpha_composite(layer)
    return frame


def image_frames(art, preset: str, canvas: tuple[int, int], duration_s: float, fps: int, background=None,
                 scale_percent: float = 60.0, animated_share: float = 0.7) -> list:
    if preset not in IMAGE_PRESETS:
        raise DesignError(f"image presets: {', '.join(IMAGE_PRESETS)}")
    picture = fitted(art, canvas, scale_percent)
    return [draw_frame(picture, canvas, state(preset, t), background)
            for t in timeline(duration_s, fps, animated_share, preset)]


def _font(size: int, font_path: str | None):
    from PIL import ImageFont

    from engine.formats.graphics import raster

    if font_path:
        try:
            return ImageFont.truetype(str(font_path), size)
        except OSError as exc:
            raise DesignError(f"the font {font_path} could not be loaded: {exc}") from exc
    return raster.font(size, bold=True)


def text_frames(text: str, preset: str, canvas: tuple[int, int], duration_s: float, fps: int, background=None,
                colour_rgb=(0, 0, 0), font_path: str | None = None, animated_share: float = 0.8) -> list:
    """Kinetic typography: typewriter (characters appear) or words (each word pops in, centred, one after another)."""
    from PIL import Image, ImageDraw

    if preset not in TEXT_PRESETS:
        raise DesignError(f"text presets: {', '.join(TEXT_PRESETS)}")
    text = " ".join(str(text or "").split())
    if not text or len(text) > 400:
        raise DesignError("text: 1-400 characters")
    fill = (0, 0, 0, 0) if background is None else tuple(background)[:3] + (255,)
    times = timeline(duration_s, fps, animated_share)
    frames = []
    if preset == "typewriter":
        size = max(10, canvas[1] // 8)
        face = _font(size, font_path)
        lines = _wrap(text, face, canvas[0] * 0.9)
        total = len(text)
        for t in times:
            shown = round(total * t)
            frame = Image.new("RGBA", canvas, fill)
            draw = ImageDraw.Draw(frame)
            remaining, y = shown, (canvas[1] - len(lines) * size * 1.25) / 2
            for line in lines:
                part = line[:max(0, remaining)]
                remaining -= len(line) + 1
                draw.text((canvas[0] * 0.05, y), part, font=face, fill=tuple(colour_rgb)[:3] + (255,))
                y += size * 1.25
            frames.append(frame)
        return frames
    words = text.split(" ")
    size = max(10, canvas[1] // 4)
    for t in times:
        position = min(len(words) - 1, int(t * len(words))) if t < 1 else len(words) - 1
        local_t = min(1.0, t * len(words) - position) if t < 1 else 1.0
        word = words[position]
        face = _font(size, font_path)
        width = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textlength(word, font=face)
        if width > canvas[0] * 0.9:
            face = _font(max(10, int(size * canvas[0] * 0.9 / width)), font_path)
        box = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textbbox((0, 0), word, font=face)
        art = Image.new("RGBA", (max(1, box[2] - box[0] + 4), max(1, box[3] - box[1] + 4)), (0, 0, 0, 0))
        ImageDraw.Draw(art).text((2 - box[0], 2 - box[1]), word, font=face, fill=tuple(colour_rgb)[:3] + (255,))
        frames.append(draw_frame(art, canvas, state("pop", local_t), background))
    return frames


def _wrap(text: str, face, width: float) -> list[str]:
    from PIL import Image, ImageDraw

    measure = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lines, current = [], ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if current and measure.textlength(candidate, font=face) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    return lines + ([current] if current else [])


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

def write_video(frames: list, target: Path, fps: int, program: str) -> str:
    """MP4 (H.264, yuv420p) or WebM (VP9) through FFmpeg, sandboxed; the frames flattened on their background."""
    from PIL import Image

    from engine.formats.common.programs import ConversionFailed, run_program

    suffix = target.suffix.lower()
    if suffix not in (".mp4", ".webm"):
        raise DesignError("video formats: mp4, webm")
    width, height = frames[0].size
    even = (width + width % 2, height + height % 2)                 # H.264 / VP9 need even sizes
    with tempfile.TemporaryDirectory(prefix="carlegid-motion-") as folder:
        work = Path(folder)
        for index, frame in enumerate(frames):
            flat = Image.new("RGB", even, (255, 255, 255))
            flat.paste(frame, (0, 0), frame)
            flat.save(work / f"f{index:05d}.png", "PNG")
        out = work / f"out{suffix}"
        codec = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart"] if suffix == ".mp4" \
            else ["-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", "-b:v", "0", "-crf", "30"]
        try:
            run_program([program, "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(int(fps)), "-i",
                         str(work / "f%05d.png"), *codec, str(out)], work, timeout_s=FFMPEG_TIMEOUT_S,
                        readable=[work])
        except ConversionFailed as exc:
            raise DesignError(f"FFmpeg could not write the video: {exc}") from exc
        if not out.is_file():
            raise DesignError("FFmpeg wrote no video")
        shutil.copyfile(out, target)
    return f"{suffix[1:].upper()} written by FFmpeg ({len(frames)} frames at {fps} fps, {even[0]}x{even[1]})"


def lottie_json(art, preset: str, canvas: tuple[int, int], duration_s: float, fps: int,
                scale_percent: float = 60.0, animated_share: float = 0.7, name: str = "animation") -> dict:
    """A Lottie animation with the artwork as an embedded image layer and one keyframe per frame."""
    if preset not in IMAGE_PRESETS or preset == "wipe":
        raise DesignError("Lottie output: fade_in, pop, slide_*, spin, pulse, bounce")
    picture = fitted(art, canvas, scale_percent)
    buffer = io.BytesIO()
    picture.save(buffer, "PNG", optimize=True)
    times = timeline(duration_s, fps, animated_share, preset)
    keys = {"o": [], "s": [], "p": [], "r": []}
    centre = (canvas[0] / 2, canvas[1] / 2)
    linear = {"i": {"x": [1], "y": [1]}, "o": {"x": [0], "y": [0]}}
    for frame, t in enumerate(times):
        s = state(preset, t)
        values = {"o": [round(100 * s["opacity"], 3)], "s": [round(100 * s["scale"], 3)] * 2 + [100],
                  "p": [round(centre[0] + s["dx"] * canvas[0], 3), round(centre[1] + s["dy"] * canvas[1], 3), 0],
                  "r": [round(-s["rotation"], 3)]}
        for key, value in values.items():
            keys[key].append({"t": frame, "s": value, **linear})

    def animated(key):
        frames = keys[key]
        if all(frame["s"] == frames[0]["s"] for frame in frames):
            return {"a": 0, "k": frames[0]["s"] if len(frames[0]["s"]) > 1 else frames[0]["s"][0]}
        return {"a": 1, "k": frames}

    return {
        "v": "5.7.0", "fr": int(fps), "ip": 0, "op": len(times), "w": canvas[0], "h": canvas[1], "nm": name,
        "ddd": 0,
        "assets": [{"id": "image_0", "w": picture.width, "h": picture.height, "u": "", "e": 1,
                    "p": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")}],
        "layers": [{"ddd": 0, "ind": 1, "ty": 2, "nm": "artwork", "refId": "image_0", "sr": 1, "ao": 0,
                    "ks": {"o": animated("o"), "r": animated("r"), "p": animated("p"),
                           "a": {"a": 0, "k": [picture.width / 2, picture.height / 2, 0]}, "s": animated("s")},
                    "ip": 0, "op": len(times), "st": 0, "bm": 0}],
        "markers": [],
    }


CSS_KEYFRAMES = {
    "fade_in": "from{opacity:0}to{opacity:1}",
    "pop": "0%{transform:scale(0);opacity:0}60%{transform:scale(1.1);opacity:1}100%{transform:scale(1)}",
    "slide_left": "from{transform:translateX(100%);opacity:0}to{transform:translateX(0);opacity:1}",
    "slide_right": "from{transform:translateX(-100%);opacity:0}to{transform:translateX(0);opacity:1}",
    "slide_up": "from{transform:translateY(100%);opacity:0}to{transform:translateY(0);opacity:1}",
    "slide_down": "from{transform:translateY(-100%);opacity:0}to{transform:translateY(0);opacity:1}",
    "spin": "from{transform:rotate(-360deg) scale(0)}to{transform:rotate(0) scale(1)}",
    "pulse": "0%,100%{transform:scale(1)}50%{transform:scale(1.06)}",
    "draw": "from{stroke-dashoffset:1}to{stroke-dashoffset:0}",
}


def css_svg(svg_data: bytes | str, preset: str, duration_s: float = 1.2, loop: bool = False) -> str:
    """The SVG with its drawing wrapped in an animated group (CSS @keyframes, no script)."""
    from xml.etree import ElementTree

    from engine.formats.graphics.svg import SVG_NS, local, parse_svg, sanitize_tree

    if preset not in CSS_PRESETS:
        raise DesignError(f"CSS presets: {', '.join(CSS_PRESETS)}")
    if not 0.1 <= float(duration_s) <= 60:
        raise DesignError("duration: 0.1-60 s")
    root = parse_svg(svg_data)
    sanitize_tree(root)
    iterations = "infinite" if loop or preset in LOOPING else "1"
    timing = "ease-in-out" if preset == "pulse" else "cubic-bezier(0.215,0.61,0.355,1)"
    rules = f"@keyframes carlegid-{preset}{{{CSS_KEYFRAMES[preset]}}}"
    if preset == "draw":
        rules += (f".carlegid-motion path,.carlegid-motion line,.carlegid-motion polyline,.carlegid-motion polygon,"
                  f".carlegid-motion rect,.carlegid-motion circle,.carlegid-motion ellipse{{stroke-dasharray:1;"
                  f"stroke-dashoffset:1;animation:carlegid-draw {float(duration_s):g}s {timing} forwards "
                  f"{iterations}}}")
        for element in root.iter():
            if local(element.tag) in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse"):
                element.set("pathLength", "1")
                if element.get("stroke") is None and "stroke:" not in (element.get("style") or ""):
                    element.set("stroke", element.get("fill") or "#000000")
    else:
        rules += (f".carlegid-motion{{transform-box:fill-box;transform-origin:center;animation:carlegid-{preset} "
                  f"{float(duration_s):g}s {timing} both {iterations}}}"
                  "@media (prefers-reduced-motion:reduce){.carlegid-motion{animation:none}}")
    group = ElementTree.Element(f"{{{SVG_NS}}}g", {"class": "carlegid-motion"})
    keep = []
    for child in list(root):
        if local(child.tag) in ("defs", "style", "title", "desc", "metadata"):
            keep.append(child)
            continue
        root.remove(child)
        group.append(child)
    style = ElementTree.Element(f"{{{SVG_NS}}}style")
    style.text = rules
    root.insert(len(keep), style)
    root.append(group)
    ElementTree.register_namespace("", SVG_NS)
    return ElementTree.tostring(root, encoding="unicode")


def lottie_text(data: dict) -> str:
    return json.dumps(data, separators=(",", ":"))
