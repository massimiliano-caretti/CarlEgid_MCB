"""
Tools to understand long or non-textual content.

  summarize_document  reads IN FULL a document longer than the context (PDFs of
                      hundreds of pages, books, logs) block by block and returns its
                      summary or the answer to a question (see agents/long_document.py)
  analyze_video       understands a video: key frames described by the vision model
                      + transcript of the audio, with timestamps
"""

from __future__ import annotations

import asyncio
import math
import shutil
from datetime import datetime
from pathlib import Path

from engine.agents.specialists.long_document import LongDocumentReader
from engine.agents.prompts.prompts import LANGUAGE_NAMES
from engine.coding.workspace.paths import resolve_code_path
from engine.core.platform import os_support
from engine.core.i18n import msg
from engine.knowledge.loaders.documents import SUPPORTED_EXTENSIONS
from engine.formats.mesh3d.readers import is_3d_file
from engine.assistant.speech.transcription_quality import QUALITY_PARAMETER, decide_async, transcribe_kwargs
from engine.tools.files.inspect import DATA_FILE_SUFFIXES, is_compressed_file, is_safe_archive, summarize_archive
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.code.execution import run_process
from engine.tools.media.generation import MAX_TRANSCRIBE_BYTES
from engine.tools.media.midi import is_midi_file
from engine.tools.media import video_inspect, video_watch
from engine.core.service_views import MediaBackends, ModelAccess

MAX_FRAMES = 10
MIN_FRAMES = 3
SECONDS_PER_FRAME = 20          # about one frame every 20 seconds (within MIN/MAX)
FRAME_WIDTH = 768
MAX_TRANSCRIPT_CHARS = 6000
FRAME_QUESTION = "Describe in 1-2 sentences what is seen in this frame of a video (people, actions, place, visible text)."


class SummarizeDocumentTool(Tool):
    name = "summarize_document"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    group = "files"
    description = (
        "Reads IN FULL a long document (PDF, Word, slides, text, book: even hundreds of pages) block by block and "
        "returns the summary or the answer to a question, with page references where available. It also reads "
        "the documents inside archives (zip, tar.*, 7z, rar...); structured files (audio, 3D, CAD, data...) are "
        "described from their structure. Use it when a document is longer than ~15 pages, instead of reading only "
        "its beginning. It can take a few minutes."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File to read"},
            "question": {"type": "string", "description": "Question to answer (empty = general summary)"},
            "detail": {"type": "string", "default": "normal", "description": "short, normal or detailed"},
        },
        "required": ["path"],
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if is_3d_file(path):
            # 3D models and G-code: measured, not read as text (statistics, header facts, a preview image)
            from engine.tools.media.model3d import inspect_3d
            return await inspect_3d(path, context)
        from engine.formats.scientific_files import is_science_file
        if is_science_file(path):
            # scientific files (sequences, alignments, variants, structures, FITS, spectra, slides): described from
            # their structure with bounded scans, not read as text
            from engine.tools.formats.scientific_files import inspect_science
            return await inspect_science(path, context)
        if path.suffix.lower() in DATA_FILE_SUFFIXES:
            # SPSS / Stata / SAS / MATLAB / R data: described (variables, labels, statistics), not read as text
            from engine.tools.files.inspect import InspectFileTool
            return await InspectFileTool()._inspect_path(path, {}, context)
        if is_midi_file(path):
            # MIDI: parsed (tracks, instruments, tempo, notes in bar:beat), not read as text; a piano-roll image
            from engine.tools.media.midi import inspect_midi
            return await inspect_midi(path, context)
        from engine.formats.musician_files import is_music_file
        if is_music_file(path):
            # chord sheets, tablatures, DAW projects: described from their structure, not read as text
            from engine.tools.media.musician_files import inspect_music_file
            return await inspect_music_file(path, context)
        from engine.formats.fritzing import is_fritzing_file
        if is_fritzing_file(path):
            # Fritzing sketches / parts: described from their structure (parts, netlist), not read as text
            from engine.tools.formats.fritzing import inspect_fritzing
            return await inspect_fritzing(path, context)
        from engine.tools.formats.geodata import inspect_geo, is_geo_input
        if is_geo_input(path):
            # GeoJSON / GPX / KML / Shapefile: measured (tracks, lengths, bbox) with a map preview, not read as text
            return await inspect_geo(path, context)
        from engine.formats.notation import is_score_file
        if is_score_file(path):
            # sheet music: described from its structure (parts, key, measures, notes, lyrics), not read as text
            from engine.tools.media.notation import inspect_score
            return await inspect_score(path, context)
        from engine.formats.sqlite import is_sqlite_file
        if is_sqlite_file(path):
            # SQLite databases: described (schema, row counts, first rows) read-only, not read as text
            from engine.tools.files.sqlite import inspect_sqlite
            return await inspect_sqlite(path, context)
        from engine.formats.photos import is_photo_file
        if is_photo_file(path):
            # PSD / camera RAW / EXR / HEIC: described from their structure (layers, EXIF, channels), with a preview
            from engine.tools.media.photos import inspect_photo
            return await inspect_photo(path, context)
        from engine.formats.cad import is_cad_file
        if is_cad_file(path):
            # KiCad / Gerber / drill files: described from their structure (components, nets, layers), not as text
            from engine.tools.formats.cad import inspect_cad
            return await inspect_cad(path, context)
        from engine.formats.signatures import is_signature_file
        if is_signature_file(path) and path.suffix.lower() in (".p7s", ".tsr", ".tst"):
            # a detached signature / time-stamp holds no document: verified and described (signers, time)
            from engine.tools.formats.signatures import inspect_signed
            return await inspect_signed(path, context)
        from engine.formats.diagrams import is_diagram_file
        if is_diagram_file(path):
            # diagrams: described from their structure (nodes, edges, groups; messages), with a preview
            from engine.tools.media.diagrams import inspect_diagram
            return await inspect_diagram(path, context)
        from engine.formats.medical_imaging import is_medical_file
        if is_medical_file(path):
            # medical images (DICOM, NIfTI, NRRD, MetaImage, Analyze): metadata and planes, never read as text
            from engine.tools.formats.medical_imaging import inspect_medical
            return await inspect_medical(path, context)
        from engine.formats.health import is_health_file
        if is_health_file(path):
            # health files: described locally (channels, statistics, traces), identifiers masked, chat marked
            from engine.tools.formats.health import inspect_health
            return await inspect_health(path, context)
        from engine.formats.fiscal import is_fiscal_file
        if is_fiscal_file(path):
            # Italian tax files (e-invoices, SdI receipts, LIPE, receipts, AdE supplies): readable view + checks
            from engine.tools.formats.fiscal import inspect_fiscal
            return await inspect_fiscal(path, context)
        from engine.formats.finance import is_finance_file
        if is_finance_file(path):
            # accounting / bank files: the readable view with balances, ratios and checks (not the raw XML / records)
            from engine.tools.formats.finance import inspect_finance
            return await inspect_finance(path, context)
        from engine.formats.graphics import graphic_family
        if graphic_family(path) not in (None, "tiff", "animation", "jxl"):
            # graphics files: described from their structure (layers, glyphs, colours, elements), with a preview;
            # raster images (TIFF scans, GIFs, JPEG XL) keep the document reader (their text is read)
            from engine.tools.media.graphics import inspect_graphic
            return await inspect_graphic(path, context)
        from engine.formats.legislation import is_legislation_file
        if is_legislation_file(path):
            # laws (Akoma Ntoso / Normattiva XML): the structured view, article by article
            from engine.tools.formats.legislation import inspect_legislation
            return await inspect_legislation(path, context)
        from engine.formats.audio import audio_family
        if audio_family(path):
            # audio files, playlists / cue sheets, tracker modules: described from their tags and structure
            from engine.tools.media.audio import inspect_audio
            return await inspect_audio(path, context)
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS and (is_safe_archive(path) or is_compressed_file(path)):
            # zip / tar / 7z / rar... (and report.pdf.gz): safe extraction into a temporary folder, then the documents
            # inside are read (an .epub is a zip but a document: read as one)
            return await summarize_archive(path, context, lambda inner: self._read(inner, arguments, context))
        return await self._read(path, arguments, context)

    async def _read(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        services: ModelAccess = context.services
        reader = LongDocumentReader(services.ollama, services.settings.memory.summary_model,
                                    services.settings.paths.data_dir / "cache" / "summaries")
        try:
            summary, stats = await reader.read(path, str(arguments.get("question") or ""), str(arguments.get("detail") or "normal").strip().lower(),
                                               LANGUAGE_NAMES.get(getattr(context, "language", "it"), "Italian"), context.status)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        note = (f"[Document read in full: {stats['blocks']} blocks"
                + (f", {stats['chars']:,} characters" if stats.get("chars") else "") + "]")
        return ToolResult(f"{note}\n\n{summary}")


class AnalyzeVideoTool(Tool):
    name = "analyze_video"
    read_only = True
    path_scope = "file_read"
    group = "media"
    description = (
        "Understands a VIDEO file (mp4, mkv, mov, webm...): 3-10 key frames described by the vision model plus the "
        "speech (max 6000 characters), as a timeline (mm:ss). For 'what happens in this video?'. Full "
        "transcript: transcribe_audio."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Video file"},
            "question": {"type": "string", "description": "What to focus on (optional)"},
            "quality": {**QUALITY_PARAMETER, "description": "speech transcription: " + QUALITY_PARAMETER["description"]},
            "range": {"type": "string", "description": "Closer look: start-end s, e.g. 7-9"},
        },
        "required": ["path"],
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not os_support.find_program("ffmpeg") or not os_support.find_program("ffprobe"):
            return ToolResult.failure("ffmpeg is not installed")
        code, output = await run_process([os_support.program("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                         context.workspace, 60)
        try:
            duration = float(output.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return ToolResult.failure(f"cannot read the video: {output[-200:]}")
        if not math.isfinite(duration) or duration < 0:                 # "nan" / "inf" from a broken container
            return ToolResult.failure(f"cannot read the video: duration {duration}")

        has_audio, audio_streams = await run_process([os_support.program("ffprobe"), "-v", "error", "-select_streams", "a", "-show_entries",
                                                      "stream=index", "-of", "csv=p=0", str(path)], context.workspace, 60)
        if str(arguments.get("range") or "").strip():   # a closer look at one bounded stretch (A63-12)
            return await self._inspect(path, arguments, context, duration, has_audio == 0 and bool(audio_streams.strip()))
        transcribe = has_audio == 0 and bool(audio_streams.strip()) and path.stat().st_size <= MAX_TRANSCRIBE_BYTES
        quality = None
        if transcribe:                                  # fast or accurate speech model: said, or asked before any work
            decision = await decide_async(context, path, arguments.get("quality"))   # review 2026-10-29
            if decision.question is not None:
                return decision.question
            quality = decision.quality

        question = str(arguments.get("question") or "").strip()
        frames_dir = context.workspace / "scripts" / f"frames_{datetime.now():%Y%m%d_%H%M%S_%f}"   # one per call
        frames_dir.mkdir(parents=True, exist_ok=True)
        try:
            timeline, transcript, segments, sounds = await self._watch(
                path, context, duration, question, frames_dir, has_audio == 0 and bool(audio_streams.strip()),
                transcribe, quality)
        finally:                                        # the frames are scratch: removed also when a step fails
            shutil.rmtree(frames_dir, ignore_errors=True)
        if not timeline and not transcript and not segments and not sounds:
            return ToolResult.failure("could not extract either images or audio from the video")
        head = f"VIDEO: {path.name}, duration {int(duration // 60)} min {int(duration % 60)} s"
        if segments is not None or sounds:              # settings.video: one timeline of what is seen, said, heard
            woven, cut = video_watch.weave(timeline, segments or [], sounds, MAX_TRANSCRIPT_CHARS)
            parts = [head, "TIMELINE (SEEN = a frame described, SAID = speech, SOUNDS = music and other sounds):\n"
                     + (woven or "(nothing readable)")]
            if cut:
                parts.append("[speech truncated: for the full text use transcribe_audio]")
            if transcript.strip() and segments is None:     # sounds on, timed speech off: the speech as before
                parts.append(f"WHAT IS HEARD (transcript):\n{transcript.strip()[:MAX_TRANSCRIPT_CHARS]}")
            if question:
                parts.append(f"Use this information to answer the question: {question}")
            return ToolResult("\n\n".join(parts))
        lines = [f"[{video_watch.stamp(moment)}] {' '.join(text.split())}" for moment, text in timeline]
        parts = [head, "WHAT IS SEEN (key frames):\n" + ("\n".join(lines) or "(no readable frame)")]
        if transcript.strip():
            clipped = transcript.strip()
            if len(clipped) > MAX_TRANSCRIPT_CHARS:
                clipped = clipped[:MAX_TRANSCRIPT_CHARS] + "... [transcript truncated: for the full text use transcribe_audio]"
            parts.append(f"WHAT IS HEARD (transcript):\n{clipped}")
        if question:
            parts.append(f"Use this information to answer the question: {question}")
        return ToolResult("\n\n".join(parts))

    @staticmethod
    async def _inspect(path: Path, arguments: dict, context: ToolContext, duration: float, has_audio: bool) -> ToolResult:
        question = str(arguments.get("question") or "").strip()
        prompt = FRAME_QUESTION + (f" Pay attention to: {question}" if question else "")
        frames_dir = context.workspace / "scripts" / f"look_{datetime.now():%Y%m%d_%H%M%S_%f}"
        frames_dir.mkdir(parents=True, exist_ok=True)
        try:
            return await video_inspect.inspect_range(path, context, duration, str(arguments["range"]), question, prompt,
                                                     has_audio, arguments.get("quality"), frames_dir)
        finally:                                        # scratch frames and audio, removed also on a failure
            shutil.rmtree(frames_dir, ignore_errors=True)

    @staticmethod
    async def _watch(path: Path, context: ToolContext, duration: float, question: str, frames_dir: Path,
                     has_audio: bool, transcribe: bool, quality) -> tuple[list, str, list | None, list]:
        """
        ([(moment, frame description)], plain transcript, timed speech segments or None, sounds). settings.video
        chooses where the frames are taken (scene cuts), whether the speech keeps its times and whether the sounds
        are heard; off = frames at fixed steps and the plain transcript, as before.
        """
        settings = getattr(context.services, "settings", None)
        video = getattr(settings, "video", None)
        frame_count = int(min(MAX_FRAMES, max(MIN_FRAMES, duration // SECONDS_PER_FRAME)))
        moments = [duration * (index + 0.5) / frame_count for index in range(frame_count)]
        if video is not None and video.scene_frames and duration <= float(video.scene_max_s):
            await context.status(msg("Watching the video: finding its scene changes"))
            cuts = await video_watch.scene_cuts(path, context.workspace, float(video.scene_threshold), frames_dir)
            if cuts:
                moments = video_watch.pick_moments(duration, cuts, frame_count)
        timeline: list[tuple[float, str]] = []
        prompt = FRAME_QUESTION + (f" Pay attention to: {question}" if question else "")
        services: MediaBackends = context.services
        for index, moment in enumerate(moments):
            frame = frames_dir / f"frame_{index + 1:02d}.jpg"
            await context.status(msg("Watching the video: frame {index} of {total}", index=index + 1, total=len(moments)))
            await run_process([os_support.program("ffmpeg"), "-y", "-loglevel", "error", "-ss", f"{moment:.2f}", "-i", str(path), "-frames:v", "1",
                               "-vf", f"scale={FRAME_WIDTH}:-2", str(frame)], context.workspace, 120)
            if not frame.exists():
                continue
            description = await services.vision.describe_path(frame, prompt)
            timeline.append((moment, description))

        transcript, segments, sounds = "", None, []
        if has_audio and video is not None and video.sound_events:
            await context.status(msg("Listening to the sounds of the video"))
            sounds = await video_watch.sound_events(path, settings)
        if has_audio:
            await context.status(msg("Transcribing the audio of the video"))
            stt = services.stt
            from engine.assistant.speech.model_download import ensure_speech_model

            refusal = await ensure_speech_model(context, quality) if transcribe else ""   # asks first (D80)
            timed = video is not None and video.timed_transcript
            try:
                if refusal:
                    transcript = f"(audio not transcribed: {refusal})"
                elif not transcribe:
                    transcript = "(audio not transcribed: the file is too large, use transcribe_audio on an extracted audio track)"
                elif timed:                             # [(start, end, text)], woven with the frames by time
                    options = transcribe_kwargs(quality)
                    segments = await asyncio.to_thread(lambda: stt.transcribe_segments(path.read_bytes(), None, **options))
                else:                                   # read in the worker thread: never on the event loop
                    options = transcribe_kwargs(quality)
                    transcript = await asyncio.to_thread(lambda: stt.transcribe(path.read_bytes(), None, **options))
            except Exception as exc:                    # a video without speech or an unusual audio format is not an error
                transcript = f"(transcription failed: {type(exc).__name__})"
        return timeline, transcript, segments, sounds
