"""
Chord sheets, tablatures and DAW projects (engine/formats/musician_files): the tools and the reading used by inspect_file,
summarize_document and the uploads' description (inspect_music_file, short_description).

create_chord_sheet: a ChordPro song (a file, several files for a songbook, or text: ChordPro or a plain
"chords over lyrics" sheet) -> transposed (semitones, or to a key the song should sound in), capo moved keeping the
sound, written as ChordPro, plain text, a songbook PDF (LuaLaTeX through the document machinery, sandboxed like
create_document; a Pillow PDF when LuaLaTeX is missing or fails) and a PNG of the chord diagrams (guitar, ukulele...).

convert_tablature: a tablature (Guitar Pro 3/4/5, 6 .gpx, 7+ .gp, ASCII tab file or text, the JSON
tablature) or any score / MIDI file (frets assigned on a tuning) -> MusicXML with a TAB staff (standard + TAB
staves, or TAB only: musicfiles.tab_staff), MIDI (engine/formats/notation's conversion, repeats unrolled), ASCII tab text,
a piano-roll PNG. Guitar Pro is read, never written (the binary .gp5 cannot be validated without Guitar Pro itself:
MusicXML with tablature opens in Guitar Pro, MuseScore, TuxGuitar).

create_daw_project: a JSON description (tempo, time signature, tracks with audio clips / MIDI notes /
drum hits, markers) -> a Reaper .rpp, an LMMS .mmp or a Hydrogen .h2song, read back by CarlEgid's own reader and
compared with the description before it is reported.

Every output goes into the chat's outputs folder and never overwrites an earlier file. The tools are NOT core tools:
engine/agents/tool_choice/tool_selector/ offers them only when the request names their formats (several languages), never
through the semantic extras, so the prompt of unrelated turns stays byte-identical.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, convert_tablature, create_chord_sheet, create_daw_project, previews. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
import asyncio
import shutil
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_stem   # free_stem: <stem>, or <stem>_2..., never overwriting
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.musician_files_schemas import (CHORD_FORMATS, CHORD_SHEET_DESCRIPTION, CHORD_SHEET_SCHEMA,
                                                       DAW_DESCRIPTION, DAW_OPERATIONS, DAW_SCHEMA, TAB_FORMATS,
                                                       TABLATURE_DESCRIPTION, TABLATURE_SCHEMA)

from engine.tools.media.musician_files.common import (
    WRITES_NEW_FILES,
    _check_size,
    _stem,
    musicfiles_settings,
    read_chordpro_file,
    read_tab_file,
)
from engine.tools.media.musician_files.convert_tablature import (
    ConvertTablatureTool,
    _formats,
)
from engine.tools.media.musician_files.create_chord_sheet import (
    CreateChordSheetTool,
)
from engine.tools.media.musician_files.create_daw_project import (
    CreateDawProjectTool,
)
from engine.tools.media.musician_files.previews import (
    _diagram_png,
    _inspect_chordpro,
    _inspect_daw,
    _inspect_tab,
    inspect_music_file,
    short_description,
)
