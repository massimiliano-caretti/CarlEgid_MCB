"""
Sheet music: create_score, and the reading used by inspect_file / summarize_document / uploads (inspect_score).

Reading (engine/formats/notation): MusicXML (.musicxml, .mxl, and .xml files whose root is a MusicXML or MEI score), ABC (.abc,
every tune), MuseScore (.mscz, .mscx), MEI (.mei), Humdrum **kern (.krn), Capella (.capx) and NoteWorthy (.nwctxt)
-> parts, instruments, key / time / tempo, measures, repeats, notes, the voices with their ranges and tessitura, the
verses of the lyrics, chord symbols, the staff layout, a bounded listing of the first measures, and a piano-roll PNG
(the score played through the MIDI conversion).

create_score writes into the chat's outputs folder, never over an existing file (free_stem, the deletion guard):
  - from a JSON score (the same as create_midi's, with optional "lyrics" per track: one verse or a list of verses,
    tracks sharing a "staff", "clef", "chord_symbols"; the score "layout" satb-2 / satb-4 and "piano_reduction"), or
  - from a source file: a score (any format above) or a MIDI file (quantized: sixteenths and eighth triplets by
    default), or a scanned / photographed page of sheet music (PDF, PNG, JPEG, TIFF) recognised by Audiveris when it
    is installed (engine/formats/notation/omr.py: the result says that recognition can contain errors and must be checked
    against the original; the Audiveris .mxl is delivered too);
  - layout / piano_reduction lay a choir out on 2 or 4 staves with an optional piano reduction (engine/formats/notation/choir.py);
the formats asked: MusicXML (.musicxml), ABC (.abc), MEI (.mei), Humdrum (.krn), NoteWorthy (.nwctxt), LilyPond
(.ly), MIDI (.mid, repeats unrolled), a WAV to listen to (the create_midi rendering: fluidsynth + midi.soundfont when
installed, otherwise the built-in synthesizer) and an engraved PDF and PNG pages ("png") only when LilyPond or
MuseScore is installed (engine/formats/notation/engrave.py; otherwise the result says what to install). A piano-roll PNG
always comes with it.

It is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names sheet music, MusicXML,
ABC notation, MuseScore, LilyPond or score files (several languages), never through the semantic extras, so the
prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.midi_schemas import NOTATION_TRACK_EXTRA, score_schema
from engine.core.service_views import SettingsView

FORMATS = ("musicxml", "abc", "mei", "kern", "nwctxt", "ly", "midi", "wav", "pdf", "png")
# the file each text format is written to
FORMAT_SUFFIXES = {"musicxml": ".musicxml", "abc": ".abc", "mei": ".mei", "kern": ".krn", "nwctxt": ".nwctxt",
                   "ly": ".ly"}


def notation_settings(settings):
    from engine.core.settings import NotationSettings

    return getattr(settings, "notation", None) or NotationSettings()


def max_notes(settings) -> int:
    return max(1, int(notation_settings(settings).max_notes))


def read_score_file(path: Path, settings):
    """Every score of the file, within notation.max_file_mb (NotationError otherwise)."""
    from engine.formats.notation import NotationError, read_scores

    limit = max(1, int(notation_settings(settings).max_file_mb)) * 1024 * 1024
    size = Path(path).stat().st_size
    if size > limit:
        raise NotationError(f"file too large to read as a score ({size:,} bytes, limit {limit:,}: notation.max_file_mb)")
    return read_scores(path, max_notes(settings))


def _stem(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:80] or "score"


def free_stem(folder: Path, stem: str, suffixes: list[str]) -> str:
    """<stem>, or <stem>_2..., so that no output file of this call overwrites an earlier one (the deletion guard)."""
    from engine.security.guards.user_files import free_stem as guarded_free_stem

    return guarded_free_stem(folder, stem, suffixes)


def _roll(score, target: Path, settings) -> Path:
    from engine.formats.midi.render import piano_roll
    from engine.formats.notation.convert import to_midi
    from engine.tools.media.midi import _roll_size, midi_settings

    return piano_roll(to_midi(score), target, *_roll_size(midi_settings(settings)))


async def inspect_score(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + piano roll of a sheet-music file (used by inspect_file and summarize_document)."""
    from engine.formats.notation import NotationError
    from engine.formats.notation.describe import describe_file

    services: SettingsView = context.services
    settings = services.settings
    try:
        scores = await asyncio.to_thread(read_score_file, path, settings)
        text = await asyncio.to_thread(describe_file, scores, path.name, int(notation_settings(settings).max_listed_measures))
    except (NotationError, OSError) as exc:
        return ToolResult.failure(f"score file not read: {exc}")
    files: list[Path] = []
    if preview and scores[0].note_count:
        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.user_files import render_preview
        target = context.workspace / "outputs" / f"{_stem(path.stem)}_pianoroll.png"
        try:
            # Rendered in scratch, delivered only where it replaces nothing different (deletion guard)
            target = await asyncio.to_thread(render_preview, target, lambda out: _roll(scores[0], out, settings),
                                             scratch_dir(context))
            files.append(target)
            text += f"\nPiano roll: {target}"
        except (OSError, ValueError, MemoryError) as exc:
            text += f"\n(No piano roll: {exc})"
    text += ("\n(create_score converts it: MusicXML, ABC, MEI, Humdrum, NoteWorthy, LilyPond, MIDI, WAV"
             + (", PDF" if _engraver(settings) else "") + ")")
    return ToolResult(truncate(text, settings.agent.max_tool_output_chars), files=files)


def _engraver(settings) -> bool:
    from engine.formats.notation.engrave import find_engraver

    try:
        return find_engraver(notation_settings(settings)) is not None
    except OSError:
        return False


class CreateScoreTool(Tool):
    name = "create_score"
    group = "documents"
    path_scope = PATH_SCOPE_READ               # a source file is only read: the results go into the chat's outputs folder
    path_arguments = ("source",)
    description = (
        "Writes sheet music as new files in the outputs folder: MusicXML, ABC, MEI, Humdrum, NoteWorthy, LilyPond, "
        "MIDI, WAV, engraved pdf / png (need LilyPond or MuseScore), plus a piano-roll PNG. Input: score = "
        "create_midi's JSON score, or source = a file to convert (MusicXML/.mxl, ABC, MuseScore, MEI, Humdrum, "
        "Capella, NoteWorthy, MIDI) or a scanned page (PDF/PNG/JPEG/TIFF, read by Audiveris when installed: may "
        "contain errors, tell the user to check it)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            # only the tracks declared: the other score keys are create_midi's, named in the description
            "score": score_schema("{title, tempo, time_signature, key, patterns, length_s, tracks} as for create_midi "
                                  "(or its JSON text)", NOTATION_TRACK_EXTRA, keys=("tracks",)),
            "source": {"type": "string", "description": "File to convert"},
            "formats": {"type": "array", "items": {"type": "string", "enum": list(FORMATS)},
                        "description": "Omitted: musicxml, abc, midi (+ wav)"},
            "tune": {"type": "integer", "minimum": 0, "default": 1, "description": "Tune / movement, from 1"},
            "quantize": {"type": "string", "description": "MIDI source: auto, 1/8, 1/16..."},
            "filename": {"type": "string", "description": "Output name"},
            # aliases (2, closed, open, 4-staves...) accepted: choir_layout refuses an unknown one naming the valid ones
            "layout": {"type": "string", "default": "as-is", "description": "Choir: satb-2 or satb-4 staves"},
            "piano_reduction": {"type": "boolean", "default": False, "description": "Choir piano reduction"},
        },
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        formats = arguments.get("formats") if isinstance(arguments.get("formats"), list) else []
        score = arguments.get("score") if isinstance(arguments.get("score"), dict) else {}
        what = arguments.get("source") or arguments.get("filename") or score.get("title")
        return f"create_score: {what or 'score'}" + (f" ({', '.join(map(str, formats))})" if formats else "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.score import ScoreError
        from engine.formats.notation import NotationError
        from engine.tools.media.midi import midi_settings

        from engine.formats.notation.omr import OmrFailed, OmrUnavailable

        services: SettingsView = context.services
        settings = services.settings
        midi_config = midi_settings(settings)
        try:
            score, origin = await self._score(arguments, context)
            recognised = self._recognised.pop(id(score), None)
            score = await asyncio.to_thread(_apply_layout, score, arguments)
        except (ScoreError, NotationError, OSError, OmrUnavailable, OmrFailed) as exc:
            if isinstance(exc, ScoreError):
                return ToolResult.failure(f"score not valid:\n{exc}")
            if isinstance(exc, OmrUnavailable):
                return ToolResult.failure(str(exc))
            return ToolResult.failure(f"score not made: {exc}")
        requested = arguments.get("formats")
        if isinstance(requested, str):
            requested = [requested]
        if isinstance(requested, list) and requested:
            formats = [f for f in (str(item).lower().strip(". ") for item in requested) if f in FORMATS]
            unknown = [str(item) for item in requested if str(item).lower().strip(". ") not in FORMATS]
            if unknown:
                return ToolResult.failure(f"unknown formats {', '.join(unknown)} (use {', '.join(FORMATS)})")
        else:
            formats = ["musicxml", "abc", "midi"] + (["wav"] if midi_config.render_wav else [])
        if not score.note_count:
            return ToolResult.failure("the score has no notes")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        base = _stem(str(arguments.get("filename") or score.title or (Path(origin).stem if origin else "") or "score"))
        stem = free_stem(outputs, base, [*FORMAT_SUFFIXES.values(), ".mid", ".wav", ".pdf", ".png",
                                         "_page1.png", "_pianoroll.png", "_audiveris.mxl"])
        await context.status(msg("Writing the score {name}", name=stem))
        try:
            files, notes = await asyncio.to_thread(self._write, score, outputs, stem, formats)
        except NotationError as exc:
            return ToolResult.failure(f"score not written: {exc}")
        if recognised is not None:
            raw = outputs / f"{stem}_audiveris.mxl"
            await asyncio.to_thread(raw.write_bytes, recognised)
            files.append(raw)
        if "wav" in formats:
            await context.status(msg("Rendering the audio preview"))
            from engine.formats.midi.analysis import analyse
            from engine.formats.notation.convert import to_midi
            from engine.tools.media.midi import CreateMidiTool, render_listening_wav

            midi_path = outputs / f"{stem}.mid"
            midi = to_midi(score)
            temporary = None
            if not midi_path.exists():
                from engine.formats.midi.smf import write_midi
                temporary = await asyncio.to_thread(write_midi, midi, outputs / f".{stem}.render.mid")
            source_midi = temporary or midi_path
            prefix = CreateMidiTool._sandbox_prefix(context, midi_config, source_midi, outputs)
            wav, note = await asyncio.to_thread(render_listening_wav, midi, source_midi, outputs / f"{stem}.wav",
                                                midi_config, analyse(midi), prefix)
            if temporary:
                temporary.unlink(missing_ok=True)
            files.append(wav)
            notes.append(note)
        engraved = tuple(f for f in ("pdf", "png") if f in formats)
        if engraved:
            await context.status(msg("Engraving the PDF"))
            made, note = await asyncio.to_thread(self._engrave, score, outputs, stem, settings, engraved)
            files += made
            notes.append(note)
        from engine.formats.notation.describe import short_description

        lines = [f"Score '{score.title or stem}'" + (f" from {Path(origin).name}" if origin else "") + ": "
                 + short_description([score]) + ".",
                 "Parts: " + "; ".join(f"{p.name} = {'drums (channel 10)' if p.drums else _program(p.program)}, "
                                       f"{len(p.notes)} notes/chords" for p in score.parts)]
        vocal = _vocal_summary(score)
        if vocal:
            lines.append(vocal)
        if score.warnings:
            lines.append("Notes: " + "; ".join(score.warnings[:6]))
        if recognised is not None:
            from engine.formats.notation.describe import describe_score
            from engine.formats.notation.omr import CHECK_NOTICE

            lines.append(CHECK_NOTICE)
            lines.append("Recognised score:\n" + describe_score(score, int(notation_settings(settings).max_listed_measures)))
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
        lines += notes
        return ToolResult(truncate("\n".join(lines), settings.agent.max_tool_output_chars), files=files)

    async def _score(self, arguments: dict, context: ToolContext):
        from engine.formats.notation import NotationError, is_score_file
        from engine.formats.notation.convert import from_json, from_midi, parse_grid
        from engine.tools.media.midi import is_midi_file, midi_settings, read_limited

        services: SettingsView = context.services
        settings = services.settings
        source = str(arguments.get("source") or "").strip()
        if source:
            path = resolve_target(source, self.path_base(context))
            if not path.is_file():
                raise NotationError(f"file not found: {path}")
            from engine.formats.notation.omr import is_omr_input

            if is_omr_input(path) and not is_midi_file(path):
                return await self._recognise(path, context, arguments)
            if is_midi_file(path):
                from engine.formats.midi.smf import MidiError

                grid = parse_grid(arguments.get("quantize") or notation_settings(settings).quantize)
                try:
                    midi = await asyncio.to_thread(read_limited, path, midi_settings(settings))
                except MidiError as exc:
                    raise NotationError(f"MIDI file not read: {exc}") from exc
                return await asyncio.to_thread(from_midi, midi, grid, path.stem), str(path)
            if not is_score_file(path):
                raise NotationError(f"{path.name} is not a score (MusicXML, .mxl, ABC, MuseScore, MEI, Humdrum, "
                                    "Capella, NoteWorthy), a MIDI file or a scanned page (PDF, PNG, JPEG, TIFF)")
            scores = await asyncio.to_thread(read_score_file, path, settings)
            try:
                tune = int(arguments.get("tune") or 1)
            except (TypeError, ValueError):
                tune = 1
            if not 1 <= tune <= len(scores):
                raise NotationError(f"tune {tune} does not exist: the file has {len(scores)} tune(s)")
            score = scores[tune - 1]
            if len(scores) > 1:
                score.warnings.append(f"tune {tune} of {len(scores)} in the file")
            return score, str(path)
        raw = arguments.get("score")
        if isinstance(raw, str):                       # some models send the object as a JSON string
            import json
            from engine.tools.framework.arguments import closed_json
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                closed = closed_json(raw)                  # only its last brackets missing: closed
                try:
                    raw = json.loads(closed) if closed else None
                except ValueError:
                    raw = None
                if raw is None:
                    raise NotationError("score must be a JSON object with \"tracks\" (or give a source file)") from exc
        if not isinstance(raw, dict):
            raise NotationError("give a JSON score (with \"tracks\") or a source file to convert")
        midi_config = midi_settings(settings)
        return await asyncio.to_thread(from_json, raw, int(midi_config.max_notes), float(midi_config.max_seconds)), ""

    _recognised: dict[int, bytes] = {}         # id(score) -> the Audiveris .mxl of a recognised page (popped in run)

    async def _recognise(self, path: Path, context: ToolContext, arguments: dict):
        """A scanned / photographed page recognised by Audiveris (the first movement; movement = another one)."""
        from engine.formats.notation import NotationError
        from engine.formats.notation.omr import recognize_scores

        services: SettingsView = context.services
        settings = services.settings
        config = notation_settings(settings)
        limit = max(1, int(config.omr_max_file_mb)) * 1024 * 1024
        if path.stat().st_size > limit:
            raise NotationError(f"file too large to recognise ({path.stat().st_size:,} bytes, limit {limit:,}: "
                                "notation.omr_max_file_mb)")
        await context.status(msg("Recognising the sheet music with Audiveris (it can take a few minutes)"))
        scores, raw = await asyncio.to_thread(recognize_scores, path, config, max_notes(settings))
        try:
            movement = int(arguments.get("tune") or 1)
        except (TypeError, ValueError):
            movement = 1
        if not 1 <= movement <= len(scores):
            raise NotationError(f"movement {movement} does not exist: Audiveris recognised {len(scores)}")
        score = scores[movement - 1]
        if len(scores) > 1:
            score.warnings.append(f"movement {movement} of {len(scores)} recognised (tune = another one)")
        if not score.note_count:
            raise NotationError("Audiveris recognised the page but found no notes in it")
        self._recognised[id(score)] = raw[movement - 1]
        return score, str(path)

    @staticmethod
    def _write(score, outputs: Path, stem: str, formats: list[str]) -> tuple[list[Path], list[str]]:
        from engine.formats.midi.smf import write_midi
        from engine.formats.notation.abc import write_abc
        from engine.formats.notation.convert import to_midi
        from engine.formats.notation.kern import write_kern
        from engine.formats.notation.lilypond import write_lilypond
        from engine.formats.notation.mei import write_mei
        from engine.formats.notation.musicxml import write_musicxml
        from engine.formats.notation.noteworthy import write_nwctxt

        writers = {"musicxml": write_musicxml, "abc": write_abc, "mei": write_mei, "kern": write_kern,
                   "nwctxt": write_nwctxt, "ly": write_lilypond}
        files: list[Path] = []
        for kind, suffix in FORMAT_SUFFIXES.items():
            if kind in formats:
                target = outputs / f"{stem}{suffix}"
                target.write_text(writers[kind](score), encoding="utf-8")
                files.append(target)
        if "midi" in formats:
            files.append(write_midi(to_midi(score), outputs / f"{stem}.mid"))
        files.append(_roll(score, outputs / f"{stem}_pianoroll.png", None))
        notes = []
        if score.has_repeats and "midi" in formats:
            notes.append("The MIDI file plays the repeats and endings in full.")
        return files, notes

    @staticmethod
    def _engrave(score, outputs: Path, stem: str, settings, kinds: tuple[str, ...]) -> tuple[list[Path], str]:
        from engine.formats.notation.engrave import EngraveFailed, EngraveUnavailable, engrave
        from engine.formats.notation.musicxml import write_musicxml

        config = notation_settings(settings)
        source = outputs / f"{stem}.musicxml"
        temporary = None
        if not source.exists():
            temporary = source = outputs / f".{stem}.engrave.musicxml"
            source.write_text(write_musicxml(score), encoding="utf-8")
        ly_text = None
        if str(getattr(config, "lilypond_source", "") or "").lower() == "carlegid":
            from engine.formats.notation.lilypond import write_lilypond

            ly_text = write_lilypond(score)
        try:
            made, label = engrave(source, outputs, stem, config, kinds, float(config.engrave_timeout_s), ly_text)
            pages = sum(1 for f in made if f.suffix == ".png")
            what = " and ".join((["PDF"] if "pdf" in kinds else []) + ([f"{pages} PNG page(s)"] if pages else []))
            return made, f"{what} engraved by {label}."
        except (EngraveUnavailable, EngraveFailed) as exc:
            return [], str(exc)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)


def _apply_layout(score, arguments: dict):
    """The choir laid out as asked (layout satb-2 / satb-4, piano_reduction); the score itself otherwise."""
    layout = str(arguments.get("layout") or "").strip().lower()
    piano = arguments.get("piano_reduction") in (True, "true", "yes", 1)
    if layout == "none":                        # choir_layout's synonym of as-is (no schema enum refuses it)
        layout = "as-is"
    if (not layout or layout == "as-is") and not piano:
        return score
    from engine.formats.notation.choir import choir_layout

    return choir_layout(score, layout if layout and layout != "as-is" else "satb-4", piano)


def _vocal_summary(score) -> str:
    """Voices with their ranges and the verses, for a score that sings (empty otherwise)."""
    from engine.formats.notation.choir import is_vocal, voice_ranges
    from engine.formats.notation.describe import lyric_verses
    from engine.formats.notation.model import spell

    if not is_vocal(score):
        return ""

    def name(pitch: int) -> str:
        step, alter, octave = spell(pitch)
        return f"{step}{'#' * alter if alter > 0 else 'b' * -alter}{octave}"

    voices = [item for part in score.parts for item in voice_ranges(part) if item.role]
    pieces = []
    if voices:
        pieces.append("Voices: " + "; ".join(f"{v.name} {name(v.lowest)}-{name(v.highest)}"
                                             + (f" ({v.outside} notes outside the usual range)" if v.outside else "")
                                             for v in voices))
    verses: dict[str, int] = {}
    for voice, number, _ in lyric_verses(score):
        verses[voice] = max(verses.get(voice, 0), number)
    if verses:
        pieces.append("Lyrics: " + "; ".join(f"{voice} {count} verse{'s' if count > 1 else ''}"
                                             for voice, count in verses.items()))
    return ". ".join(pieces)


def _program(number: int) -> str:
    from engine.formats.midi.theory import program_name

    return program_name(number)
