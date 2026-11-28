"""
Audio files (engine/formats/audio): the audio_file tool, and the reading used by inspect_file / summarize_document
(inspect_audio) and by uploads (a one-line description).

inspect_audio describes, by family:
  - audio files (MP3, FLAC, Ogg Vorbis / Opus, M4A, WAV, AIFF...): stream properties, tags, lyrics, cover, plus a
    waveform and a spectrogram PNG (audio.images_on_inspect; samples decoded directly for WAV / AIFF, through ffmpeg
    otherwise);
  - playlists and cue sheets (.m3u / .m3u8 / .pls / .cue): entries, lengths, missing local files;
  - tracker modules (.mod / .xm / .it / .s3m): channels, orders, patterns, samples / instruments, estimated length;
  - SoundFonts and SFZ instruments (.sf2 / .sf3 / .sfz): presets, instruments, samples (engine/tools/media/instruments.py).

audio_file actions:
  info          the description above (no pictures)
  edit_tags     title, artist, album, albumartist, date, genre, tracknumber, discnumber, composer, comment, lyrics,
                cover (an image file) / remove_cover. The result is a tagged COPY in the chat's outputs folder; the
                user's own file is changed only with in_place=true when the user named that file in their message and
                the write rules allow it (the rule of write_file: free in the working folder / open project, else a
                confirmation; protected paths and "deny" rules refuse it). A backup copy is written first, the new
                bytes replace the file in one rename: the file is never emptied or deleted.
  waveform / spectrogram   PNG pictures in the outputs folder
  convert       through ffmpeg into a NEW file (mp3, ogg, opus, flac, wav, aiff, m4a, alac; bit rate, sample rate,
                channels, bit depth, start / end cut, loudness normalisation); tags kept
  playlist      writes an .m3u8 / .m3u / .pls / .cue from a list of entries, or converts a playlist / cue sheet
  split_cue     the tracks of a cue sheet cut out of its audio file (ffmpeg), each tagged

The tool is NOT a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names audio tags, ID3,
the audio extensions, playlists, cue sheets, tracker modules, waveforms or spectrograms (several languages), so the
prompt of unrelated turns stays byte-identical. ffmpeg runs in the task sandbox (network off).
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import PATH_SCOPE_READ, PATH_SCOPE_WRITE, PROJECT_FILES, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.media import audio_schemas as schemas
from engine.tools.media.audio_schemas import ACTIONS
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

VIDEO_SUFFIXES = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".flv", ".wmv", ".mpg", ".mpeg", ".ts")


def audio_settings(context_or_settings):
    from engine.core.settings import AudioSettings

    settings = getattr(context_or_settings, "services", None)
    settings = settings.settings if settings is not None else context_or_settings
    return getattr(settings, "audio", None) or AudioSettings()


def _stem(text: str) -> str:
    return clean_stem(text, "audio", limit=80, dots=False)


def free_target(folder: Path, stem: str, suffix: str) -> Path:
    """outputs/<stem><suffix>, or <stem>_2... when it exists: an earlier result is never overwritten."""
    return free_file(folder, stem, suffix, mkdir=False)


def tag_backend(settings) -> str:
    return "pure" if str(getattr(settings, "tag_backend", "auto")).lower() == "pure" else "auto"


def _too_large(path: Path, settings) -> str | None:
    limit = int(settings.max_file_mb) * 1024 * 1024
    size = path.stat().st_size
    return f"{path.name} is {size // 1048576} MB, over audio.max_file_mb ({settings.max_file_mb})" if size > limit else None


def describe_path(path: Path, settings) -> str:
    """The text description of an audio / playlist / tracker file (no pictures; blocking)."""
    from engine.formats.audio import AudioError, audio_family
    from engine.formats.audio.describe import describe_audio, describe_module, describe_playlist

    family = audio_family(path)
    if family == "playlist":
        from engine.formats.audio.playlists import complete_cue_lengths, read_playlist
        from engine.formats.audio.tags import read_audio_info

        playlist = read_playlist(path)
        if playlist.kind == "cue sheet":
            complete_cue_lengths(playlist, path.parent, lambda p: read_audio_info(p).duration_s)
        return describe_playlist(playlist, path, int(settings.max_listed))
    if family == "tracker":
        from engine.formats.audio.tracker import read_module

        return describe_module(read_module(path), path, int(settings.max_listed))
    if family == "instrument":
        from engine.tools.media.instruments import describe_instrument_path

        return describe_instrument_path(path, settings)
    if family == "audio":
        from engine.formats.audio.tags import read_audio_info

        return describe_audio(read_audio_info(path, tag_backend(settings)), path.stat().st_size)
    raise AudioError(f"{path.name} is not an audio file, playlist, cue sheet, tracker module or instrument")


def short_description(path: Path, settings) -> str:
    """One line for an uploaded file (blocking)."""
    from engine.formats.audio import AudioError, audio_family
    from engine.formats.audio.describe import short_audio, short_module, short_playlist

    family = audio_family(path)
    if family == "playlist":
        from engine.formats.audio.playlists import read_playlist

        return short_playlist(read_playlist(path))
    if family == "tracker":
        from engine.formats.audio.tracker import read_module

        return short_module(read_module(path))
    if family == "instrument":
        from engine.tools.media.instruments import short_instrument

        return short_instrument(path, settings)
    if family == "audio":
        from engine.formats.audio.tags import read_audio_info

        return short_audio(read_audio_info(path, tag_backend(settings)))
    raise AudioError("not an audio file")


def ffmpeg_program(settings) -> str | None:
    from engine.formats.audio.decode import find_ffmpeg

    return find_ffmpeg(str(getattr(settings, "ffmpeg", "") or ""))


def ffmpeg_prefix(context: ToolContext, program: str, readable: list[Path], outputs: Path) -> list[str] | None:
    """The task sandbox around ffmpeg: network off, the inputs and the program readable, the outputs writable."""
    from engine.sandbox.core import PURPOSE_SCRIPT, sandbox_prefix_for

    return sandbox_prefix_for(context, purpose=PURPOSE_SCRIPT, extra_writable=[outputs], network=False,
                              readable=[*readable, Path(program).resolve().parent.parent])


def draw_pictures(path: Path, outputs: Path, settings, kinds: tuple[str, ...], prefix: list[str] | None,
                  program: str | None, title: str) -> tuple[list[Path], list[str]]:
    """Waveform and / or spectrogram PNGs of an audio file (blocking): (files, lines)."""
    from engine.formats.audio.decode import decode
    from engine.formats.audio.describe import duration_text
    from engine.formats.audio.images import spectrogram, waveform

    signal = decode(path, int(settings.max_analysis_samples), float(settings.max_analysis_s), program, prefix,
                    float(settings.convert_timeout_s))
    files: list[Path] = []
    lines: list[str] = []
    span = f"{duration_text(signal.duration_s)}" + ("" if signal.complete else " (the first part only)")
    stem = _stem(path.stem)
    if "waveform" in kinds:
        target = free_target(outputs, f"{stem}_waveform", ".png")
        levels = waveform(signal.samples, signal.rate, target, int(settings.image_width), int(settings.waveform_height),
                          path.name)
        files.append(target)
        from engine.formats.audio.images import dbfs

        lines.append(f"Waveform of {span}: {target} (peak {dbfs(levels['peak'])}, RMS {dbfs(levels['rms'])}"
                     + (", CLIPPING: the peak reaches full scale" if levels["peak"] >= 0.999 else "") + ")")
    if "spectrogram" in kinds:
        target = free_target(outputs, f"{stem}_spectrogram", ".png")
        result = spectrogram(signal.samples, signal.rate, target, int(settings.image_width),
                             int(settings.spectrogram_height), path.name, float(settings.spectrogram_range_db))
        files.append(target)
        lines.append(f"Spectrogram of {span}: {target} (0 to {result['max_hz'] / 1000:.1f} kHz, strongest around "
                     f"{result['dominant_hz']:.0f} Hz)")
    lines.append(f"Samples decoded by {signal.decoder}" + (f", analysed at {signal.rate:.0f} Hz" if
                                                           signal.source_rate != int(signal.rate) else ""))
    return files, lines


async def inspect_audio(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description (+ waveform and spectrogram for audio files) for inspect_file and summarize_document."""
    from engine.formats.audio import DAMAGE_ERRORS, AudioError, audio_family

    settings = audio_settings(context)
    problem = _too_large(path, settings)
    if problem:
        return ToolResult.failure(problem)
    try:
        text = await asyncio.to_thread(describe_path, path, settings)
    except (AudioError, OSError, *DAMAGE_ERRORS) as exc:
        return ToolResult.failure(f"audio file not read: {exc}")
    files: list[Path] = []
    if preview and settings.images_on_inspect and audio_family(path) == "audio":
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        program = ffmpeg_program(settings)
        prefix = ffmpeg_prefix(context, program, [path], outputs) if program else None
        try:
            files, lines = await asyncio.to_thread(draw_pictures, path, outputs, settings,
                                                   ("waveform", "spectrogram"), prefix, program, path.name)
            text += "\n" + "\n".join(lines)
        except (AudioError, OSError, ValueError, MemoryError) as exc:
            text += f"\n(No waveform / spectrogram: {exc})"
    services: SettingsView = context.services
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def names_file(path: Path, texts: list[str]) -> bool:
    """True when the user's own words of this turn name the file (its file name, or its full path)."""
    name = path.name.lower()
    return any(name in text.lower() or str(path).lower() in text.lower() for text in texts if text)


class AudioFileTool(Tool):
    name = "audio_file"
    project_writes = PROJECT_FILES        # edit_tags in_place changes the file itself (delegation/writers.py)
    group = "documents"
    path_scope = PATH_SCOPE_READ          # sources are read; results go into the outputs folder (in_place: write rules
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "cover")    # checked in run() and in requires_confirmation)
    description = schemas.DESCRIPTION
    input_schema = schemas.INPUT_SCHEMA
    operations, operation_key = schemas.OPERATIONS, "action"
    annotations = schemas.ANNOTATIONS

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        """The source, the cover and every local playlist entry (their durations are read): the read rules see all."""
        paths = super().target_paths(arguments, context)
        base = self.path_base(context)
        for entry in arguments.get("entries") or []:
            location = entry.get("location") if isinstance(entry, dict) else entry
            if isinstance(location, str) and location.strip() and "://" not in location:
                paths.append(resolve_target(location, base))
        return paths

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.coding.workspace.paths import is_freely_writable
        from engine.tools.files.files import is_sensitive_path

        if any(is_sensitive_path(str(p)) for p in self.target_paths(arguments, context)):
            return True
        if arguments.get("action") != "edit_tags" or not arguments.get("in_place") or \
                not str(arguments.get("path") or "").strip():
            return False
        target = resolve_target(str(arguments["path"]), self.path_base(context))
        return not is_freely_writable(target, context) or self._write_rule(target, context) == "ask"

    def permission_summary(self, arguments: dict) -> str:
        action = arguments.get("action") or "?"
        text = f"audio_file {action}: {arguments.get('path') or arguments.get('title') or '(new playlist)'}"
        if action == "edit_tags":
            where = "IN PLACE (the file itself)" if arguments.get("in_place") else "on a copy in the outputs folder"
            keys = ", ".join(str(k) for k in (arguments.get("tags") or {}))
            extra = (", cover" if arguments.get("cover") else "") + (", remove cover" if arguments.get("remove_cover") else "")
            text += f" {where} ({keys}{extra})"
        elif action in ("convert", "split_cue", "playlist") and arguments.get("format"):
            text += f" -> {arguments['format']}"
        return text

    @staticmethod
    def _write_rule(target: Path, context: ToolContext) -> str | None:
        store = getattr(context.services, "path_rules", None)
        if store is None:
            return None
        from engine.security.permissions.path_rules import match_rule
        try:
            decision = match_rule(store.rules_for(context), PATH_SCOPE_WRITE, Path(os.path.realpath(target)),
                                  context.project_root)
        except Exception as exc:                       # the rules store must not break the tool
            logger.warning("Path rules for audio_file not read: %s", exc)
            return None
        return decision.action if decision is not None else None

    def _in_place_problem(self, path: Path, context: ToolContext) -> str | None:
        from engine.coding.workspace.paths import is_freely_writable
        from engine.coding.workspace.protected_paths import write_problem
        from engine.tools.web.browser import turn_user_texts

        if not names_file(path, turn_user_texts(context)):
            return (f"in_place refused: the user did not name {path.name} in their message. The tags go to a copy "
                    "(call again without in_place), or ask the user to confirm by naming the file.")
        if not context.computer_access and not is_freely_writable(path, context):
            return "with computer access disabled I can write only in the working folder of the chat"
        protected = write_problem(path, context)
        if protected:
            return protected
        if self._write_rule(path, context) == "deny":
            return f"a permission rule of the user DENIES writing {path}: tag a copy instead"
        return None

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.audio import DAMAGE_ERRORS, AudioError

        action = str(arguments.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return ToolResult.failure(f"action must be one of: {', '.join(ACTIONS)}")
        settings = audio_settings(context)
        base = self.path_base(context)
        raw = str(arguments.get("path") or "").strip()
        path = resolve_target(raw, base) if raw else None
        if path is not None and not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if path is None and action != "playlist":
            return ToolResult.failure("give the path of the file")
        if path is not None:
            problem = _too_large(path, settings)
            if problem:
                return ToolResult.failure(problem)
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        try:
            if action == "info":
                text = await asyncio.to_thread(describe_path, path, settings)
                services: SettingsView = context.services
                return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))
            if action == "edit_tags":
                return await self._edit_tags(path, arguments, context, settings, outputs)
            if action in ("waveform", "spectrogram"):
                return await self._pictures(path, action, context, settings, outputs)
            if action == "convert":
                return await self._convert(path, arguments, context, settings, outputs)
            if action == "playlist":
                return await self._playlist(path, arguments, context, outputs)
            return await self._split_cue(path, arguments, context, settings, outputs)
        except (AudioError, *DAMAGE_ERRORS) as exc:
            return ToolResult.failure(str(exc))
        except OSError as exc:
            return ToolResult.failure(f"{type(exc).__name__}: {exc}")

    # -- edit_tags ---------------------------------------------------------

    async def _edit_tags(self, path: Path, arguments: dict, context: ToolContext, settings, outputs: Path) -> ToolResult:
        from engine.formats.audio import TAGGED_SUFFIXES, AudioError
        from engine.formats.audio.tags import load_cover, normal_changes, read_audio_info, write_tags

        if path.suffix.lower() not in TAGGED_SUFFIXES:
            raise AudioError(f"tags of {path.suffix or 'these'} files are not edited: MP3, FLAC, OGG, Opus, M4A, "
                             "WAV and AIFF are")
        tags = arguments.get("tags") or {}
        if isinstance(tags, str):
            import json

            try:
                tags = json.loads(tags)
            except ValueError as exc:
                raise AudioError("tags must be an object {\"title\": ...}") from exc
        changes = normal_changes(tags if isinstance(tags, dict) else {})
        cover = None
        if arguments.get("cover"):
            cover = load_cover(resolve_target(str(arguments["cover"]), self.path_base(context)))
        remove_cover = bool(arguments.get("remove_cover"))
        if not changes and cover is None and not remove_cover:
            raise AudioError("nothing to change: give tags, cover or remove_cover")
        backend = tag_backend(settings)
        before = await asyncio.to_thread(read_audio_info, path, backend)
        in_place = bool(arguments.get("in_place"))
        lines: list[str] = []
        files: list[Path] = []
        await context.status(msg("Writing the tags of {name}", name=path.name))
        if in_place:
            problem = self._in_place_problem(path, context)
            if problem:
                return ToolResult.failure(problem)
            backup = free_target(outputs, _stem(f"{path.stem}_backup"), path.suffix)
            await asyncio.to_thread(shutil.copy2, path, backup)
            files.append(backup)
            lines.append(f"Backup copy written first: {backup}")
            working = path.with_name(f".{path.name}.carlegid-tagging{path.suffix}")
            try:
                await asyncio.to_thread(shutil.copy2, path, working)
                used = await asyncio.to_thread(write_tags, working, changes, cover, remove_cover, backend)
                await asyncio.to_thread(os.replace, working, path)     # one rename: never a half-written file
            finally:
                if working.exists():
                    working.unlink()                                    # our own temporary copy, never the user's file
            target = path
            lines.append(f"Tags changed in place: {path}")
        else:
            stem = _stem(str(arguments.get("filename") or f"{path.stem}_tagged"))
            target = free_target(outputs, stem, path.suffix)
            await asyncio.to_thread(shutil.copyfile, path, target)
            try:
                used = await asyncio.to_thread(write_tags, target, changes, cover, remove_cover, backend)
            except Exception:
                target.unlink(missing_ok=True)                          # no half-made copy in the outputs folder
                raise
            files.append(target)
            lines.append(f"Tagged copy written: {target} (original unchanged: {path})")
        after = await asyncio.to_thread(read_audio_info, target, backend)
        lines.append(f"Tags written by {used}. Changes:")
        for key in changes:
            old, new = "; ".join(before.tags.get(key, [])) or "(none)", "; ".join(after.tags.get(key, [])) or "(removed)"
            if key == "lyrics":
                old, new = f"{len(old)} characters" if before.tags.get(key) else old, \
                    f"{len(new)} characters" if after.tags.get(key) else new
            lines.append(f"  {key}: {old[:200]} -> {new[:200]}")
        if cover is not None or remove_cover:
            lines.append(f"  pictures: {len(before.pictures)} -> {len(after.pictures)}")
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)

    # -- pictures ------------------------------------------------------------

    async def _pictures(self, path: Path, action: str, context: ToolContext, settings, outputs: Path) -> ToolResult:
        program = ffmpeg_program(settings)
        prefix = ffmpeg_prefix(context, program, [path], outputs) if program else None
        await context.status(msg("Drawing the {kind} of {name}", kind=action, name=path.name))
        files, lines = await asyncio.to_thread(draw_pictures, path, outputs, settings, (action,), prefix, program,
                                               path.name)
        return ToolResult("\n".join(lines), files=files)

    # -- convert -------------------------------------------------------------

    def _require_ffmpeg(self, settings) -> str:
        from engine.formats.audio import AudioError

        program = ffmpeg_program(settings)
        if not program:
            raise AudioError("conversions need ffmpeg, which is not installed (CarlEgid never installs it): "
                             "install ffmpeg, or set audio.ffmpeg to its path")
        return program

    async def _convert(self, path: Path, arguments: dict, context: ToolContext, settings, outputs: Path) -> ToolResult:
        from engine.formats.audio import is_audio_file
        from engine.formats.audio.ffmpeg import TARGETS, convert, normal_format

        fmt = normal_format(arguments.get("format") or "mp3")
        program = self._require_ffmpeg(settings)
        options = {key: arguments.get(key) for key in ("bitrate_kbps", "sample_rate", "channels", "bit_depth", "start",
                                                       "end", "normalize")}
        options["keep_cover"] = is_audio_file(path)          # a video's picture stream is not a cover
        stem = _stem(str(arguments.get("filename") or path.stem))
        target = free_target(outputs, stem, TARGETS[fmt].suffix)
        prefix = ffmpeg_prefix(context, program, [path], outputs)
        await context.status(msg("Converting {name}", name=path.name))
        command = await asyncio.to_thread(convert, program, path, target, fmt, options, float(settings.convert_timeout_s),
                                          prefix)
        lines = [f"Converted to {fmt}: {target} (original unchanged)", "ffmpeg " + " ".join(command[1:])]
        try:
            from engine.formats.audio.describe import stream_line
            from engine.formats.audio.tags import read_audio_info

            lines.append("Result: " + stream_line(await asyncio.to_thread(read_audio_info, target, tag_backend(settings))))
        except Exception as exc:                          # the conversion is done; the description is a bonus
            logger.debug("Converted file not described: %s", exc)
        if fmt in ("ogg", "opus") and options["keep_cover"]:
            lines.append("Note: the cover picture is not carried into Ogg / Opus by ffmpeg (add it with edit_tags).")
        return ToolResult("\n".join(lines), files=[target])

    # -- playlists ------------------------------------------------------------

    async def _playlist(self, path: Path | None, arguments: dict, context: ToolContext, outputs: Path) -> ToolResult:
        from engine.formats.audio import AudioError
        from engine.formats.audio.playlists import WRITERS, Entry, Playlist, read_playlist

        fmt = str(arguments.get("format") or "m3u8").lower().lstrip(".")
        if fmt not in WRITERS:
            raise AudioError(f"playlist format: {', '.join(WRITERS)}")
        writer, suffix = WRITERS[fmt]
        base = self.path_base(context)
        if path is not None:
            playlist = await asyncio.to_thread(read_playlist, path)
            folder = path.parent
            for entry in playlist.entries:              # relative locations would break in the outputs folder
                if not entry.is_url and entry.location and not Path(entry.location).is_absolute():
                    entry.location = str((folder / entry.location.replace("\\", "/")).resolve())
                if entry.file and not Path(entry.file).is_absolute():
                    entry.file = str((folder / entry.file).resolve())
            name = path.stem
        else:
            entries = arguments.get("entries") or []
            if not isinstance(entries, list) or not entries:
                raise AudioError("give entries (paths / URLs or {location, title, artist, duration}) or the path of "
                                 "a playlist to convert")
            playlist = Playlist("new", title=str(arguments.get("title") or ""))
            for item in entries[:5000]:
                data = item if isinstance(item, dict) else {"location": str(item)}
                location = str(data.get("location") or data.get("path") or data.get("url") or "").strip()
                if not location:
                    continue
                entry = Entry(location, str(data.get("title") or ""), str(data.get("artist") or ""))
                if "://" not in location:
                    entry.location = str(resolve_target(location, base))
                if data.get("duration") not in (None, ""):
                    from engine.formats.audio.ffmpeg import parse_time

                    entry.duration_s = parse_time(data.get("duration"))
                if data.get("start") not in (None, ""):
                    from engine.formats.audio.ffmpeg import parse_time

                    entry.start_s = parse_time(data.get("start"))
                    entry.file = entry.location
                playlist.entries.append(entry)
            await asyncio.to_thread(_fill_from_tags, playlist)
            name = playlist.title or "playlist"
        stem = _stem(str(arguments.get("filename") or name))
        target = free_target(outputs, stem, suffix)
        target.write_text(writer(playlist), encoding="utf-8")
        from engine.formats.audio.describe import short_playlist

        return ToolResult(f"Playlist written: {target} ({fmt}; {short_playlist(read_playlist(target))})",
                          files=[target])

    # -- split_cue -------------------------------------------------------------

    async def _split_cue(self, path: Path, arguments: dict, context: ToolContext, settings, outputs: Path) -> ToolResult:
        from engine.formats.audio import AudioError
        from engine.formats.audio.ffmpeg import TARGETS, convert, normal_format, safe_name
        from engine.formats.audio.playlists import local_path, read_playlist

        if path.suffix.lower() != ".cue":
            raise AudioError("split_cue takes a .cue sheet")
        playlist = await asyncio.to_thread(read_playlist, path)
        fmt = normal_format(arguments.get("format") or "flac")
        program = self._require_ffmpeg(settings)
        folder = free_file(outputs, _stem(str(arguments.get("filename") or path.stem)), "", mkdir=False)
        folder.mkdir(parents=True)
        sources = {name: local_path(name, path.parent) for name in playlist.files}
        missing = [name for name, source in sources.items() if source is None or not source.is_file()]
        if missing:
            raise AudioError(f"audio file of the cue sheet not found: {', '.join(missing)}")
        files: list[Path] = []
        lines = [f"Tracks of {path.name} cut into {folder} ({fmt}):"]
        total = len(playlist.entries)
        for index, entry in enumerate(playlist.entries):
            source = sources.get(entry.file)
            if source is None or entry.start_s is None:
                lines.append(f"  track {entry.number}: skipped (no file or INDEX 01)")
                continue
            following = playlist.entries[index + 1] if index + 1 < total else None
            end = following.start_s if following is not None and following.file == entry.file else None
            title = entry.title or f"Track {entry.number}"
            target = folder / f"{entry.number or index + 1:02d} - {safe_name(title)}{TARGETS[fmt].suffix}"
            metadata = {"title": title, "artist": entry.artist, "album": playlist.title,
                        "track": f"{entry.number or index + 1}/{total}"}
            options = {"start": entry.start_s, "end": end, "keep_cover": False,
                       "metadata": {k: v for k, v in metadata.items() if v}}
            await context.status(msg("Cutting track {number} of {total}", number=index + 1, total=total))
            prefix = ffmpeg_prefix(context, program, [source], folder)
            await asyncio.to_thread(convert, program, source, target, fmt, options, float(settings.convert_timeout_s),
                                    prefix)
            files.append(target)
            lines.append(f"  {target.name}")
        return ToolResult("\n".join(lines), files=files)


def _fill_from_tags(playlist) -> None:
    """Titles, artists and lengths of local entries the model did not give, from their tags (blocking)."""
    from engine.formats.audio import is_audio_file
    from engine.formats.audio.tags import read_audio_info

    for entry in playlist.entries[:2000]:
        if entry.is_url or (entry.title and entry.duration_s is not None):
            continue
        path = Path(entry.location)
        if not path.is_file() or not is_audio_file(path):
            continue
        try:
            info = read_audio_info(path)
        except Exception:                                  # an unreadable entry is listed as it is
            continue
        entry.title = entry.title or (info.tags.get("title") or [""])[0]
        entry.artist = entry.artist or (info.tags.get("artist") or [""])[0]
        if entry.duration_s is None:
            entry.duration_s = info.duration_s
