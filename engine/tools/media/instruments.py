"""
Instruments (engine/formats/audio/soundfont.py, sfz.py, audition.py): the instrument tool, and the descriptions used by
inspect_file / summarize_document / uploads (through engine/tools/media/audio.py).

instrument actions:
  info       SoundFont: name, version, author, presets (bank:program name, instruments, key ranges), instruments,
             samples (rate, length, root key, loops, type); SFZ: regions, groups, samples referenced (missing ones
             said), key and velocity ranges
  audition   a short WAV in the chat's outputs folder: the given notes (default C-E-G-C, drums: kick, snare, hats,
             crash) one after the other, then as a chord. SoundFonts through FluidSynth when it is found (the same
             program and SoundFont lookup as the MIDI rendering: midi.fluidsynth, the PATH, the extra program folders,
             the carlegid_tools conda environment), in the task sandbox (network off); otherwise, and for SFZ,
             CarlEgid's own simple sample player. The result says which engine played.

The tool is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names SoundFonts, SFZ,
.sf2 / .sf3 / .sfz or FluidSynth, so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView


def _note_name(number: int) -> str:
    names = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
    return f"{names[number % 12]}{number // 12 - 1}"


def _range(low: int, high: int) -> str:
    return "all keys" if (low, high) == (0, 127) else f"{_note_name(low)}-{_note_name(high)}"


def describe_soundfont(font, max_listed: int = 100) -> str:
    from engine.formats.audio.describe import duration_text
    from engine.formats.audio.soundfont import SAMPLE_TYPES

    info = font.info
    lines = [f"SoundFont {font.path.name}" + (f": \"{info['name']}\"" if info.get("name") else "") +
             f" (version {font.version or '?'}{', SF3 compressed samples' if font.compressed else ''})"]
    for key in ("author", "copyright", "date", "product", "software", "engine"):
        if info.get(key):
            lines.append(f"{key.capitalize()}: {info[key][:200]}")
    if info.get("comment"):
        lines.append(f"Comment: {info['comment'][:600]}")
    banks = sorted({p.bank for p in font.presets})
    lines.append(f"{len(font.presets)} presets in {len(banks)} banks ({', '.join(map(str, banks[:20]))}), "
                 f"{len(font.instruments)} instruments, {len(font.samples)} samples, "
                 f"{font.sample_data_size / 1048576:.1f} MB of sample data" + (", 24-bit" if font.has_24bit else ""))
    lines.append("Presets (bank:program name - instruments):")
    for preset in font.presets[:max_listed]:
        names = []
        for zone in preset.zones:
            if zone.target is not None and zone.target < len(font.instruments):
                label = font.instruments[zone.target].name
                if zone.key_range != (0, 127):
                    label += f" [{_range(*zone.key_range)}]"
                names.append(label)
        lines.append(f"  {preset.bank:3d}:{preset.program:<3d} {preset.name}" +
                     (f" - {', '.join(names[:6])}" + (" ..." if len(names) > 6 else "") if names else ""))
    if len(font.presets) > max_listed:
        lines.append(f"  ... {len(font.presets) - max_listed} more presets")
    lines.append("Instruments (zones):")
    for instrument in font.instruments[:max_listed // 2]:
        zones = [z for z in instrument.zones if z.target is not None]
        span = (min(z.key_range[0] for z in zones), max(z.key_range[1] for z in zones)) if zones else (0, 127)
        lines.append(f"  {instrument.name}: {len(zones)} sample zones, {_range(*span)}")
    if len(font.instruments) > max_listed // 2:
        lines.append(f"  ... {len(font.instruments) - max_listed // 2} more instruments")
    lines.append("Samples:")
    for sample in font.samples[:max_listed // 2]:
        length = "compressed" if sample.compressed else duration_text(sample.frames / sample.rate) if sample.rate else "?"
        loop = ", looped" if sample.loop_end > sample.loop_start else ""
        kind = SAMPLE_TYPES.get(sample.kind & 0xF, "?") + (", ROM" if sample.kind & 0x8000 else "")
        lines.append(f"  {sample.name}: {sample.rate} Hz, {length}, root {_note_name(sample.pitch) if sample.pitch <= 127 else '?'}"
                     f"{loop}, {kind}")
    if len(font.samples) > max_listed // 2:
        lines.append(f"  ... {len(font.samples) - max_listed // 2} more samples")
    for note in font.notes:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def describe_sfz(instrument, max_listed: int = 100) -> str:
    regions = instrument.regions
    samples = sorted({r.sample for r in regions if r.sample})
    missing = [s for s in samples if not s.startswith("*") and not (instrument.path.parent / s).is_file()]
    low, high = min(r.low for r in regions), max(r.high for r in regions)
    layers = len({(r.low_velocity, r.high_velocity) for r in regions})
    lines = [f"SFZ instrument {instrument.path.name}: {len(regions)} regions in {instrument.groups} groups, "
             f"{len(samples)} samples ({len(missing)} missing), keys {_range(low, high)}, {layers} velocity layers"]
    if instrument.control:
        lines.append("Control: " + ", ".join(f"{k}={v}" for k, v in list(instrument.control.items())[:8]))
    if instrument.includes:
        lines.append("Includes: " + ", ".join(instrument.includes[:20]))
    triggers = sorted({r.opcodes.get("trigger", "attack") for r in regions})
    if triggers != ["attack"]:
        lines.append("Triggers: " + ", ".join(triggers))
    if any("seq_length" in r.opcodes for r in regions):
        lines.append("Round robins: yes (seq_length / seq_position)")
    lines.append("Regions (keys, root, velocity, sample):")
    for region in regions[:max_listed]:
        loop = region.opcodes.get("loop_mode", "")
        lines.append(f"  {_range(region.low, region.high)}, root {_note_name(region.root)}, "
                     f"vel {region.low_velocity}-{region.high_velocity}: {region.sample or '(no sample)'}"
                     + (f" ({loop})" if loop else ""))
    if len(regions) > max_listed:
        lines.append(f"  ... {len(regions) - max_listed} more regions")
    if missing:
        lines.append("Missing samples: " + ", ".join(missing[:20]) + (" ..." if len(missing) > 20 else ""))
    for note in instrument.notes[:10]:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def describe_instrument_path(path: Path, settings) -> str:
    if path.suffix.lower() == ".sfz":
        from engine.formats.audio.sfz import read_sfz

        return describe_sfz(read_sfz(path), int(settings.max_listed))
    from engine.formats.audio.soundfont import read_soundfont

    return describe_soundfont(read_soundfont(path), int(settings.max_listed))


def short_instrument(path: Path, settings) -> str:
    if path.suffix.lower() == ".sfz":
        from engine.formats.audio.sfz import read_sfz

        instrument = read_sfz(path)
        return f"SFZ instrument, {len(instrument.regions)} regions, " \
               f"{len({r.sample for r in instrument.regions if r.sample})} samples"
    from engine.formats.audio.soundfont import read_soundfont

    font = read_soundfont(path)
    name = font.info.get("name", "")
    return (f"SoundFont {font.version}{' (SF3)' if font.compressed else ''}, {len(font.presets)} presets, "
            f"{len(font.samples)} samples" + (f": \"{name[:80]}\"" if name else ""))


class InstrumentTool(Tool):
    name = "instrument"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # the instrument is only read; the WAV goes into the outputs folder
    path_arguments = ("path",)
    description = (
        "SoundFonts (.sf2/.sf3) and SFZ (.sfz), only read. info: presets (bank:program name), instruments, samples, "
        "key ranges, SFZ regions and missing samples. audition: a short WAV in the outputs folder of a preset or SFZ "
        "playing the notes in turn, then as a chord. FluidSynth plays SoundFonts when installed, else (and SFZ) a "
        "simple sample player: say which played."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["info", "audition"], "default": "info", "description": "Action"},
            "path": {"type": "string", "description": ".sf2 / .sf3 / .sfz file"},
            "preset": {"type": "string", "description": "Program or name"},
            "bank": {"type": "integer", "minimum": 0, "description": "128 = drums"},
            "notes": {"type": ["array", "string"], "items": {"type": ["string", "integer"]},
                      "description": "\"C4\" or 60, up to 32 (omitted: C4 E4 G4 C5)"},
            "seconds": {"type": "number", "description": "WAV length"},
            "velocity": {"type": "integer", "default": 100, "description": "1-127"},
            # omitted: setting audio.audition_engine; any other value uses the builtin player
            "engine": {"type": "string", "description": "auto, fluidsynth or builtin"},
            "filename": {"type": "string", "description": "WAV name"},
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return f"instrument {arguments.get('action') or '?'}: {arguments.get('path')}" + (
            f" preset {arguments['preset']}" if arguments.get("preset") not in (None, "") else "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.audio import DAMAGE_ERRORS, AudioError, is_instrument_file
        from engine.tools.media.audio import audio_settings

        settings = audio_settings(context)
        action = str(arguments.get("action") or "info").lower()
        if action not in ("info", "audition"):
            return ToolResult.failure("action must be info or audition")
        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not is_instrument_file(path):
            return ToolResult.failure(f"{path.name} is not a SoundFont (.sf2 / .sf3) or an SFZ instrument")
        if path.stat().st_size > int(settings.max_file_mb) * 1024 * 1024:
            return ToolResult.failure(f"{path.name} is over audio.max_file_mb")
        try:
            if action == "info":
                text = await asyncio.to_thread(describe_instrument_path, path, settings)
                services: SettingsView = context.services
                return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))
            return await self._audition(path, arguments, context, settings)
        except (AudioError, OSError, *DAMAGE_ERRORS) as exc:
            return ToolResult.failure(str(exc))

    async def _audition(self, path: Path, arguments: dict, context: ToolContext, settings) -> ToolResult:
        from engine.formats.audio import AudioError
        from engine.formats.audio.audition import parse_notes, timeline
        from engine.tools.media.audio import _stem, free_target

        seconds = float(arguments.get("seconds") or settings.audition_seconds)
        seconds = max(1.0, min(seconds, float(settings.audition_max_seconds)))
        velocity = max(1, min(127, int(arguments.get("velocity") or 100)))
        engine = str(arguments.get("engine") or settings.audition_engine or "auto").lower()
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        rate = int(settings.audition_sample_rate)
        bank = arguments.get("bank")
        bank = int(bank) if bank not in (None, "") else None
        await context.status(msg("Rendering an audition of {name}", name=path.name))
        if path.suffix.lower() == ".sfz":
            if engine == "fluidsynth":
                raise AudioError("FluidSynth does not read SFZ: use engine auto or builtin")
            notes = parse_notes(arguments.get("notes"))
            events = timeline(notes, seconds)
            target = free_target(outputs, _stem(str(arguments.get("filename") or f"{path.stem}_audition")), ".wav")
            line = await asyncio.to_thread(self._sfz_audition, path, events, seconds, rate, velocity, target, settings,
                                           context)
            return ToolResult(f"Audition of {path.name}: {target}\n{line}", files=[target])
        from engine.formats.audio.soundfont import find_preset, read_soundfont

        font = await asyncio.to_thread(read_soundfont, path)
        preset = find_preset(font, arguments.get("preset"), bank)
        notes = parse_notes(arguments.get("notes"), drums=preset.bank == 128)
        events = timeline(notes, seconds, chord=preset.bank != 128)
        stem = _stem(str(arguments.get("filename") or f"{path.stem}_{preset.name}_audition"))
        target = free_target(outputs, stem, ".wav")
        label = f"preset {preset.bank}:{preset.program} \"{preset.name}\", notes " + \
            " ".join(_note_name(n) for n in notes)
        fluidsynth = self._fluidsynth(settings, context) if engine in ("auto", "fluidsynth") else None
        if engine == "fluidsynth" and fluidsynth is None:
            raise AudioError("FluidSynth is not installed (CarlEgid never installs it): use engine builtin")
        if fluidsynth is not None:
            line = await asyncio.to_thread(self._fluidsynth_audition, fluidsynth, path, preset, events, rate,
                                           velocity, target, settings, context)
        else:
            line = await asyncio.to_thread(self._builtin_soundfont, font, preset, events, seconds, rate, velocity,
                                           target)
        return ToolResult(f"Audition of {path.name}, {label}: {target}\n{line}", files=[target])

    @staticmethod
    def _fluidsynth(settings, context: ToolContext) -> str | None:
        from engine.formats.midi.render import find_fluidsynth

        services: SettingsView = context.services
        midi = getattr(services.settings, "midi", None)
        return find_fluidsynth(str(getattr(midi, "fluidsynth", "") or ""))

    @staticmethod
    def _fluidsynth_audition(program: str, path: Path, preset, events, rate: int, velocity: int, target: Path,
                             settings, context: ToolContext) -> str:
        import tempfile

        from engine.formats.audio.audition import midi_bytes, render_fluidsynth
        from engine.coding.workspace.scratch import scratch_dir
        from engine.sandbox.core import PURPOSE_SCRIPT, sandbox_prefix_for

        # The temporary MIDI lives in CarlEgid's scratch folder: next to the WAV it could be a user's .mid of the
        # same name, which writing (and then removing) it would destroy
        with tempfile.TemporaryDirectory(prefix="audition_", dir=scratch_dir(context)) as folder:
            midi_path = Path(folder) / "audition.mid"
            midi_path.write_bytes(midi_bytes(events, preset.program, preset.bank, velocity))
            prefix = sandbox_prefix_for(context, purpose=PURPOSE_SCRIPT, extra_writable=[target.parent], network=False,
                                        readable=[path, midi_path, Path(program).resolve().parent.parent])
            render_fluidsynth(program, path, midi_path, target, rate, float(settings.audition_timeout_s), prefix)
        return f"Played by FluidSynth ({program})."

    @staticmethod
    def _builtin_soundfont(font, preset, events, seconds: float, rate: int, velocity: int, target: Path) -> str:
        from engine.formats.audio.audition import play, soundfont_voices, write_wav

        mix = play(soundfont_voices(font, preset, velocity), events, rate, seconds)
        write_wav(mix, target, rate)
        return ("Played by CarlEgid's simple sample player (FluidSynth not found or not chosen): the samples as "
                "they are, without the SoundFont's envelopes and filters.")

    @staticmethod
    def _sfz_audition(path: Path, events, seconds: float, rate: int, velocity: int, target: Path, settings,
                      context: ToolContext) -> str:
        from engine.formats.audio.audition import play, sfz_voices, write_wav
        from engine.formats.audio.decode import decode
        from engine.formats.audio.sfz import read_sfz
        from engine.tools.media.audio import ffmpeg_prefix, ffmpeg_program

        instrument = read_sfz(path)
        program = ffmpeg_program(settings)

        def load(sample: Path):
            prefix = ffmpeg_prefix(context, program, [sample], target.parent) if program else None
            signal = decode(sample, max_samples=int(rate * 60), max_seconds=60.0, ffmpeg=program, prefix=prefix,
                            timeout_s=float(settings.audition_timeout_s), analysis_rate=rate)
            return signal.samples, signal.rate

        voices = sfz_voices(instrument, load, velocity)
        mix = play(voices, events, rate, seconds)
        if not mix.any():
            from engine.formats.audio import AudioError

            raise AudioError("no region of the instrument played those notes" +
                             (f" (missing samples: {', '.join(sorted(voices.missing)[:5])})" if voices.missing else ""))
        write_wav(mix, target, rate)
        note = f" Missing samples skipped: {', '.join(sorted(voices.missing)[:5])}." if voices.missing else ""
        return "Played by CarlEgid's simple sample player (FluidSynth does not read SFZ)." + note
