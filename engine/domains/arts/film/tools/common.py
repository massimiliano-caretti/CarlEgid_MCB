"""Helpers shared by the tools."""

from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
from pathlib import Path

from engine.core.platform import processes
from engine.tools.framework.base import ToolContext, ToolResult, path_list
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.domains.arts.film.tools.schemas_read import SCRIPT_PROPERTIES  # noqa: F401  (re-exported)
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
ANALYSIS_TIMEOUT_S = 1800.0
RENDER_TIMEOUT_S = 6 * 3600.0
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".exr", ".dpx")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _agent():
    from engine.domains.arts.film.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _found(context: ToolContext, key: str) -> str:
    """Where the dependency is installed for this OS ("" when missing or not for this OS)."""
    from engine.domains.framework import dependencies

    deps = [d for d in _agent().dependencies if d.key == key]
    services: SettingsView = context.services
    statuses = dependencies.check(deps, services.settings)
    return statuses[0].found if statuses and statuses[0].installed else ""


def _json(data) -> str:
    return to_json(data, limit=MAX_RESULT_CHARS)


def _path(arguments: dict, context: ToolContext, key: str = "path", required: bool = True) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path
    from engine.domains.arts.film import FilmError

    raw = str(arguments.get(key) or "").strip()
    if not raw:
        if required:
            raise FilmError(f"{key} is required")
        return None
    path = resolve_code_path(raw, context)
    if not path.exists():
        raise FilmError(f"{path} does not exist")
    return path


def _resolver(context: ToolContext):
    from engine.coding.workspace.paths import resolve_code_path
    from engine.domains.arts.film import FilmError

    def resolve(raw: str) -> Path:
        path = resolve_code_path(str(raw), context)
        if not path.exists():
            raise FilmError(f"{path} does not exist")
        return path
    return resolve


def _outputs(context: ToolContext) -> Path:
    folder = context.workspace / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _output(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.domains.arts.music.practice import safe_stem
    from engine.tools.media.subtitles import unique_output

    return unique_output(_outputs(context), safe_stem(stem), suffix)


def _write(context: ToolContext, stem: str, suffix: str, text: str) -> Path:
    target = _output(context, stem, suffix)
    target.write_text(text, encoding="utf-8")
    return target


def _temp(context: ToolContext) -> tempfile.TemporaryDirectory:
    from engine.coding.workspace.scratch import scratch_dir

    return tempfile.TemporaryDirectory(prefix="film_", dir=scratch_dir(context))


def _ffmpeg(context: ToolContext) -> str:
    from engine.domains.arts.film import FilmError
    from engine.tools.media.audio import audio_settings, ffmpeg_program

    program = ffmpeg_program(audio_settings(context))
    if not program:
        raise FilmError(_require(context, ["ffmpeg"]) or "ffmpeg is not installed")
    return program


def _ffprobe(ffmpeg: str) -> str:
    from engine.core.platform.program_paths import which

    sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
    return str(sibling) if sibling.is_file() else (which("ffprobe") or "ffprobe")


def _prefix(context: ToolContext, program: str, readable: list[Path]) -> list[str] | None:
    from engine.tools.media.audio import ffmpeg_prefix

    return ffmpeg_prefix(context, program, readable, _outputs(context))


def _run(command: list[str], prefix: list[str] | None, timeout_s: float, what: str = "") -> subprocess.CompletedProcess:
    from engine.domains.arts.film import FilmError

    try:
        run = processes.run([*(prefix or []), *command], capture_output=True, text=True, timeout=timeout_s,
                             check=False)
    except subprocess.TimeoutExpired as exc:
        raise FilmError(f"{Path(command[0]).name} did not finish in {timeout_s:.0f} s") from exc
    except OSError as exc:
        raise FilmError(f"{Path(command[0]).name} not started: {exc}") from exc
    if run.returncode != 0 and what:
        raise FilmError(f"{what} failed: {(run.stderr or run.stdout).strip()[-600:]}")
    return run


def probe(path: Path, context: ToolContext) -> dict:
    """Size, frame rate, duration and streams of a media file (ffprobe)."""
    from engine.domains.arts.film import FilmError
    from engine.domains.arts.film.timecode import parse_rate

    program = _ffprobe(_ffmpeg(context))
    run = _run([program, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
               _prefix(context, program, [path]), 120, f"reading {path.name}")
    try:
        data = json.loads(run.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise FilmError(f"ffprobe output not readable: {exc}") from exc
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video" and
                  not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = data.get("format") or {}
    info = {"file": path.name, "container": fmt.get("format_name", ""),
            "duration_s": round(float(fmt.get("duration") or (video or {}).get("duration") or 0), 3),
            "size_mb": round(int(fmt.get("size") or 0) / 1e6, 2), "has_video": video is not None,
            "has_audio": bool(audio), "audio": [{"codec": a.get("codec_name"), "channels": a.get("channels"),
                                                  "rate": a.get("sample_rate")} for a in audio]}
    if video:
        rate_text = video.get("avg_frame_rate") or video.get("r_frame_rate") or "25/1"
        try:
            rate = parse_rate(rate_text if rate_text != "0/0" else video.get("r_frame_rate") or "25")
        except ValueError:
            rate = parse_rate(25)
        info.update(width=int(video.get("width") or 0), height=int(video.get("height") or 0),
                    fps=round(float(rate), 3), fps_exact=f"{rate.numerator}/{rate.denominator}",
                    video_codec=video.get("codec_name", ""), profile=video.get("profile", ""),
                    pixel_format=video.get("pix_fmt", ""), color_space=video.get("color_space", ""),
                    color_transfer=video.get("color_transfer", ""), field_order=video.get("field_order", ""),
                    timecode=(video.get("tags") or {}).get("timecode") or (fmt.get("tags") or {}).get("timecode", ""))
    return info


def _loudness(path: Path, context: ToolContext, target: float = -23.0) -> dict:
    from engine.domains.arts.music.practice import loudness_report, measure_command, parse_loudnorm

    program = _ffmpeg(context)
    run = _run(measure_command(program, path, target), _prefix(context, program, [path]), ANALYSIS_TIMEOUT_S)
    measured = parse_loudnorm(run.stderr)
    return {**loudness_report(measured), "_raw": measured}


def _resolve_list(values, context: ToolContext) -> list[Path]:
    resolve = _resolver(context)
    return [resolve(v) for v in path_list(values)]


class _FilmTool(DomainTool):
    group = "files"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError

        try:
            return await asyncio.to_thread(self.compute, arguments, context)
        except (FilmError, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Screenplay (read)
# --------------------------------------------------------------------------- #

def _script(arguments: dict, context: ToolContext):
    from engine.domains.arts.film.screenplay import load

    return load(_path(arguments, context, required=False), str(arguments.get("text") or ""))


def extract_frame(video: Path, time_s: float, target: Path, context: ToolContext) -> Path:
    from engine.domains.arts.film import FilmError

    program = _ffmpeg(context)
    prefix = _prefix(context, program, [video])
    _run([program, "-nostdin", "-hide_banner", "-v", "error", "-y", "-ss", f"{max(0.0, time_s):.3f}", "-i", str(video),
          "-frames:v", "1", str(target)], prefix, 300, f"frame extraction from {video.name}")
    if not target.is_file():
        raise FilmError(f"no frame at {time_s:g} s in {video.name}")
    return target
