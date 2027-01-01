"""
The input schemas of the music, graphics, 3D, diagram, photo and instrument tools (create_midi, create_score,
convert_tablature, create_chord_sheet, create_daw_project, create_svg, convert_graphic, convert_photo,
create_3d_model, create_diagram, instrument) are their real contract under strict argument validation
(docs/TOOL_MODEL.md): the calls the tools accept pass, including the forms their run() reads (a score sent as JSON
text, format aliases, a bare list of 3D parts, a comma-separated formats text, diagram edges as lists), and calls they
cannot run are refused. The constants the schemas copy stay in step with the code that reads them.
"""

from __future__ import annotations

import json

import pytest

from engine.tools.framework.arguments import check_arguments
from engine.tools.media.diagrams import CreateDiagramTool
from engine.tools.media.graphics import ConvertGraphicTool, CreateSvgTool
from engine.tools.media.instruments import InstrumentTool
from engine.tools.media.midi import CreateMidiTool
from engine.tools.media.model3d import Create3DModelTool
from engine.tools.media.musician_files import ConvertTablatureTool, CreateChordSheetTool, CreateDawProjectTool
from engine.tools.media.notation import CreateScoreTool
from engine.tools.media.photos import ConvertPhotoTool

SCORE = {"title": "Ode", "tempo": 96, "time_signature": "4/4", "key": "C major",
         "patterns": {"beat": [{"pitch": "kick", "start": 0}, {"pitch": "snare", "start": 1}]},
         "tracks": [{"name": "Melody", "instrument": "piano", "sequence": "E4:1 E4:1 F4:1 G4:1 r:1 C4+E4:2"},
                    {"name": "Chords", "instrument": 0, "notes": [{"chord": "C", "octave": 3, "start": 0, "duration": 4},
                                                                {"pitch": ["C4", "E4", 67], "start": "4", "duration": "1/3"}]},
                    {"name": "Drums", "instrument": "drums", "channel": 10,
                     "notes": [{"pattern": "beat", "start": 0, "repeat": 4}]}],
         "length_s": 60}


def _check(tool, arguments):
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


ACCEPTED = [
    (CreateMidiTool, {"score": SCORE, "filename": "ode"}),
    (CreateMidiTool, {"score": json.dumps(SCORE), "wav": "false", "mp3": True}),      # the score as JSON text
    (CreateMidiTool, {"score": "not json"}),                     # run() reads the text and explains the problem
    (CreateMidiTool, {"score": {"tempo": [{"bpm": 90, "beat": 0}, {"bpm": 120, "bar": 5}], "time_signature": [3, 4],
                                "meter": "3/4", "tracks": [{"program": 40, "sequence": "A4:1"}]}}),
    (CreateScoreTool, {"score": {**SCORE, "composer": "Beethoven", "layout": "satb-2",
                                 "tracks": [{"name": "Soprano", "sequence": "C5:1 D5:1", "lyrics": "Al-le-lu-ia",
                                             "staff": "SA", "voice": 1, "clef": "treble",
                                             "chord_symbols": [[0, "C"], {"beat": 4, "chord": "F"}]},
                                            {"name": "Alto", "sequence": "A4:2", "lyrics": {"verses": ["Ah", "Oh"]},
                                             "chord_symbols": "C | G"}]},
                       "formats": ["musicxml", "ABC"], "layout": "SATB-4", "piano_reduction": True}),
    (CreateScoreTool, {"source": "song.mid", "quantize": "1/16", "tune": "2", "formats": "midi"}),
    (ConvertTablatureTool, {"tab": {"title": "Riff", "tempo": 100, "tracks": [
        {"name": "Guitar", "tuning": "drop d", "capo": 2, "notes": [{"start": 0, "duration": "1/2", "string": 6,
                                                                     "fret": 0},
                                                                    {"start": 1, "frets": [[1, 0], [2, 1]]}]},
        {"name": "Bass", "tuning": ["E1", "A1", "D2", "G2"], "notes": [{"start": 0, "string": 4, "fret": 3}]}]}}),
    (ConvertTablatureTool, {"source": "song.musicxml", "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"], "capo": 3,
                            "tracks": [1, "2"], "formats": ["musicxml", "tab"]}),
    (ConvertTablatureTool, {"text": "e|--0--|", "time_signature": "3/4", "tempo": "90"}),
    (CreateChordSheetTool, {"text": "[C]Hello [G]world", "key": "G", "capo": 2, "instrument": "Ukulele",
                            "formats": ["chordpro", "txt", "pdf", "png"]}),
    (CreateChordSheetTool, {"sources": "song.cho"}),
    (CreateDawProjectTool, {"format": "reaper", "project": {
        "title": "Demo", "tempo": 120, "markers": [{"name": "Verse", "beat": 0}],
        "tracks": [{"name": "Gtr", "volume_db": -6, "pan": -0.5, "clips": [{"file": "gtr.wav", "start": 0}],
                    "notes": [{"pitch": "C4", "start": 0, "duration": 1, "velocity": 90}, {"pitch": 64}]}]}}),
    (CreateDawProjectTool, {"format": "hydrogen", "project": json.dumps({
        "instruments": [{"name": "Kick", "sample": "kick.wav"}],
        "patterns": [{"name": "A", "hits": [{"instrument": "Kick", "beat": 0}, {"instrument": 0, "beat": 2}]}],
        "sequence": ["A", "A"]})}),
    (CreateSvgTool, {"drawing": {"width": 200, "height": "100", "background": "white",
                                 "gradients": [{"id": "g", "type": "radial", "stops": [[0, "#f00"], [1, "#00f"]]}],
                                 "shapes": [{"type": "rect", "x": 0, "y": 0, "width": 50, "height": 20,
                                             "fill": "url(#g)", "rotate": 10},
                                            {"type": "polygon", "points": [[0, 0], [10, 0], [5, 8]]},
                                            {"type": "TEXT", "x": 5, "y": 5, "text": "Hi\nthere", "anchor": "middle"},
                                            {"type": "group", "transform": "translate(5 5)",
                                             "shapes": [{"type": "circle", "cx": 1, "cy": 1, "r": 1}]}]},
                     "scale": "2", "filename": "logo"}),
    (CreateSvgTool, {"drawing": '{"shapes": [{"type": "line", "x1": 0, "y1": 0, "x2": 9, "y2": 9}]}'}),
    (CreateSvgTool, {"svg": "<svg xmlns='http://www.w3.org/2000/svg'/>", "background": "#fff"}),
    (ConvertGraphicTool, {"path": "a.png", "format": "JPG", "max_px": 0}),
    (ConvertGraphicTool, {"paths": ["a.png", "b.png"], "format": "gif", "fps": 12, "loop": 0}),
    (ConvertGraphicTool, {"colours": ["#ff0000", [0, 128, 255], {"name": "Sky", "color": "#87ceeb"}], "format": "gpl",
                          "names": ["Red", "Blue", "Sky"]}),
    (ConvertGraphicTool, {"path": "x.ico", "format": "ico", "sizes": [16, "32"], "engine": "builtin"}),
    (ConvertPhotoTool, {"path": "a.CR2", "format": "jpg", "develop": True, "max_px": "1024"}),
    (ConvertPhotoTool, {"path": "a.exr", "format": "exr", "exr_compression": "none"}),
    (Create3DModelTool, {"scene": {"name": "cube", "parts": [{"shape": "box", "size": [20, 20, 20]}]},
                         "formats": ["stl", "3mf"]}),
    (Create3DModelTool, {"scene": [{"shape": "sphere", "radius": 5, "position": [0, 0, 5], "color": "red"},
                                   {"type": "cylinder", "diameter": 4, "height": 10}],
                         "formats": "stl, blend"}),
    (Create3DModelTool, {"scene": {"parts": [{"shape": "Wall", "length": 100, "height": 60, "thickness": 3,
                                              "rotation": [0, 0, 90], "openings": [{"offset": 42, "width": 16,
                                                                                    "height": 35}]},
                                             {"shape": "roof", "size": 50, "style": "hip", "colour": [1, 0, 0]}]},
                         "formats": ["glb", "py"]}),
    (Create3DModelTool, {"scene": '{"parts": [{"shape": "box"}]}'}),
    (CreateDiagramTool, {"graph": {"kind": "flowchart", "direction": "LR",
                                   "nodes": ["a", {"id": "b", "label": "B", "shape": "diamond", "group": "g"}],
                                   "edges": [["a", "b", "yes"], {"from": "b", "to": "a", "style": "dashed",
                                                                  "head": "triangle"}],
                                   "groups": [{"id": "g", "label": "Group"}]},
                         "formats": ["mermaid", "mmd", "draw.io"], "direction": "td"}),
    (CreateDiagramTool, {"graph": {"kind": "sequence", "participants": ["A", "B"],
                                   "messages": [{"from": "A", "to": "B", "label": "hi"}, ["B", "A", "ok"]],
                                   "notes": [{"text": "n", "over": "A"}]}}),
    (CreateDiagramTool, {"text": "graph TD; a-->b", "formats": "dot, png", "page": 2}),
    (InstrumentTool, {"path": "piano.sf2"}),                     # action defaults to info
    (InstrumentTool, {"action": "audition", "path": "piano.sf2", "preset": 0, "bank": 128, "notes": "C4 E4 G4",
                      "seconds": 4, "velocity": 300, "engine": "fluidsynth"}),
    (InstrumentTool, {"action": "audition", "path": "kit.sfz", "notes": ["C4", 64]}),
]


@pytest.mark.parametrize("tool_class, arguments", ACCEPTED, ids=lambda value: getattr(value, "name", ""))
def test_calls_the_tools_accept_pass_the_strict_check(tool_class, arguments):
    check = _check(tool_class(), arguments)
    assert not check.violations, check.violations


REFUSED = [
    (CreateMidiTool, {"filename": "x"}, "score"),
    (CreateMidiTool, {"score": {"title": "no tracks"}}, "tracks"),
    (ConvertGraphicTool, {"path": "a.png", "format": "bmp"}, "format"),
    (ConvertGraphicTool, {"path": "a.png"}, "format"),
    (ConvertPhotoTool, {"format": "png"}, "path"),
    (Create3DModelTool, {"scene": {"parts": [{"shape": "pyramid"}]}}, "shape"),
    (CreateDawProjectTool, {"project": {"tracks": []}}, "format"),
    (InstrumentTool, {"action": "play", "path": "a.sf2"}, "action"),
    (CreateChordSheetTool, {"text": "[C]x", "instrument": "harp"}, "instrument"),
]


# Values run() clamps, defaults or ignores: the schema leaves them to the code.
LEFT_TO_THE_CODE = [
    (CreateDiagramTool, {"text": "graph TD; a-->b", "direction": "up"}),         # normal_direction: TB
    (CreateScoreTool, {"source": "song.mid", "tune": 0, "layout": "closed"}),     # tune 0 -> 1; choir.py alias
    (ConvertGraphicTool, {"path": "a.png", "format": "png", "frame": 0, "engine": "other"}),
    (CreateSvgTool, {"drawing": {"shapes": [{"type": "rect"}]}, "scale": 0}),
    (ConvertPhotoTool, {"path": "a.png", "format": "exr", "exr_compression": "piz"}),
    (InstrumentTool, {"action": "audition", "path": "a.sf2", "engine": "timidity"}),
]


@pytest.mark.parametrize("tool_class, arguments", LEFT_TO_THE_CODE, ids=lambda value: getattr(value, "name", ""))
def test_values_the_code_clamps_or_defaults_pass(tool_class, arguments):
    assert not _check(tool_class(), arguments).violations


@pytest.mark.parametrize("tool_class, arguments, field", REFUSED, ids=lambda value: getattr(value, "name", ""))
def test_calls_the_tools_cannot_run_are_refused(tool_class, arguments, field):
    check = _check(tool_class(), arguments)
    assert check.violations and field in " ".join(check.violations), check.violations


def test_the_schema_constants_follow_the_code_that_reads_them():
    from engine.formats.diagrams.formats import FORMAT_ALIASES as DIAGRAM_ALIASES
    from engine.formats.diagrams.formats import OUTPUT_FORMATS as DIAGRAM_FORMATS
    from engine.formats.mesh3d.scene import SHAPES
    from engine.formats.musician_files.chords import TUNINGS
    from engine.tools.media import diagrams, graphics_schemas, model3d_schemas, musician_files_schemas

    assert musician_files_schemas.CHORD_INSTRUMENTS == tuple(TUNINGS)
    assert set(diagrams.FORMAT_ALIASES) == set(DIAGRAM_ALIASES) and set(diagrams.OUTPUT_FORMATS) == set(DIAGRAM_FORMATS)
    assert model3d_schemas.SHAPES == SHAPES
    formats = graphics_schemas.OUTPUT_FORMATS
    assert len(formats) == len(set(formats)) and set(graphics_schemas.FORMAT_ALIASES.values()) <= set(formats)


@pytest.mark.parametrize("tool_class", [CreateMidiTool, CreateScoreTool, ConvertTablatureTool, CreateChordSheetTool,
                                        CreateDawProjectTool, CreateSvgTool, ConvertGraphicTool, ConvertPhotoTool,
                                        Create3DModelTool, CreateDiagramTool, InstrumentTool])
def test_they_write_new_files_offline(tool_class):
    hints = tool_class().definition().annotations
    assert hints.destructive_hint is False and hints.open_world_hint is False and hints.read_only_hint is False
