"""
MIDI files: creation (create_midi) and the reading used by inspect_file / summarize_document / attachments.

create_midi takes a JSON score (engine/formats/midi/score.py: tempo and tempo changes, time signature, key, tracks with a
General MIDI instrument, notes / chords / sequences / repeated patterns) and writes into the chat's outputs folder:
the .mid file (format 1), a piano-roll PNG and, with midi.render_wav, a WAV to listen to. The WAV comes from a small
numpy synthesizer (engine/formats/midi/render.py), or from fluidsynth with a SoundFont when both are installed and
midi.soundfont is set (run in the task sandbox, network off, time limit). Like create_document, it only writes into
the chat's own folder (policy in settings.yaml: tool_policies).

It is NOT one of the core tools: engine/agents/tool_choice/tool_selector/ offers it only when the request mentions MIDI, a
melody, a chord progression, a drum groove... (several languages), never through the semantic extras, so the prompt
of unrelated turns stays byte-identical.

inspect_midi(): the description of a .mid / .midi / .kar file (format, tracks, instruments, tempo map, time and key
signatures, duration, notes, a bounded bar:beat note listing) and its piano-roll PNG.
The web interface plays an uploaded MIDI file through GET /api/files/{id}/midi.wav (engine/api/routes/files/files.py).
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.midi_schemas import score_schema
from engine.core.platform import spawn
from engine.core.platform.processes import communicate
from engine.core.service_views import SettingsView

MIDI_SUFFIXES = (".mid", ".midi", ".kar", ".rmi", ".smf")
SHORT_PIECE_S = 30                 # shorter pieces get a note: longer ones are possible (length_s)


def is_midi_file(path: Path) -> bool:
    return Path(path).suffix.lower() in MIDI_SUFFIXES


def midi_settings(settings):
    """The midi section of the settings (defaults when absent, e.g. in a test's settings object)."""
    from engine.core.settings import MidiSettings

    return getattr(settings, "midi", None) or MidiSettings()


def read_limited(path: Path, settings):
    from engine.formats.midi.smf import read_midi

    return read_midi(path, max_bytes=max(1, int(settings.max_file_mb)) * 1024 * 1024)


def _stem(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:80] or "music"


def _roll_size(settings) -> tuple[int, int]:
    width = max(320, min(3000, int(settings.preview_px or 1000)))
    return width, max(200, width * 2 // 5)


async def inspect_midi(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + piano roll of a MIDI file (used by inspect_file and summarize_document)."""
    from engine.formats.midi.analysis import analyse, describe
    from engine.formats.midi.render import piano_roll
    from engine.formats.midi.smf import MidiError

    services: SettingsView = context.services
    settings = midi_settings(services.settings)
    try:
        midi = await asyncio.to_thread(read_limited, path, settings)
        text = await asyncio.to_thread(describe, midi, int(settings.max_listed_notes), path.name)
    except (MidiError, OSError) as exc:
        return ToolResult.failure(f"MIDI file not read: {exc}")
    files: list[Path] = []
    if preview:
        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.user_files import render_preview
        target = context.workspace / "outputs" / f"{_stem(path.stem)}_pianoroll.png"
        try:
            # Rendered in scratch, delivered only where it replaces nothing different (deletion guard)
            target = await asyncio.to_thread(render_preview, target,
                                             lambda out: piano_roll(midi, out, *_roll_size(settings), analyse(midi)),
                                             scratch_dir(context))
            files.append(target)
            text += f"\nPiano roll: {target}"
        except (OSError, ValueError, MemoryError) as exc:
            text += f"\n(No piano roll: {exc})"
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def render_listening_wav(midi, midi_path: Path, target: Path, settings, analysis=None,
                         prefix: list[str] | None = None) -> tuple[Path, str]:
    """
    The WAV to listen to: fluidsynth + a SoundFont when both are found (render.fluidsynth_setup; prefix = the sandbox
    around it), otherwise the built-in synthesizer. Returns (wav, note for the user).
    """
    from engine.formats.midi import render

    soundfont, program = render.fluidsynth_setup(settings)
    if soundfont and program:
        ok, output = render.render_with_fluidsynth(program, soundfont, midi_path, target, int(settings.sample_rate),
                                                   float(settings.render_timeout_s), prefix)
        if ok:
            return target, f"WAV rendered by fluidsynth with the SoundFont {soundfont.name}."
        fallback = f"fluidsynth failed ({truncate(output.strip(), 300)}); "
    else:
        fallback = ""
    _, truncated = render.render_wav(midi, target, int(settings.sample_rate), float(settings.max_seconds), analysis)
    note = (fallback + "WAV rendered by CarlEgid's simple built-in synthesizer (approximate timbres, for checking the "
            "music): real instruments sound much better in a DAW or with a SoundFont (set midi.soundfont, with "
            "fluidsynth installed).")
    if truncated:
        note += f" The WAV stops at {float(settings.max_seconds):.0f} s (midi.max_seconds)."
    if str(getattr(settings, "synth", "auto") or "auto").lower() == "builtin":
        note += " (midi.synth = builtin: fluidsynth is not used.)"
    elif settings.soundfont and not soundfont:
        note += f" The configured SoundFont {settings.soundfont} was not found."
    elif soundfont and not program:
        note += f" A SoundFont ({soundfont.name}) is available but fluidsynth is not installed."
    return target, note


class CreateMidiTool(Tool):
    name = "create_midi"
    group = "documents"
    description = (
        "Writes a MIDI file (.mid) from a JSON score, with a piano-roll PNG and a WAV (an MP3 on request, with "
        "ffmpeg), as new files in the outputs folder. Times in quarter notes from 0. A track has notes, "
        "{\"chord\": \"Am7\", start, duration}, a \"sequence\" text, or uses of a score \"pattern\" with \"repeat\". "
        "Long piece: a few bars and length_s. Melody: one track with a sequence. Chord progression: piano chords, one "
        "per bar. Drum groove: a drums track, kick at 0 and 2, snare at 1 and 3, hihat every 0.5, as a pattern "
        "repeated. The WAV: fluidsynth with a SoundFont when installed, else a simple built-in synth: tell the user "
        "which. Sheet music: create_score."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "score": score_schema("The score (or its JSON text)"),
            "filename": {"type": "string", "description": "Output name"},
            "wav": {"type": "boolean", "description": "Also a WAV (when omitted: setting midi.render_wav)"},
            "mp3": {"type": "boolean", "description": "Also an MP3 (needs ffmpeg)", "default": False},
        },
        "required": ["score"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        score = arguments.get("score") if isinstance(arguments.get("score"), dict) else {}
        tracks = score.get("tracks") if isinstance(score.get("tracks"), list) else []
        return f"create_midi: {arguments.get('filename') or score.get('title') or 'music'} ({len(tracks)} tracks)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.analysis import analyse, short_description
        from engine.formats.midi.render import piano_roll
        from engine.formats.midi.score import ScoreError, parse_score, score_to_midi
        from engine.formats.midi.smf import write_midi

        services: SettingsView = context.services
        settings = midi_settings(services.settings)
        raw = arguments.get("score")
        if isinstance(raw, str):                       # some models send the object as a JSON string
            import json
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                return ToolResult.failure(f"score was sent as text that is not valid JSON ({exc}): send score as a "
                                          "JSON object, not a string; for a long piece write a few bars and set "
                                          "\"length_s\" instead of writing every note")
        try:
            score = await asyncio.to_thread(parse_score, raw, int(settings.max_notes), float(settings.max_seconds))
        except ScoreError as exc:
            return ToolResult.failure(f"score not valid:\n{exc}")
        stem = _stem(str(arguments.get("filename") or score.title or "music"))
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        from engine.security.guards.user_files import free_stem
        stem = free_stem(outputs, stem, [".mid", "_pianoroll.png", ".wav", ".mp3"])     # never replaces an earlier delivery
        await context.status(msg("Writing the MIDI file {name}", name=stem))
        midi = score_to_midi(score)
        midi_path = await asyncio.to_thread(write_midi, midi, outputs / f"{stem}.mid")
        analysis = analyse(midi)
        files = [midi_path]
        roll = await asyncio.to_thread(piano_roll, midi, outputs / f"{stem}_pianoroll.png", *_roll_size(settings), analysis)
        files.append(roll)
        notes = []
        want_wav = arguments.get("wav")
        want_mp3 = bool(arguments.get("mp3"))
        if want_mp3 or (settings.render_wav if want_wav is None else bool(want_wav)):
            await context.status(msg("Rendering the audio preview"))
            prefix = self._sandbox_prefix(context, settings, midi_path, outputs)
            wav, note = await asyncio.to_thread(render_listening_wav, midi, midi_path, outputs / f"{stem}.wav", settings,
                                                analysis, prefix)
            files.append(wav)
            notes.append(note)
            if want_mp3:
                mp3, mp3_note = await _encode_mp3(wav, outputs / f"{stem}.mp3")
                if mp3:
                    files.append(mp3)
                if mp3_note:
                    notes.append(mp3_note)
        signature = f"{score.time_signature[0]}/{score.time_signature[1]}"
        tempo = ", ".join(f"{bpm:g} bpm" + (f" from beat {beat:g}" if beat else "") for beat, bpm in score.tempos)
        lines = [f"MIDI '{score.title or stem}': {len(score.tracks)} tracks, {signature}, {tempo}, "
                 f"{score.end_beat:g} beats = {score.seconds_at(score.end_beat):.1f} s, {score.note_count} notes.",
                 short_description(midi),
                 "Tracks: " + "; ".join(f"{t.name} = {'drums (channel 10)' if t.drums else _program(t.program)}"
                                       f" on channel {t.channel + 1}, {len(t.notes)} notes" for t in score.tracks),
                 "Created:\n" + "\n".join(f"- {f}" for f in files)]
        lines += notes
        seconds = score.seconds_at(score.end_beat)
        if seconds < SHORT_PIECE_S and not raw.get("length_s", raw.get("duration_s")):
            lines.append(f"This piece lasts {seconds:.0f} s. create_midi is not limited to "
                         f"short pieces (up to {float(settings.max_seconds):.0f} s): if a longer duration was asked "
                         "for, call it again with \"length_s\": <seconds> in the score (the tracks loop to that "
                         "length), or with more bars.")
        return ToolResult("\n".join(lines), files=files)

    @staticmethod
    def _sandbox_prefix(context: ToolContext, settings, midi_path: Path, outputs: Path) -> list[str] | None:
        """The task sandbox around fluidsynth (network off; the MIDI file, the SoundFont and the program readable)."""
        from engine.formats.midi.render import fluidsynth_setup

        soundfont, program = fluidsynth_setup(settings)
        if not (soundfont and program):
            return None
        from engine.sandbox.core import PURPOSE_SCRIPT, sandbox_prefix_for

        return sandbox_prefix_for(context, purpose=PURPOSE_SCRIPT, extra_writable=[outputs], network=False,
                                  readable=[midi_path, soundfont, Path(program).resolve().parent.parent])


async def _encode_mp3(wav: Path, target: Path) -> tuple[Path | None, str]:
    """The WAV rendering encoded as MP3 next to it (ffmpeg); (None, reason) when it cannot be done."""
    from engine.formats.audio.decode import find_ffmpeg

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None, "No MP3: ffmpeg is not installed (the WAV is there)."
    process = await spawn.start(ffmpeg, "-n", "-loglevel", "error", "-i", str(wav), "-codec:a",      # off the loop
                                "libmp3lame", "-q:a", "2", str(target),
                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _, error = await communicate(process)                # a stopped turn never leaves ffmpeg encoding
    if process.returncode != 0 or not target.exists():
        return None, f"No MP3: ffmpeg failed ({truncate(error.decode(errors='replace').strip(), 300)})."
    return target, ""


def _program(number: int) -> str:
    from engine.formats.midi.theory import program_name

    return program_name(number)
