"""Inspecting a musician file: its description and its chord-diagram preview."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult, truncate

from engine.tools.media.musician_files.common import (
    _check_size,
    _stem,
    musicfiles_settings,
    read_chordpro_file,
    read_tab_file,
)
from engine.tools.media.musician_files.create_chord_sheet import CreateChordSheetTool
from engine.core.service_views import SettingsView


def _diagram_png(songs, target: Path, settings) -> Path | None:
    from engine.formats.musician_files.chords import TUNINGS

    instrument = str(musicfiles_settings(settings).chord_instrument or "guitar").lower()
    return CreateChordSheetTool._diagrams(songs, target, instrument if instrument in TUNINGS else "guitar")


def short_description(path: Path, settings) -> str | None:
    """One line for an uploaded musicians' file (None for other files)."""
    from engine.formats.musician_files import kind_of

    kind = kind_of(path)
    if kind == "chordpro":
        from engine.formats.musician_files.chordpro import short_description as describe
        return describe(read_chordpro_file(path, settings))
    if kind == "tab":
        from engine.formats.musician_files.tabfile import short_description as describe_tab
        return describe_tab(read_tab_file(path, settings))
    if kind == "daw":
        from engine.formats.musician_files.daw import read_project
        from engine.formats.musician_files.daw import short_description as describe_daw
        _check_size(path, settings)
        return describe_daw(read_project(path))
    return None


async def inspect_music_file(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description (+ a picture) of a chord sheet, a tablature or a DAW project."""
    from engine.formats.musician_files import kind_of

    kind = kind_of(path)
    try:
        if kind == "chordpro":
            return await _inspect_chordpro(path, context, preview)
        if kind == "tab":
            return await _inspect_tab(path, context, preview)
        if kind == "daw":
            return await _inspect_daw(path, context)
    except (ValueError, OSError, KeyError) as exc:
        return ToolResult.failure(f"{path.name} not read: {exc}")
    return ToolResult.failure(f"{path.name} is not a chord sheet, tablature or DAW project")


async def _inspect_chordpro(path: Path, context: ToolContext, preview: bool) -> ToolResult:
    from engine.formats.musician_files.chordpro import describe_songbook

    services: SettingsView = context.services
    settings = services.settings
    songs = await asyncio.to_thread(read_chordpro_file, path, settings)
    text = describe_songbook(songs, path.name)
    files: list[Path] = []
    if preview and any(song.chords() for song in songs):
        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.user_files import render_preview

        target = context.workspace / "outputs" / f"{_stem(path.stem, 'song')}_chords.png"
        try:
            # Rendered in scratch, delivered only where it replaces nothing different (deletion guard)
            made = await asyncio.to_thread(render_preview, target, lambda out: _diagram_png(songs, out, settings),
                                           scratch_dir(context))
            files.append(made)
            text += f"\nChord diagrams: {made}"
        except (OSError, ValueError) as exc:
            text += f"\n(No chord diagrams: {exc})"
    text += "\n(create_chord_sheet transposes it, moves the capo, writes ChordPro / text / a songbook PDF / diagrams)"
    return ToolResult(truncate(text, settings.agent.max_tool_output_chars), files=files)


async def _inspect_tab(path: Path, context: ToolContext, preview: bool) -> ToolResult:
    from engine.formats.musician_files.tabfile import describe_tab

    services: SettingsView = context.services
    settings = services.settings
    tab = await asyncio.to_thread(read_tab_file, path, settings)
    text = await asyncio.to_thread(describe_tab, tab, path.name)
    files: list[Path] = []
    if preview and tab.score.note_count:
        from engine.tools.media.notation import _roll

        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.user_files import render_preview

        target = context.workspace / "outputs" / f"{_stem(path.stem, 'tab')}_pianoroll.png"
        try:
            target = await asyncio.to_thread(render_preview, target, lambda out: _roll(tab.score, out, settings),
                                             scratch_dir(context))
            files.append(target)
            text += f"\nPiano roll: {target}"
        except (OSError, ValueError, MemoryError) as exc:
            text += f"\n(No piano roll: {exc})"
    text += "\n(convert_tablature converts it: MusicXML with TAB staff, MIDI, ASCII tab)"
    return ToolResult(truncate(text, settings.agent.max_tool_output_chars), files=files)


async def _inspect_daw(path: Path, context: ToolContext) -> ToolResult:
    from engine.formats.musician_files.daw import describe_project, read_project

    services: SettingsView = context.services
    settings = services.settings
    _check_size(path, settings)
    project = await asyncio.to_thread(read_project, path)
    text = describe_project(project, path.name)
    if project.format in ("Reaper", "LMMS", "Hydrogen"):
        text += "\n(create_daw_project writes Reaper / LMMS / Hydrogen projects from a JSON description)"
    return ToolResult(truncate(text, settings.agent.max_tool_output_chars))
