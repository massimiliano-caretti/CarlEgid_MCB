"""
ffmpeg command builders for post-production (pure functions: the tool runs them in the task sandbox and checks the
filters this ffmpeg build has). Every output is a NEW file; the source is never touched.

  stabilise      two passes of vid.stab (vidstabdetect -> transforms file -> vidstabtransform + light sharpening)
  chroma key     green / blue screen keyed over a background picture or video (chromakey + despill)
  lut            a .cube / .3dl LUT applied (lut3d, tetrahedral)
  slow motion    motion-interpolated frames (minterpolate) or frame repetition, audio dropped or stretched
  proxy          small edit-friendly copies (H.264 540p / 720p, ProRes Proxy, DNxHR LB)
  delivery       platform presets (size, codec, frame rate, audio, loudness target): YouTube, Instagram / TikTok
                 vertical, square, TV (EBU R128 -23 LUFS, ATSC A/85 -24 LKFS), ProRes / DNxHR masters
  titles         text over the picture between two times, or rolling credits (drawtext reads a text file)
  dialogue       clean-up chain: high-pass, FFT denoise, optional de-esser
  ducking        music lowered under the voices (sidechaincompress), then mixed
  reframe        a crop window following a horizontal position per time span (vertical 9:16 from 16:9)

Paths inside filter arguments are quoted for ffmpeg; a path holding a single quote is refused (the tool copies such
inputs under a safe name instead).
"""

from __future__ import annotations

import statistics
from pathlib import Path

from engine.domains.arts.film import FilmError

BASE = ("-nostdin", "-hide_banner", "-v", "error", "-n")
H264 = ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p"]
AAC = ["-c:a", "aac", "-b:a", "320k", "-ar", "48000"]

# name: (width, height, fps cap, video args, audio args, loudness target LUFS, true peak, suffix, description)
PRESETS: dict[str, dict] = {
    "youtube_1080p": {"size": (1920, 1080), "video": [*H264, "-crf", "18", "-profile:v", "high"], "audio": AAC,
                      "lufs": -14.0, "tp": -1.0, "suffix": ".mp4", "fps_max": 60,
                      "note": "YouTube 1080p, H.264 High, AAC 320k; YouTube normalises playback to about -14 LUFS"},
    "youtube_4k": {"size": (3840, 2160), "video": [*H264, "-crf", "18", "-profile:v", "high"], "audio": AAC,
                   "lufs": -14.0, "tp": -1.0, "suffix": ".mp4", "fps_max": 60, "note": "YouTube 2160p"},
    "vertical_9x16": {"size": (1080, 1920), "video": [*H264, "-crf", "20", "-profile:v", "high"], "audio": AAC,
                      "lufs": -14.0, "tp": -1.0, "suffix": ".mp4", "fps_max": 60, "reframe": True,
                      "note": "Instagram Reels / TikTok / YouTube Shorts, 1080x1920"},
    "square_1x1": {"size": (1080, 1080), "video": [*H264, "-crf", "20"], "audio": AAC, "lufs": -14.0, "tp": -1.0,
                   "suffix": ".mp4", "fps_max": 60, "reframe": True, "note": "Instagram square feed"},
    "portrait_4x5": {"size": (1080, 1350), "video": [*H264, "-crf", "20"], "audio": AAC, "lufs": -14.0, "tp": -1.0,
                     "suffix": ".mp4", "fps_max": 60, "reframe": True, "note": "Instagram portrait feed"},
    "tv_ebu_prores": {"size": (1920, 1080), "video": ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt",
                                                      "yuv422p10le"],
                      "audio": ["-c:a", "pcm_s24le", "-ar", "48000"], "lufs": -23.0, "tp": -1.0, "suffix": ".mov",
                      "fps": "25", "note": "European broadcast master: ProRes 422 HQ, 25 fps, PCM 24-bit, EBU R128 "
                                           "-23 LUFS / -1 dBTP (check the broadcaster's own spec sheet)"},
    "tv_atsc_prores": {"size": (1920, 1080), "video": ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt",
                                                       "yuv422p10le"],
                       "audio": ["-c:a", "pcm_s24le", "-ar", "48000"], "lufs": -24.0, "tp": -2.0, "suffix": ".mov",
                       "fps": "30000/1001", "note": "US broadcast master: ATSC A/85 -24 LKFS / -2 dBTP, 29.97 fps"},
    "master_prores_hq": {"size": None, "video": ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"],
                         "audio": ["-c:a", "pcm_s24le", "-ar", "48000"], "lufs": None, "tp": None, "suffix": ".mov",
                         "note": "edit master at the source size, ProRes 422 HQ"},
    "master_dnxhr_hq": {"size": None, "video": ["-c:v", "dnxhd", "-profile:v", "dnxhr_hq", "-pix_fmt", "yuv422p"],
                        "audio": ["-c:a", "pcm_s24le", "-ar", "48000"], "lufs": None, "tp": None, "suffix": ".mov",
                        "note": "edit master at the source size, DNxHR HQ"},
}
PROXIES = {
    "h264_540p": (["-vf", "scale=-2:540"], [*H264, "-crf", "23", "-preset", "veryfast", "-g", "12"], ".mp4"),
    "h264_720p": (["-vf", "scale=-2:720"], [*H264, "-crf", "23", "-preset", "veryfast", "-g", "12"], ".mp4"),
    "prores_proxy": (["-vf", "scale=-2:720"], ["-c:v", "prores_ks", "-profile:v", "0"], ".mov"),
    "dnxhr_lb": (["-vf", "scale=-2:720"], ["-c:v", "dnxhd", "-profile:v", "dnxhr_lb", "-pix_fmt", "yuv422p"], ".mov"),
}
KEY_COLOURS = {"green": "0x00B140", "blue": "0x0047BB"}


def quote(path: Path | str) -> str:
    """A path as a quoted ffmpeg filter-option value."""
    text = str(path).replace("\\", "/")
    if "'" in text:
        raise FilmError(f"the path {text} holds a single quote, which ffmpeg filters cannot take")
    return f"'{text}'"


def _base(ffmpeg: str, *inputs: Path | str) -> list[str]:
    command = [ffmpeg, *BASE]
    for item in inputs:
        command += ["-i", str(item)]
    return command


def stabilise_commands(ffmpeg: str, source: Path, transforms: Path, target: Path, shakiness: int = 5,
                       smoothing: int = 30, zoom: float = 0.0) -> list[list[str]]:
    shakiness = max(1, min(10, int(shakiness)))
    smoothing = max(1, min(200, int(smoothing)))
    detect = [*_base(ffmpeg, source), "-vf", f"vidstabdetect=shakiness={shakiness}:accuracy=15:result="
              f"{quote(transforms)}", "-f", "null", "-"]
    detect[detect.index("-n")] = "-y"                                     # the null muxer writes nothing
    transform = [*_base(ffmpeg, source), "-vf", f"vidstabtransform=input={quote(transforms)}:smoothing={smoothing}:"
                 f"zoom={float(zoom):g}:optzoom={0 if zoom else 1},unsharp=5:5:0.8:3:3:0.4", *H264, "-crf", "18",
                 "-c:a", "copy", str(target)]
    return [detect, transform]


def chroma_key_command(ffmpeg: str, foreground: Path, background: Path, target: Path, colour: str = "green",
                       similarity: float = 0.12, blend: float = 0.08, despill: bool = True,
                       background_is_image: bool = False) -> list[str]:
    key = KEY_COLOURS.get(colour.lower(), colour)
    if not key.startswith("0x") or len(key) != 8:
        raise FilmError("colour must be green, blue or a hex colour like 0x00FF00")
    similarity, blend = max(0.01, min(0.5, float(similarity))), max(0.0, min(0.5, float(blend)))
    chain = f"[0:v]chromakey={key}:{similarity:g}:{blend:g}"
    if despill and colour.lower() in ("green", "blue"):
        chain += f",despill=type={colour.lower()}"
    background_input = ["-loop", "1", "-i", str(background)] if background_is_image else ["-i", str(background)]
    graph = (f"{chain}[fg];[1:v][fg]scale2ref[bg][fgs];[bg][fgs]overlay=shortest=1:format=auto,format=yuv420p[v]")
    return [ffmpeg, *BASE, "-i", str(foreground), *background_input, "-filter_complex", graph, "-map", "[v]",
            "-map", "0:a?", *H264, "-crf", "18", "-c:a", "aac", "-b:a", "256k", "-shortest", str(target)]


def lut_command(ffmpeg: str, source: Path, lut: Path, target: Path) -> list[str]:
    return [*_base(ffmpeg, source), "-vf", f"lut3d=file={quote(lut)}:interp=tetrahedral", *H264, "-crf", "16",
            "-c:a", "copy", str(target)]


def atempo_chain(factor: float) -> str:
    parts, rest = [], float(factor)
    while rest < 0.5:
        parts.append("atempo=0.5")
        rest /= 0.5
    while rest > 2.0:
        parts.append("atempo=2.0")
        rest /= 2.0
    parts.append(f"atempo={rest:.6f}")
    return ",".join(parts)


def slow_motion_command(ffmpeg: str, source: Path, target: Path, speed: float, fps: float,
                        method: str = "interpolate", keep_audio: bool = False) -> list[str]:
    """speed < 1 slows down (0.5 = half speed); the output keeps the source frame rate."""
    speed = float(speed)
    if not 0.05 <= speed < 1.0:
        raise FilmError("speed must be between 0.05 and 1 (0.5 = half speed)")
    video = f"setpts=PTS/{speed:.6f}"
    if method == "interpolate":
        video += f",minterpolate=fps={fps:g}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    elif method != "repeat":
        raise FilmError("method must be interpolate or repeat (RIFE runs through its own program)")
    audio = ["-af", atempo_chain(speed), "-c:a", "aac", "-b:a", "256k"] if keep_audio else ["-an"]
    return [*_base(ffmpeg, source), "-vf", video, *H264, "-crf", "18", *audio, str(target)]


def proxy_command(ffmpeg: str, source: Path, target: Path, kind: str = "h264_540p") -> list[str]:
    if kind not in PROXIES:
        raise FilmError(f"proxy must be one of {', '.join(PROXIES)}")
    scale, video, _suffix = PROXIES[kind]
    return [*_base(ffmpeg, source), *scale, *video, "-c:a", "aac", "-b:a", "128k", str(target)]


def proxy_suffix(kind: str) -> str:
    return PROXIES.get(kind, PROXIES["h264_540p"])[2]


def delivery_command(ffmpeg: str, source: Path, target: Path, preset: str, source_size: tuple[int, int],
                     source_fps: float, loudnorm: str = "", crop_x: str = "", has_audio: bool = True) -> list[str]:
    if preset not in PRESETS:
        raise FilmError(f"preset must be one of {', '.join(PRESETS)}")
    spec = PRESETS[preset]
    filters = []
    if spec["size"]:
        width, height = spec["size"]
        src_w, src_h = source_size
        target_ratio, source_ratio = width / height, src_w / max(1, src_h)
        if spec.get("reframe") and source_ratio > target_ratio + 0.01:
            crop_w = int(round(src_h * target_ratio / 2)) * 2
            x = crop_x or f"(iw-{crop_w})/2"
            filters.append(f"crop={crop_w}:ih:{x}:0")
            filters.append(f"scale={width}:{height}")
        else:
            filters.append(f"scale={width}:{height}:force_original_aspect_ratio=decrease")
            filters.append(f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
        filters.append("setsar=1")
    if spec.get("fps"):
        filters.append(f"fps={spec['fps']}")
    elif spec.get("fps_max") and source_fps > spec["fps_max"]:
        filters.append(f"fps={spec['fps_max']}")
    command = [*_base(ffmpeg, source)]
    if filters:
        command += ["-vf", ",".join(filters)]
    command += list(spec["video"])
    if has_audio:
        if loudnorm:
            command += ["-af", loudnorm + ",aresample=48000"]
        command += list(spec["audio"])
    else:
        command += ["-an"]
    if spec["suffix"] == ".mp4":
        command += ["-movflags", "+faststart"]
    return command + [str(target)]


def titles_command(ffmpeg: str, source: Path, text_file: Path, target: Path, mode: str = "overlay",
                   start_s: float = 0.0, end_s: float | None = None, position: str = "lower_third",
                   font_size: int = 0, speed: float = 60.0, font_file: Path | None = None) -> list[str]:
    size = f"{int(font_size)}" if font_size else "h/18"
    font = f":fontfile={quote(font_file)}" if font_file else ""
    common = f"drawtext=textfile={quote(text_file)}{font}:fontcolor=white:fontsize={size}:line_spacing=8"
    if mode == "roll":
        drawn = f"{common}:x=(w-text_w)/2:y=h-(t-{float(start_s):g})*{float(speed):g}:enable='gte(t,{float(start_s):g})'"
    elif mode == "overlay":
        y = {"lower_third": "h*0.78", "centre": "(h-text_h)/2", "center": "(h-text_h)/2", "top": "h*0.08"}.get(position)
        if y is None:
            raise FilmError("position must be lower_third, centre or top")
        end = f",{float(end_s):g}" if end_s is not None else ",1e9"
        drawn = (f"{common}:x=(w-text_w)/2:y={y}:box=1:boxcolor=black@0.45:boxborderw=18:"
                 f"enable='between(t,{float(start_s):g}{end})'")
    else:
        raise FilmError("mode must be overlay or roll")
    return [*_base(ffmpeg, source), "-vf", drawn, *H264, "-crf", "18", "-c:a", "copy", str(target)]


def dialogue_filters(denoise: str = "medium", deess: bool = False, highpass_hz: float = 80.0) -> str:
    levels = {"light": 6, "medium": 12, "strong": 20, "off": 0}
    if denoise not in levels:
        raise FilmError("denoise must be off, light, medium or strong")
    chain = [f"highpass=f={max(20.0, min(300.0, float(highpass_hz))):g}"]
    if levels[denoise]:
        chain.append(f"afftdn=nr={levels[denoise]}:nf=-35")
    if deess:
        chain.append("deesser")
    return ",".join(chain)


def dialogue_command(ffmpeg: str, source: Path, target: Path, chain: str, video: bool) -> list[str]:
    copy = ["-c:v", "copy"] if video else ["-vn"]
    audio = ["-c:a", "aac", "-b:a", "256k"] if target.suffix.lower() in (".mp4", ".mov", ".m4a", ".mkv") else \
        ["-c:a", "pcm_s24le"]
    return [*_base(ffmpeg, source), *copy, "-af", chain, *audio, str(target)]


def ducking_command(ffmpeg: str, video: Path, music: Path, target: Path, music_db: float = -6.0,
                    duck_db: float = 12.0, attack_ms: float = 20.0, release_ms: float = 400.0) -> list[str]:
    """The video's own sound (voices) keeps its level; the music is lowered by up to duck_db while voices play."""
    ratio = max(2.0, min(20.0, float(duck_db) / 1.5))
    graph = (f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={float(music_db):g}dB[m];"
             f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voice][key];"
             f"[m][key]sidechaincompress=threshold=0.03:ratio={ratio:g}:attack={float(attack_ms):g}:"
             f"release={float(release_ms):g}:makeup=1[ducked];"
             f"[voice][ducked]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.97[a]")
    return [ffmpeg, *BASE, "-i", str(video), "-stream_loop", "-1", "-i", str(music), "-filter_complex", graph,
            "-map", "0:v?", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest", str(target)]


def crop_expression(spans: list[tuple[float, float, int]]) -> str:
    """crop x as a function of t: spans [(start_s, end_s, x)] -> nested if(between(t,a,b),x,...)."""
    if not spans:
        raise FilmError("no reframe positions")
    expression = str(int(spans[-1][2]))
    for start, end, x in reversed(spans[:-1]):
        expression = f"if(between(t\\,{start:.3f}\\,{end:.3f})\\,{int(x)}\\,{expression})"
    return expression


def reframe_positions(centres: list[tuple[float, float]], source_width: int, crop_width: int,
                      cuts: list[float], duration: float) -> list[tuple[float, float, int]]:
    """One crop position per shot (cuts split the shots, so the window never drifts inside a shot): the median of
    the face centres (0-1 of the width) seen in that shot, clamped to the frame. A shot with no face keeps the
    centre."""
    bounds = [0.0, *sorted(c for c in cuts if 0 < c < duration), float(duration)]
    spans = []
    limit = max(0, source_width - crop_width)
    for start, end in zip(bounds, bounds[1:]):
        seen = [x for t, x in centres if start <= t < end]
        centre = statistics.median(seen) if seen else 0.5
        x = int(round(centre * source_width - crop_width / 2))
        spans.append((start, end, max(0, min(limit, x // 2 * 2))))
    return spans
