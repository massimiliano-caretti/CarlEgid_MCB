"""The MusicCreateTool tool."""

from __future__ import annotations

import json
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.music.tools.common import (
    _MusicTool,
    _json,
    _output,
    _path,
    _prefix,
    _voice_range,
    load_profile,
)
from engine.domains.arts.music.tools.schemas import CREATE_INPUT_SCHEMA, CREATE_OPERATIONS
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Writers: exercises, transpositions, LRC
# --------------------------------------------------------------------------- #

CREATE_ACTIONS = tuple(CREATE_OPERATIONS)


def write_score_audio(score_dict: dict, stem: str, context: ToolContext) -> tuple[list[Path], str]:
    """MIDI + listening WAV of a create_midi score in the outputs folder."""
    from engine.formats.midi.score import parse_score, score_to_midi
    from engine.formats.midi.smf import write_midi
    from engine.tools.media.midi import midi_settings, render_listening_wav

    services: SettingsView = context.services
    settings = midi_settings(services.settings)
    score = parse_score(score_dict, int(settings.max_notes), float(settings.max_seconds))
    midi = score_to_midi(score)
    midi_path = _output(context, stem, ".mid")
    write_midi(midi, midi_path)
    files = [midi_path]
    note = ""
    if settings.render_wav:
        from engine.formats.midi.render import fluidsynth_setup

        soundfont, program = fluidsynth_setup(settings)
        prefix = None
        if soundfont and program:
            prefix = _prefix(context, program, [midi_path, soundfont])
        wav, note = render_listening_wav(midi, midi_path, _output(context, stem, ".wav"), settings, None, prefix)
        files.append(wav)
    return files, note


class MusicCreateTool(_MusicTool):
    name = "music_create"
    group = "documents"
    path_scope = "file_read"
    path_arguments = ("path", "key_file")
    description = ("Writes music files to the chat's outputs folder (new names, nothing replaced): vocal warm-ups "
                   "fitted to the singer's range, ear-training quizzes and the scoring of the answers, sight-singing "
                   "melodies, click tracks (WAV), synced-lyrics .lrc files, MIDI / MusicXML transposed by semitones "
                   "or to a key, and sonify: REAL data (a spectrum or x,y file, or a numeric series) mapped to notes, "
                   "peak position -> pitch, intensity -> velocity and length, with the table of which point became "
                   "which note. Files are MIDI plus a WAV when midi.render_wav is on (FluidSynth with a SoundFont "
                   "when installed, else a built-in synthesizer). ear_training writes its answer key to a separate "
                   "JSON file: do NOT open or reveal it before the user answers, then call check_answers with it. "
                   "voice_range falls back to the profile saved with music_profile. Chord symbols: music_theory "
                   "transpose_chords; key or speed of a recording: music_audio practice. Offline. Arguments of each "
                   "action: find_tools 'music_create <action>'.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    operation_key = "action"
    operations = CREATE_OPERATIONS
    input_schema = CREATE_INPUT_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        return f"music_create: {arguments.get('action')} (new files in the outputs folder)"

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError

        action = str(arguments.get("action") or "")
        handler = getattr(self, f"_{action}", None) if action in CREATE_ACTIONS else None
        if handler is None:
            raise MusicError(f"action must be one of {', '.join(CREATE_ACTIONS)}")
        return handler(arguments, context)

    def _warm_up(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music.exercises import warm_up

        low, high, origin = _voice_range(arguments, context)
        score, plan = warm_up(low, high, [str(p) for p in arguments.get("patterns") or []] or None,
                              float(arguments.get("tempo") or 90.0))
        files, note = write_score_audio(score, str(arguments.get("filename") or "warm_up"), context)
        return ToolResult(_json({"voice_range_from": origin, "plan": plan, "files": [str(f) for f in files],
                                 "audio": note,
                                 "safety": "Stop if anything hurts or the voice gets hoarse; stay in comfort."}),
                          files=files)

    def _ear_training(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.theory import parse_note
        from engine.domains.arts.music.exercises import ear_training

        kind = str(arguments.get("kind") or "intervals")
        low, high = parse_note("G3"), parse_note("G5")
        if arguments.get("voice_range"):
            low, high, _origin = _voice_range(arguments, context)
        score, answers, seed = ear_training(kind, int(arguments.get("count") or 10), arguments.get("seed"), low, high,
                                            [int(i) for i in arguments.get("intervals") or []] or None,
                                            str(arguments.get("direction") or "ascending"),
                                            float(arguments.get("tempo") or 80.0),
                                            str(arguments.get("key") or "C major"))
        files, note = write_score_audio(score, str(arguments.get("filename") or f"ear_training_{kind}"), context)
        key_file = _output(context, f"ear_training_{kind}_answers", ".json")
        key_file.write_text(json.dumps({"kind": kind, "seed": seed, "answers": answers}, ensure_ascii=False,
                                       indent=1), encoding="utf-8")
        return ToolResult(_json({"kind": kind, "items": len(answers), "seed": seed, "files": [str(f) for f in files],
                                 "answer_key_file": str(key_file), "audio": note,
                                 "instructions": "Play the WAV; each item is 8 beats long. Ask the user for their "
                                                 "answers, then call check_answers with key_file. Do NOT open or "
                                                 "reveal the answer key before."}), files=files)

    def _check_answers(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.music.exercises import check

        path = _path(arguments, context, "key_file")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            answers = data["answers"]
        except (ValueError, KeyError, TypeError) as exc:
            raise MusicError(f"not an answer key of music_create: {exc}") from exc
        return ToolResult(_json(check(answers, [str(a) for a in arguments.get("answers") or []])))

    def _sight_singing(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.theory import parse_note
        from engine.domains.arts.music.exercises import sight_singing

        if arguments.get("voice_range") or load_profile(context):
            low, high, _origin = _voice_range(arguments, context)
            middle = (low + high) // 2
            low, high = max(low, middle - 7), min(high, middle + 7)
        else:
            low, high = parse_note("C4"), parse_note("C5")
        score, sequence, seed = sight_singing(str(arguments.get("key") or "C major"), low, high,
                                              int(arguments.get("bars") or 4), arguments.get("seed"),
                                              float(arguments.get("tempo") or 72.0))
        files, note = write_score_audio(score, str(arguments.get("filename") or "sight_singing"), context)
        return ToolResult(_json({"key": score["key"], "melody": " ".join(sequence), "seed": seed, "tempo": score["tempo"],
                                 "files": [str(f) for f in files], "audio": note,
                                 "how": "Show the melody (or engrave it with create_score from the MIDI); the user "
                                        "sings it after the 4-beat count-in, then can check it with "
                                        "music_intonation using the MIDI as target."}), files=files)

    def _click_track(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music.practice import click_track

        bpm = float(arguments.get("bpm") or arguments.get("tempo") or 100)
        target = _output(context, str(arguments.get("filename") or f"click_{bpm:g}bpm"), ".wav")
        info = click_track(target, bpm, int(arguments.get("beats_per_bar") or 4), int(arguments.get("bars") or 16),
                           subdivision=int(arguments.get("subdivision") or 1))
        return ToolResult(_json({**info, "file": str(target)}), files=[target])

    def _lrc(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music.lyrics import parse_lrc, write_lrc

        text = write_lrc(list(arguments.get("lines") or []), str(arguments.get("title") or ""),
                         str(arguments.get("artist") or ""), shift_s=float(arguments.get("shift_s") or 0.0))
        parsed = parse_lrc(text)
        target = _output(context, str(arguments.get("filename") or arguments.get("title") or "lyrics"), ".lrc")
        target.write_text(text, encoding="utf-8")
        return ToolResult(_json({"file": str(target), "lines": len(parsed["lines"]),
                                 "last_time_s": parsed["lines"][-1]["time_s"]}), files=[target])

    def _sonify(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.music.melody import parse_range
        from engine.domains.arts.music.sonify import DEFAULT_PEAKS, DEFAULT_RANGE, MIN_PROMINENCE, load_series, \
            series_from_values, sonify

        if arguments.get("path"):
            series = load_series(_path(arguments, context))
        elif arguments.get("values"):
            series = series_from_values(arguments["values"], arguments.get("x"))
        else:
            raise MusicError("give path (a spectrum or a two-column x, y file) or values (the numbers)")
        low, high = parse_range(arguments.get("voice_range") or DEFAULT_RANGE)
        peaks = arguments.get("peaks")
        score, report = sonify(
            series, str(arguments.get("key") or "C major"), low, high,
            DEFAULT_PEAKS if peaks is None else int(peaks), str(arguments.get("bands") or "auto"),
            bool(arguments.get("log_x")), bool(arguments.get("reverse")),
            MIN_PROMINENCE if arguments.get("min_prominence") is None else float(arguments["min_prominence"]), float(arguments.get("tempo") or 90.0),
            str(arguments.get("instrument") or "piano"), str(arguments.get("title") or "Sonification"))
        files, note = write_score_audio(score, str(arguments.get("filename") or "sonification"), context)
        return ToolResult(_json({**report, "files": [str(f) for f in files], "audio": note, "score": score,
                                 "next": "Creative choices (instruments, harmony, a drone) go on top: edit this "
                                         "score and render it with create_midi. Answer with the file and the "
                                         "mapping."}), files=files)

    def _transpose_file(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.smf import write_midi
        from engine.domains.arts.music import MusicError
        from engine.domains.arts.music.harmony import chord_key
        from engine.domains.arts.music.melody import MIDI_SUFFIXES, load
        from engine.domains.arts.music.transpose import transpose_midi, transpose_score
        from engine.formats.musician_files.chords import interval_between

        source = _path(arguments, context)
        if arguments.get("semitones") is not None:
            semitones = int(arguments["semitones"])
        elif arguments.get("to_key"):
            current = str(arguments.get("key") or load(source).key or "")
            if not current:
                raise MusicError("the file has no key signature: give key (its current key) or semitones")
            semitones = interval_between(chord_key(current), chord_key(str(arguments["to_key"])))
        else:
            raise MusicError("give semitones or to_key")
        stem = str(arguments.get("filename") or f"{source.stem}_{'+' if semitones >= 0 else ''}{semitones}")
        if source.suffix.lower() in MIDI_SUFFIXES:
            from engine.tools.media.midi import midi_settings, read_limited

            services: SettingsView = context.services
            midi, moved = transpose_midi(read_limited(source, midi_settings(services.settings)), semitones)
            target = _output(context, stem, ".mid")
            write_midi(midi, target)
            files = [target]
        else:
            from engine.formats.notation import read_scores
            from engine.formats.notation.convert import to_midi
            from engine.formats.notation.musicxml import write_musicxml

            scores = read_scores(source)
            if not scores:
                raise MusicError("the file holds no score")
            score = transpose_score(scores[0], semitones)
            moved = sum(len(p.notes) for p in score.parts if not p.drums)
            target = _output(context, stem, ".musicxml")
            target.write_text(write_musicxml(score), encoding="utf-8")
            midi_target = _output(context, stem, ".mid")
            write_midi(to_midi(score), midi_target)
            files = [target, midi_target]
        melody = load(files[0])
        return ToolResult(_json({"semitones": semitones, "notes_moved": moved, "new_range": melody.summary()["range"],
                                 "new_key": melody.key or None, "files": [str(f) for f in files],
                                 "next": "create_score source=<the .musicxml> formats=[pdf] engraves it (LilyPond / "
                                         "MuseScore)" if target.suffix == ".musicxml" else ""}), files=files)
