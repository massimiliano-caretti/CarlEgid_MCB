"""The MusicAudioTool tool."""

from __future__ import annotations

import shutil
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.music.tools.common import (
    _MusicTool,
    _ffmpeg,
    _json,
    _output,
    _path,
    _prefix,
    _require,
    measure_loudness,
    music_settings,
)
from engine.domains.arts.music.tools import common as _common_module   # patched names: read at call time
from engine.domains.arts.music.tools.schemas import AUDIO_INPUT_SCHEMA, AUDIO_OPERATIONS
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Audio: practice, mastering, clean-up, stems, audio -> MIDI
# --------------------------------------------------------------------------- #

AUDIO_ACTIONS = tuple(AUDIO_OPERATIONS)


def agent_python(context: ToolContext) -> str:
    services: SettingsView = context.services
    raw = str(getattr(services.settings.agent, "python_executable", "") or "python3")
    if Path(raw).is_absolute():
        return raw
    return shutil.which(raw) or raw


class MusicAudioTool(_MusicTool):
    name = "music_audio"
    group = "documents"
    path_scope = "file_read"
    description = ("Makes NEW audio files from a recording in the chat's outputs folder (the source is not changed): "
                   "practice tracks (slower / faster with the pitch kept, another key, a looped section), mastering to "
                   "a platform's loudness, clean-up / mix chains, stems and karaoke backing tracks, audio -> "
                   "MIDI (Basic Pitch). To measure a song (key, tempo, LUFS) use music_analyse; to read sung notes use "
                   "music_pitch. Loudness: ffmpeg loudnorm (EBU R128, two passes, true-peak ceiling -1 dBTP), "
                   "measured before and after. Tempo / key: the Rubber Band filter when the ffmpeg build has it, "
                   "else atempo + resampling (lower quality; the result names the engine). Uses ffmpeg (practice, "
                   "master, process), audio-separator with its models already on disk (stems: htdemucs; karaoke: "
                   "BS-RoFormer; never downloaded; weights' licence unclear: personal use) and Basic Pitch (to_midi) "
                   "when installed; availability: see doctor / capability discovery. The programs run in the task "
                   "sandbox with the network off. Returns JSON with the new files. Arguments of each action: "
                   "find_tools 'music_audio <action>'.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    operation_key = "action"
    operations = AUDIO_OPERATIONS
    input_schema = AUDIO_INPUT_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        return f"music_audio: {arguments.get('action')} {arguments.get('path') or ''} (new files in outputs)"

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError

        action = str(arguments.get("action") or "")
        source = _path(arguments, context)
        if action in ("practice", "master", "process"):
            problem = _require(context, ["ffmpeg"])
            if problem:
                return ToolResult.failure(problem)
            return getattr(self, f"_{action}")(source, arguments, context)
        if action in ("stems", "karaoke"):
            return self._stems(source, arguments, context, action == "karaoke")
        if action == "to_midi":
            return self._to_midi(source, context)
        raise MusicError(f"action must be one of {', '.join(AUDIO_ACTIONS)}")

    @staticmethod
    def _suffix(arguments: dict, source: Path) -> str:
        from engine.domains.arts.music.practice import CODECS

        wanted = f".{arguments['format']}" if arguments.get("format") else source.suffix.lower()
        return wanted if wanted in CODECS else ".wav"

    def _practice(self, source: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music.practice import ffmpeg_filters, practice_command

        program = _ffmpeg(context)
        tempo = float(arguments.get("tempo") or 1.0)
        semitones = float(arguments.get("semitones") or 0.0)
        parts = [source.stem] + ([f"{int(round(tempo * 100))}pct"] if tempo != 1.0 else []) + \
                ([f"{semitones:+g}st"] if semitones else []) + (["loop"] if int(arguments.get("repeat") or 1) > 1 else [])
        target = _output(context, "_".join(parts), self._suffix(arguments, source))
        command, engine = practice_command(program, source, target, ffmpeg_filters(program), tempo, semitones,
                                           arguments.get("start"), arguments.get("end"),
                                           int(arguments.get("repeat") or 1), bool(arguments.get("preserve_formants")))
        self._ffmpeg_run(command, target, context, [source])
        return ToolResult(_json({"file": str(target), "tempo": tempo, "semitones": semitones, "engine": engine}),
                          files=[target])

    def _ffmpeg_run(self, command: list[str], target: Path, context: ToolContext, readable: list[Path]) -> str:
        from engine.domains.arts.music import MusicError

        run = _common_module._run(command, _prefix(context, command[0], readable), float(music_settings(context).process_timeout_s))
        if run.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            if target.is_file() and target.stat().st_size == 0:
                target.unlink()                                    # our own empty output, never a user file
            raise MusicError(f"ffmpeg failed: {run.stderr.strip()[-500:] or run.returncode}")
        return run.stderr

    def _loudness_pass(self, source: Path, chain: list[str], target_lufs: float, target: Path,
                       context: ToolContext) -> tuple[dict, dict]:
        """Measures (with the chain applied), then writes the chain + two-pass loudnorm; (before, after)."""
        from engine.domains.arts.music.practice import (
            base_command, loudness_report, measure_command, normalise_filter, output_args, parse_loudnorm,
        )

        program = _ffmpeg(context)
        run = _common_module._run(measure_command(program, source, target_lufs, chain), _prefix(context, program, [source]),
                   float(music_settings(context).process_timeout_s))
        measured = parse_loudnorm(run.stderr)
        rate = "48000"
        command = base_command(program, source) + ["-af", ",".join([*chain, normalise_filter(measured, target_lufs)]),
                                                   "-ar", rate] + output_args(target)
        self._ffmpeg_run(command, target, context, [source])
        after = measure_loudness(target, context, target_lufs)
        after.pop("_raw", None)
        return loudness_report(measured), after

    def _master(self, source: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music.practice import platform_target

        target_lufs, label = platform_target(arguments.get("platform"), arguments.get("lufs"),
                                             float(music_settings(context).loudness_target_lufs))
        target = _output(context, f"{source.stem}_master_{abs(target_lufs):g}LUFS", self._suffix(arguments, source))
        before, after = self._loudness_pass(source, [], target_lufs, target, context)
        note = ""
        if after.get("integrated_lufs") is not None and abs(after["integrated_lufs"] - target_lufs) > 1.0:
            note = ("The target was not reached within 1 LU: the true-peak ceiling (-1 dBTP) limits a linear gain on "
                    "very peaky material; a limiter (process with limit_db) before mastering helps.")
        return ToolResult(_json({"file": str(target), "target": label, "before": before, "after": after,
                                 "note": note}), files=[target])

    def _process(self, source: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music.practice import base_command, ffmpeg_filters, output_args, platform_target, process_filters

        program = _ffmpeg(context)
        options = arguments.get("options") if isinstance(arguments.get("options"), dict) else {}
        chain = process_filters(options, ffmpeg_filters(program))
        target = _output(context, f"{source.stem}_processed", self._suffix(arguments, source))
        if arguments.get("lufs") is not None or arguments.get("platform"):
            target_lufs, label = platform_target(arguments.get("platform"), arguments.get("lufs"),
                                                 float(music_settings(context).loudness_target_lufs))
            before, after = self._loudness_pass(source, chain, target_lufs, target, context)
            loudness = {"target": label, "before_with_chain": before, "after": after}
        else:
            self._ffmpeg_run(base_command(program, source) + ["-af", ",".join(chain)] + output_args(target), target,
                             context, [source])
            after = measure_loudness(target, context)
            after.pop("_raw", None)
            loudness = {"after": after}
        return ToolResult(_json({"file": str(target), "filters": chain, "loudness": loudness}), files=[target])

    def _stems(self, source: Path, arguments: dict, context: ToolContext, karaoke: bool) -> ToolResult:
        """Stems (htdemucs) or karaoke (BS-RoFormer vocals + instrumental): the separate_audio tool's own core
        (engine/tools/media/separation.py), on the CPU, in the task sandbox."""
        from engine.domains.arts.music import MusicError
        from engine.tools.media import separation

        services: SettingsView = context.services
        settings = services.settings
        mode = "vocals" if karaoke else "stems"
        problem = separation.problem(settings, mode)
        if problem:
            return ToolResult.failure(problem)
        model = separation.model_for(settings, mode)
        python = separation.separation_python(settings)
        folder = _output(context, f"{source.stem}_{'karaoke' if karaoke else 'stems'}", "")
        folder.mkdir(parents=True)
        prefix = _prefix(context, str(python), separation.readable_paths(python, model, source))
        timeout = float(music_settings(context).stems_timeout_s)
        try:
            result = separation.run_separation(source, folder, mode, settings, "cpu", "auto",
                                               lambda command: _common_module._run(command, prefix, timeout))
        except separation.SeparationError as exc:
            raise MusicError(str(exc)) from exc
        if separation.first_licence_notice(settings, context.user_id):
            result["licence_warning"] = separation.LICENCE_WARNING
        if karaoke:
            result["backing_track"] = result["stems"].get("instrumental", "")
            result["next"] = ("Synced lyrics: music_create action=lrc with the line times; the lyrics themselves "
                              "only from the user or a licensed source (copyright).")
        return ToolResult(_json(result), files=[Path(path) for path in result["stems"].values()])

    def _to_midi(self, source: Path, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.music.practice import basic_pitch_command

        problem = _require(context, ["basic_pitch"])
        if problem:
            return ToolResult.failure(problem)
        python = agent_python(context)
        folder = _output(context, f"{source.stem}_basic_pitch", "")
        folder.mkdir(parents=True)
        prefix = _prefix(context, python, [source, Path(python).resolve().parent.parent])
        run = _common_module._run(basic_pitch_command(python, source, folder), prefix,
                   float(music_settings(context).process_timeout_s))
        produced = sorted(folder.glob("*.mid"))
        if run.returncode != 0 or not produced:
            raise MusicError(f"Basic Pitch failed: {(run.stderr or run.stdout).strip()[-600:]}")
        from engine.domains.arts.music.melody import load

        summary = load(produced[0]).summary()
        return ToolResult(_json({"midi": str(produced[0]), "transcribed": summary,
                                 "next": "create_score source=<the MIDI> for notation; check it by ear: automatic "
                                         "transcription makes mistakes"}), files=produced)
