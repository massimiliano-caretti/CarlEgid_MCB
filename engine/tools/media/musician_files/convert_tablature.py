"""convert_tablature: a tablature to other formats."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import free_stem   # free_stem: <stem>, or <stem>_2..., never overwriting
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.media.musician_files_schemas import (TAB_FORMATS,
                                                       TABLATURE_DESCRIPTION, TABLATURE_SCHEMA)

from engine.tools.media.musician_files.common import (
    WRITES_NEW_FILES,
    _check_size,
    _stem,
    musicfiles_settings,
    read_tab_file,
)
from engine.core.service_views import SettingsView


# ---------------------------------------------------------------------------
# convert_tablature
# ---------------------------------------------------------------------------

def _formats(arguments: dict, allowed: tuple[str, ...], default: list[str]) -> list[str]:
    """The requested formats (ValueError naming the unknown ones) or the defaults."""
    requested = arguments.get("formats")
    if isinstance(requested, str):
        requested = [requested]
    if not isinstance(requested, list) or not requested:
        return default
    unknown = [str(x) for x in requested if str(x).lower().strip(". ") not in allowed]
    if unknown:
        raise ValueError(f"unknown formats {', '.join(unknown)} (use {', '.join(allowed)})")
    return [f for f in (str(x).lower().strip(". ") for x in requested) if f in allowed]


class ConvertTablatureTool(Tool):
    name = "convert_tablature"
    group = "documents"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("source",)
    description = TABLATURE_DESCRIPTION
    input_schema = TABLATURE_SCHEMA
    annotations = WRITES_NEW_FILES

    def permission_summary(self, arguments: dict) -> str:
        what = arguments.get("source") or arguments.get("filename") or "tablature"
        return f"convert_tablature: {what}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.midi.score import ScoreError
        from engine.formats.notation import NotationError

        services: SettingsView = context.services
        settings = services.settings
        try:
            formats = _formats(arguments, TAB_FORMATS, ["musicxml", "midi", "tab"])
            tab, origin = await self._tab(arguments, context)
        except (ValueError, OSError, KeyError, NotationError, ScoreError) as exc:
            return ToolResult.failure(f"tablature not converted: {exc}")
        score = tab.score
        wanted = arguments.get("tracks")
        if isinstance(wanted, list) and wanted:
            try:
                indexes = sorted({int(n) - 1 for n in wanted})
            except (TypeError, ValueError):
                return ToolResult.failure("tracks must be track numbers from 1")
            if any(not 0 <= i < len(score.parts) for i in indexes):
                return ToolResult.failure(f"the file has {len(score.parts)} track(s)")
            score.parts = [score.parts[i] for i in indexes]
        if not score.note_count:
            return ToolResult.failure("the tablature has no notes")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        base = arguments.get("filename") or score.title or (Path(origin).stem if origin else "") or "tablature"
        stem = free_stem(outputs, _stem(str(base), "tablature"), [".musicxml", ".mid", "_tab.txt", "_pianoroll.png"])
        await context.status(msg("Writing the tablature {name}", name=stem))
        tab_staff = str(musicfiles_settings(settings).tab_staff or "both").lower()
        files, notes = await asyncio.to_thread(self._write, score, outputs, stem, formats, tab_staff)
        from engine.formats.musician_files.tabfile import short_description as describe

        lines = [describe(tab) + (f" (from {Path(origin).name})" if origin else "") + "."]
        lines += notes + score.warnings[:6]
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
        return ToolResult("\n".join(lines), files=files)

    async def _tab(self, arguments: dict, context: ToolContext):
        from engine.formats.musician_files import kind_of
        from engine.formats.musician_files.tab import assign_frets, from_json, looks_like_ascii_tab, parse_tuning, read_ascii_tab
        from engine.formats.musician_files.tabfile import TabError, TabFile

        services: SettingsView = context.services
        settings = services.settings
        time = (4, 4)
        text_time = str(arguments.get("time_signature") or "4/4")
        top, _, bottom = text_time.partition("/")
        if top.strip().isdigit() and bottom.strip().isdigit():
            time = (max(1, min(32, int(top))), int(bottom) if int(bottom) in (1, 2, 4, 8, 16) else 4)
        tempo = max(20.0, min(400.0, float(arguments.get("tempo") or 120)))
        source = str(arguments.get("source") or "").strip()
        if source:
            path = resolve_target(source, self.path_base(context))
            if not path.is_file():
                raise ValueError(f"file not found: {path}")
            if kind_of(path) == "tab":
                if path.suffix.lower() in (".tab", ".btab"):
                    _check_size(path, settings)
                    return await asyncio.to_thread(read_ascii_tab, path.read_text(encoding="utf-8", errors="replace"),
                                                   path.stem, time, tempo), str(path)
                return await asyncio.to_thread(read_tab_file, path, settings), str(path)
            from engine.formats.notation import is_score_file
            from engine.tools.media.midi import is_midi_file
            if is_midi_file(path) or is_score_file(path):
                from engine.tools.media.notation import CreateScoreTool

                score, _ = await CreateScoreTool()._score({"source": str(path)}, context)
                tuning = parse_tuning(arguments.get("tuning"))
                capo = max(0, min(12, int(arguments.get("capo") or 0)))
                missing = 0
                for part in score.parts:
                    if not part.drums:
                        missing += assign_frets(part, tuning, capo)
                if missing:
                    score.warnings.append(f"{missing} pitch(es) out of the strings' reach: in the score, not in the TAB")
                return TabFile(score, f"{score.source_format} score, frets assigned"), str(path)
            _check_size(path, settings)
            text = path.read_text(encoding="utf-8", errors="replace")
            if looks_like_ascii_tab(text):
                return await asyncio.to_thread(read_ascii_tab, text, path.stem, time, tempo), str(path)
            raise TabError(f"{path.name} is not a tablature (Guitar Pro, ASCII tab), a score or a MIDI file")
        raw = arguments.get("tab")
        if isinstance(raw, str) and raw.strip():
            import json
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                raise TabError("tab must be a JSON object with \"tracks\"") from exc
        if isinstance(raw, dict):                # off the event loop, like the file readers (review 2026-10-29)
            return await asyncio.to_thread(from_json, raw), ""
        text = str(arguments.get("text") or "")
        if text.strip():
            return await asyncio.to_thread(read_ascii_tab, text, str(arguments.get("filename") or ""), time, tempo), ""
        raise TabError("give a source file, an ASCII tab text or a JSON tab")

    @staticmethod
    def _write(score, outputs: Path, stem: str, formats: list[str], tab_staff: str) -> tuple[list[Path], list[str]]:
        from engine.formats.midi.smf import write_midi
        from engine.formats.musician_files.tab import write_ascii_tab
        from engine.formats.notation.convert import to_midi
        from engine.formats.notation.musicxml import write_musicxml
        from engine.tools.media.notation import _roll

        files: list[Path] = []
        notes: list[str] = []
        if "musicxml" in formats:
            target = outputs / f"{stem}.musicxml"
            target.write_text(write_musicxml(score, tab_staff), encoding="utf-8")
            files.append(target)
        if "midi" in formats:
            files.append(write_midi(to_midi(score), outputs / f"{stem}.mid"))
        if "tab" in formats:
            fretted = [i for i, p in enumerate(score.parts) if p.tuning and not p.drums]
            if fretted:
                target = outputs / f"{stem}_tab.txt"
                target.write_text("\n".join(write_ascii_tab(score, i) for i in fretted), encoding="utf-8")
                files.append(target)
            else:
                notes.append("No ASCII tab: no track has strings.")
        if "png" in formats:
            files.append(_roll(score, outputs / f"{stem}_pianoroll.png", None))
        return files, notes
