"""Helpers shared by the tools."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

from engine.core.platform import processes
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
WAV_SUFFIXES = (".wav", ".wave", ".aif", ".aiff", ".aifc")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def music_settings(context: ToolContext):
    from engine.core.settings import MusicSettings

    services: SettingsView = context.services
    return getattr(services.settings, "music", None) or MusicSettings()


def _agent():
    from engine.domains.arts.music.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _json(data) -> str:
    return to_json(data, limit=MAX_RESULT_CHARS)


def _path(arguments: dict, context: ToolContext, key: str = "path", required: bool = True) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path
    from engine.domains.arts.music import MusicError

    raw = str(arguments.get(key) or "").strip()
    if not raw:
        if required:
            raise MusicError(f"{key} is required")
        return None
    path = resolve_code_path(raw, context)
    if not path.exists():
        raise MusicError(f"{path} does not exist")
    return path


def _outputs_folder(context: ToolContext) -> Path:
    folder = context.workspace / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _output(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.domains.arts.music.practice import safe_stem
    from engine.tools.media.subtitles import unique_output

    return unique_output(_outputs_folder(context), safe_stem(stem), suffix)


def _ffmpeg(context: ToolContext) -> str | None:
    from engine.tools.media.audio import audio_settings, ffmpeg_program

    return ffmpeg_program(audio_settings(context))


def _prefix(context: ToolContext, program: str, readable: list[Path]) -> list[str] | None:
    from engine.tools.media.audio import ffmpeg_prefix

    return ffmpeg_prefix(context, program, readable, _outputs_folder(context))


def _run(command: list[str], prefix: list[str] | None, timeout_s: float) -> subprocess.CompletedProcess:
    from engine.domains.arts.music import MusicError

    try:
        return processes.run([*(prefix or []), *command], capture_output=True, text=True, timeout=timeout_s,
                              check=False)
    except subprocess.TimeoutExpired as exc:
        raise MusicError(f"{Path(command[0]).name} did not finish in {timeout_s:.0f} s") from exc
    except OSError as exc:
        raise MusicError(f"{Path(command[0]).name} not started: {exc}") from exc


def _track(path: Path, context: ToolContext, fmax: float | None = None):
    """The pitch track of a recording (ffmpeg needed for anything but WAV / AIFF)."""
    from engine.domains.arts.music import MusicError
    from engine.domains.arts.music.pitch import FMAX_HZ, FMIN_HZ, load_audio, track_samples, choose_backend

    settings = music_settings(context)
    program = _ffmpeg(context)
    if path.suffix.lower() not in WAV_SUFFIXES and not program:
        raise MusicError(_require(context, ["ffmpeg"]) or "ffmpeg is needed to decode this file")
    prefix = _prefix(context, program, [path]) if program else None
    samples, rate, complete = load_audio(path, program, prefix, float(settings.max_analysis_s))
    track = track_samples(samples, rate, choose_backend(settings.pitch_backend), FMIN_HZ, fmax or FMAX_HZ, complete)
    return track, samples, rate


def profile_path(context: ToolContext) -> Path:
    from engine.domains.arts.music.practice import safe_stem

    who = safe_stem(context.user_id or "owner")
    services: SettingsView = context.services
    return Path(services.settings.paths.data_dir) / "music" / f"voice_profile_{who}.json"


def load_profile(context: ToolContext) -> dict | None:
    try:
        return json.loads(profile_path(context).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _voice_range(arguments: dict, context: ToolContext, key: str = "voice_range") -> tuple[int, int, str]:
    """(low, high, where from): the argument, else the saved profile."""
    from engine.domains.arts.music import MusicError
    from engine.domains.arts.music.melody import parse_range

    if arguments.get(key):
        low, high = parse_range(arguments[key])
        return low, high, "given"
    profile = load_profile(context)
    if profile and profile.get("low_midi") is not None:
        return int(profile["low_midi"]), int(profile["high_midi"]), "the saved voice profile"
    raise MusicError(f"give {key} (e.g. A2-E4), or measure the range first with music_voice action=range "
                     "and save it with music_profile")


class _MusicTool(DomainTool):
    """Runs compute() in a thread; the errors of the music package become a failure text."""

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.audio import AudioError
        from engine.formats.midi.score import ScoreError
        from engine.domains.arts.music import MusicError

        try:
            return await asyncio.to_thread(self.compute, arguments, context)
        except ScoreError as exc:
            return ToolResult.failure(f"exercise not built: {exc}")
        except (MusicError, AudioError, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


def measure_loudness(path: Path, context: ToolContext, target: float = -14.0) -> dict:
    from engine.domains.arts.music.practice import loudness_report, measure_command, parse_loudnorm

    program = _ffmpeg(context)
    run = _run(measure_command(program, path, target), _prefix(context, program, [path]),
               float(music_settings(context).process_timeout_s))
    measured = parse_loudnorm(run.stderr)
    return {**loudness_report(measured), "by": "ffmpeg loudnorm (EBU R128 / ITU-R BS.1770)", "_raw": measured}
