"""create_chord_sheet: a ChordPro song as a chord sheet (PDF, text, diagrams)."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import free_stem   # free_stem: <stem>, or <stem>_2..., never overwriting
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.media.musician_files_schemas import (CHORD_FORMATS, CHORD_SHEET_DESCRIPTION, CHORD_SHEET_SCHEMA)

from engine.tools.media.musician_files.common import WRITES_NEW_FILES, _stem, musicfiles_settings, read_chordpro_file
from engine.core.service_views import SettingsView


# ---------------------------------------------------------------------------
# create_chord_sheet
# ---------------------------------------------------------------------------

class CreateChordSheetTool(Tool):
    name = "create_chord_sheet"
    group = "documents"
    path_scope = PATH_SCOPE_READ               # sources are only read: the results go into the chat's outputs folder
    path_arguments = ("source", "sources")
    description = CHORD_SHEET_DESCRIPTION
    input_schema = CHORD_SHEET_SCHEMA
    annotations = WRITES_NEW_FILES

    def permission_summary(self, arguments: dict) -> str:
        what = arguments.get("source") or arguments.get("filename") or arguments.get("title") or "chord sheet"
        return f"create_chord_sheet: {what}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.musician_files.chordpro import ChordProError

        services: SettingsView = context.services
        settings = services.settings
        try:
            songs, origin = await self._songs(arguments, context)
            songs = [self._transform(song, arguments) for song in songs]
        except (ChordProError, ValueError, OSError) as exc:
            return ToolResult.failure(f"chord sheet not made: {exc}")
        requested = arguments.get("formats")
        if isinstance(requested, str):
            requested = [requested]
        if isinstance(requested, list) and requested:
            formats = [f for f in (str(x).lower().strip(". ") for x in requested) if f in CHORD_FORMATS]
            unknown = [str(x) for x in requested if str(x).lower().strip(". ") not in CHORD_FORMATS]
            if unknown:
                return ToolResult.failure(f"unknown formats {', '.join(unknown)} (use {', '.join(CHORD_FORMATS)})")
        else:
            formats = ["chordpro", "pdf"]
        instrument = str(arguments.get("instrument") or musicfiles_settings(settings).chord_instrument or "guitar").lower()
        from engine.formats.musician_files.chords import TUNINGS
        if instrument not in TUNINGS:
            return ToolResult.failure(f"unknown instrument '{instrument}' (use {', '.join(TUNINGS)})")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        base_name = arguments.get("filename") or (arguments.get("title") if len(songs) > 1 else "") or songs[0].title \
            or (Path(origin).stem if origin else "") or "song"
        stem = free_stem(outputs, _stem(str(base_name), "song"), [".cho", ".txt", ".pdf", "_chords.png"])
        await context.status(msg("Writing the chord sheet {name}", name=stem))
        files, notes = await asyncio.to_thread(self._write_text_formats, songs, outputs, stem, formats)
        diagram = None
        if "png" in formats or "pdf" in formats:
            diagram = await asyncio.to_thread(self._diagrams, songs, outputs / f"{stem}_chords.png", instrument)
            if diagram is not None and "png" in formats:
                files.append(diagram)
        if "pdf" in formats:
            await context.status(msg("Typesetting the songbook PDF"))
            pdf, note = await self._songbook(songs, outputs, stem, instrument, arguments, context)
            if pdf is not None:
                files.append(pdf)
            notes.append(note)
        if diagram is not None and "png" not in formats:
            diagram.unlink(missing_ok=True)
        from engine.formats.musician_files.chordpro import short_description as describe
        lines = [describe(songs) + "."]
        for song in songs:
            notes += song.warnings[:3]
        if notes:
            lines += [n for n in notes if n]
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
        return ToolResult("\n".join(lines), ok=bool(files), files=files)

    async def _songs(self, arguments: dict, context: ToolContext):
        from engine.formats.musician_files.chordpro import ChordProError, from_chords_over_lyrics, looks_like_chordpro, parse_songbook

        services: SettingsView = context.services
        settings = services.settings
        sources = arguments.get("sources") if isinstance(arguments.get("sources"), list) else []
        if arguments.get("source"):
            sources = [arguments["source"], *sources]
        if sources:
            songs = []
            for raw in sources[:200]:
                path = resolve_target(str(raw), self.path_base(context))
                if not path.is_file():
                    raise ValueError(f"file not found: {path}")
                songs += await asyncio.to_thread(read_chordpro_file, path, settings)
            return songs, str(resolve_target(str(sources[0]), self.path_base(context)))
        text = str(arguments.get("text") or "")
        if not text.strip():
            raise ChordProError("give a ChordPro file (source), several (sources) or the text of a chord sheet")
        if len(text) > 2_000_000:
            raise ChordProError("text too long for a chord sheet")
        songs = parse_songbook(text) if looks_like_chordpro(text) else [from_chords_over_lyrics(text)]
        if arguments.get("title") and len(songs) == 1 and not songs[0].title:
            songs[0].meta["title"] = [str(arguments["title"])[:200]]
        return songs, ""

    @staticmethod
    def _transform(song, arguments: dict):
        from engine.formats.musician_files.chordpro import set_capo, to_key, transpose

        if arguments.get("capo") not in (None, ""):
            song = set_capo(song, int(arguments["capo"]))
        if arguments.get("key"):
            song = to_key(song, str(arguments["key"]).strip())
        elif arguments.get("transpose") not in (None, "", 0):
            song = transpose(song, int(arguments["transpose"]))
        return song

    @staticmethod
    def _write_text_formats(songs, outputs: Path, stem: str, formats: list[str]) -> tuple[list[Path], list[str]]:
        from engine.formats.musician_files.chordpro import to_text, write_songbook

        files: list[Path] = []
        if "chordpro" in formats:
            target = outputs / f"{stem}.cho"
            target.write_text(write_songbook(songs), encoding="utf-8")
            files.append(target)
        if "txt" in formats:
            target = outputs / f"{stem}.txt"
            target.write_text("\n\n".join(to_text(song) for song in songs), encoding="utf-8")
            files.append(target)
        return files, []

    @staticmethod
    def _diagrams(songs, target: Path, instrument: str) -> Path | None:
        from engine.formats.musician_files.chord_diagrams import draw_diagrams
        from engine.formats.musician_files.chords import TUNINGS, fingering_for

        names: dict[str, object] = {}
        for song in songs:
            for name in song.chords():
                names.setdefault(name, fingering_for(name, instrument, song.defines))
        if not names:
            return None
        return draw_diagrams(list(names.items()), target, len(TUNINGS[instrument]))

    async def _songbook(self, songs, outputs: Path, stem: str, instrument: str, arguments: dict,
                        context: ToolContext) -> tuple[Path | None, str]:
        from engine.formats.musician_files.songbook import latex_source, pillow_pdf

        services: SettingsView = context.services
        settings = services.settings
        engine = str(musicfiles_settings(settings).songbook_engine or "auto").lower()
        import tempfile

        from engine.coding.workspace.scratch import scratch_dir

        # A fresh folder of CarlEgid's own scratch: removing it afterwards can never touch a folder of the user
        build = Path(tempfile.mkdtemp(prefix=f"{stem}_songbook_", dir=scratch_dir(context)))
        target = outputs / f"{stem}.pdf"
        try:
            diagrams = []
            for number, song in enumerate(songs):
                diagrams.append(await asyncio.to_thread(self._diagrams, [song], build / f"chords_{number + 1}.png", instrument))
            if engine != "pillow" and shutil.which("lualatex"):
                from engine.tools.files.documents import DEFAULT_BODY_FONT, resolve_font

                font, _ = await resolve_font(musicfiles_settings(settings).body_font or None, DEFAULT_BODY_FONT)
                source = build / "songbook.tex"
                source.write_text(latex_source(songs, diagrams, font, str(arguments.get("title") or "")), encoding="utf-8")
                ok, output = await self._lualatex(context, build, source, passes=2 if len(songs) > 1 else 1)
                if ok and (build / "songbook.pdf").is_file():
                    shutil.copyfile(build / "songbook.pdf", target)
                    return target, f"Songbook PDF typeset by LuaLaTeX ({len(songs)} song(s), chord diagrams for {instrument})."
                if engine == "lualatex":
                    return None, f"LuaLaTeX failed: {output[-600:]}"
                fallback = f"LuaLaTeX failed ({output.strip().splitlines()[-1][:200] if output.strip() else 'no output'}): "
            elif engine == "lualatex":
                return None, "LuaLaTeX is not installed (musicfiles.songbook_engine: lualatex): no PDF."
            else:
                fallback = "LuaLaTeX not used: "
            await asyncio.to_thread(pillow_pdf, songs, diagrams, target)
            return target, fallback + "a simpler songbook PDF drawn with Pillow."
        finally:
            shutil.rmtree(build, ignore_errors=True)

    @staticmethod
    async def _lualatex(context: ToolContext, folder: Path, source: Path, passes: int) -> tuple[bool, str]:
        from engine.tools.code.execution import run_process
        from engine.tools.files.documents import SAFE_TEX_ENV, tex_environment, tex_sandbox
        from engine.sandbox.core import run_sandboxed

        # The source is CarlEgid's own (every song text escaped): sandboxed when possible, like create_document
        sandbox = tex_sandbox(context, folder)
        command = ["lualatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", source.name]
        output = ""
        for _ in range(passes):
            if sandbox is not None:
                run = await run_sandboxed(sandbox, command, folder, 300, extra_env=tex_environment(context),
                                          workspace=context.workspace, label="create_chord_sheet pdf")
                code, output = run.code, run.output
            else:
                code, output = await run_process(command, folder, 300, extra_env=SAFE_TEX_ENV)
            if code != 0:
                return False, output
        return True, output
