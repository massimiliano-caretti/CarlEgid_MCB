"""
The film tools' schemas are the real contract (strict argument validation): the calls the tools accept (the ones of
test_film_agent.py and the shapes small models send) pass, a call missing what its action needs is refused with that
action's shape, and every operation of the catalogue is an action the tool handles.
"""

from __future__ import annotations

import pytest

from engine.domains.arts.film.tools import (
    MEDIA_ACTIONS, PAPERWORK_ACTIONS, PROCESS_ACTIONS, TIMELINE_ACTIONS, FilmMediaTool, FilmPaperworkTool,
    FilmProcessTool, FilmScreenplayTool, FilmTimecodeTool, FilmTimelineTool,
)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs

TOOLS = (FilmTimecodeTool, FilmScreenplayTool, FilmPaperworkTool, FilmMediaTool, FilmTimelineTool, FilmProcessTool)


def _check(tool_class, arguments: dict):
    return tool_argument_check(tool_class(), arguments, True)


@pytest.mark.parametrize("tool_class", TOOLS)
def test_flat_catalogue_matches_the_actions(tool_class):
    tool = tool_class()
    definition = tool.definition()
    actions = definition.input_schema["properties"]["action"]["enum"]
    assert tool.operation_key == "action" and list(operation_specs(tool)) == actions
    assert "args" not in definition.input_schema["properties"]                    # flat: no args object
    assert definition.annotations.open_world_hint is False
    expected = {"film_media": MEDIA_ACTIONS, "film_paperwork": PAPERWORK_ACTIONS, "film_process": PROCESS_ACTIONS,
                "film_timeline": TIMELINE_ACTIONS}.get(tool.name)
    if expected:
        assert tuple(actions) == expected


@pytest.mark.parametrize("tool_class, arguments", [
    (FilmTimecodeTool, {"action": "convert", "fps": "29.97", "values": ["1800f"], "drop_frame": True}),
    (FilmTimecodeTool, {"values": ["00:01:30:12"]}),                                  # action and fps defaulted
    (FilmTimecodeTool, {"action": "convert_rate", "fps": "25", "values": ["01:00:00:00"], "to_fps": "24"}),
    (FilmScreenplayTool, {"action": "outline", "path": "cena.fountain"}),
    (FilmScreenplayTool, {"action": "scene", "path": "cena.fountain", "scene": "1"}),
    (FilmMediaTool, {"action": "probe", "path": "a.mp4"}),
    (FilmMediaTool, {"action": "loudness", "path": "a.mp4", "target_lufs": -23}),
    (FilmMediaTool, {"action": "frame_stats", "path": "a.mp4", "time_s": 3.0}),
    (FilmMediaTool, {"action": "beats", "music": "song.wav", "cuts": [1.2, 3.4], "every_beats": 4}),
    (FilmPaperworkTool, {"action": "convert_script", "path": "cena.fdx"}),
    (FilmPaperworkTool, {"action": "call_sheet", "path": "cena.fountain", "info": {"crew_call": "07:00"}}),
    (FilmPaperworkTool, {"action": "storyboard", "frames": [{"caption": "Anna enters", "shot": "1A"}]}),
    (FilmPaperworkTool, {"action": "budget", "lines": [{"category": "crew", "item": "sound", "quantity": 1,
                                                        "units": 3, "rate": 250}]}),
    (FilmPaperworkTool, {"action": "schedule", "text": "INT. KITCHEN - NIGHT", "start_date": "2026-11-02",
                         "work_days": [0, 1, 2, 3, 4, 5]}),
    (FilmTimelineTool, {"action": "export", "fps": "25", "width": 640, "height": 360,
                        "clips": [{"source": "a.mov", "in": 0, "out": "2s"}], "formats": ["edl", "aaf"]}),
    (FilmTimelineTool, {"action": "render", "engine": "melt", "fps": "25",
                        "clips": [{"source": "a.mov", "in": 0, "out": "2s"}]}),
    (FilmTimelineTool, {"action": "inspect", "path": "cut.edl", "fps": "25"}),
    (FilmTimelineTool, {"action": "rough_cut", "script": "cena.fountain", "formats": ["otio"],
                        "takes": [{"media": "a.mp4", "transcript": "a.srt", "label": "1-1", "circled": True}]}),
    (FilmProcessTool, {"action": "dcp", "path": "a.mov"}),
    (FilmProcessTool, {"action": "grade_lut", "path": "a.mp4", "warmth": 0.5}),
    (FilmProcessTool, {"action": "convert_lut", "lut": "grade.cube"}),
    (FilmProcessTool, {"action": "deliver", "path": "a.mp4", "preset": "vertical_9x16", "reframe": "face"}),
    (FilmProcessTool, {"action": "titles", "path": "a.mp4", "text": "La Cena", "start_s": 0, "end_s": 1.5}),
    (FilmProcessTool, {"action": "duck_music", "path": "a.mp4", "music": "m.mp4"}),
    (FilmProcessTool, {"action": "proxy", "paths": ["a.mp4", "b.mp4"], "kind": "prores_proxy"}),
])
def test_calls_the_tools_accept_pass(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert check.violations == [], check.violations


def test_model_shapes_are_normalised():
    check = _check(FilmTimecodeTool, {"action": "Convert", "fps": 25, "values": "00:01:00:00"})
    assert check.violations == [] and check.arguments == {"action": "convert", "fps": "25", "values": ["00:01:00:00"]}
    scene = _check(FilmScreenplayTool, {"action": "scene", "text": "INT. A - DAY", "scene": 3})
    assert scene.violations == [] and scene.arguments["scene"] == "3"
    shots = _check(FilmPaperworkTool, {"action": "shot_list", "shots": [{"scene": 1, "size": "CU",
                                                                         "duration_s": "1:30", "lens_mm": 50}]})
    assert shots.violations == [] and shots.arguments["shots"][0]["scene"] == "1"
    takes = _check(FilmPaperworkTool, {"action": "take_log", "fps": 25, "takes": [
        {"scene": 1, "shot": "A", "take": 2, "tc_in": "01:00:00:00", "tc_out": 12.5, "circled": True}]})
    assert takes.violations == [] and takes.arguments["takes"][0]["take"] == "2"


@pytest.mark.parametrize("tool_class, arguments, missing", [
    (FilmTimecodeTool, {"action": "convert", "fps": "25"}, "values"),
    (FilmScreenplayTool, {"action": "scene", "path": "cena.fountain"}, "scene"),
    (FilmMediaTool, {"action": "sync", "path": "a.wav"}, "others"),
    (FilmPaperworkTool, {"action": "budget"}, "lines"),
    (FilmTimelineTool, {"action": "rough_cut", "takes": [{"transcript": "a.srt"}]}, "script"),
    (FilmTimelineTool, {"action": "export", "clips": [{"in": 0, "out": 1}]}, "clips[0].source"),
    (FilmProcessTool, {"action": "chroma_key", "path": "a.mp4"}, "background"),
])
def test_what_an_action_needs_is_required(tool_class, arguments, missing):
    check = _check(tool_class, arguments)
    assert any(f"`{missing}`" in line for line in check.violations), check.violations
    assert check.expected.startswith(f"arguments of action={arguments['action']!r}")


@pytest.mark.parametrize("tool_class, arguments", [
    (FilmProcessTool, {"action": "slow_motion", "path": "a.mp4", "speed": 2}),          # the code refuses >= 1
    (FilmProcessTool, {"action": "grade_lut", "contrast": 5}),                          # the code refuses > 3
    (FilmProcessTool, {"action": "proxy", "path": "a.mp4", "kind": "h265_4k"}),         # not a proxy kind
    (FilmTimelineTool, {"action": "export", "clips": [{"source": "a"}], "formats": ["mp4"]}),
    (FilmProcessTool, {"action": "grade_lut", "exposure_stops": -6}),                 # the code refuses outside -4..4
    (FilmProcessTool, {"action": "titles", "path": "a.mp4", "text": "x", "end_s": -1}),  # never shown
    (FilmProcessTool, {"action": "titles", "path": "a.mp4", "text": "x", "font_size": -5}),
    (FilmTimelineTool, {"action": "rough_cut", "script": "s", "takes": [{"transcript": "t"}], "threshold": -0.5}),
    (FilmTimelineTool, {"action": "rough_cut", "script": "s", "takes": [{"transcript": "t"}], "threshold": 1.5}),
    (FilmTimelineTool, {"action": "rough_cut", "script": "s", "takes": [{"transcript": "t"}], "pre_roll_s": -1}),
    (FilmTimelineTool, {"action": "export", "clips": [{"source": "a"}], "width": -640, "height": 360}),
    (FilmMediaTool, {"action": "sync", "path": "a", "others": ["b"], "max_offset_s": -5}),
    (FilmMediaTool, {"action": "cuts", "path": "a", "threshold": -3}),
    (FilmTimecodeTool, {"action": "convert", "values": []}),                          # the code needs a time
])
def test_values_the_code_refuses_are_refused_up_front(tool_class, arguments):
    assert _check(tool_class, arguments).violations


@pytest.mark.parametrize("tool_class, arguments", [
    # values the code clamps, replaces with its fallback (0 -> the value used when omitted) or ignores
    (FilmPaperworkTool, {"action": "storyboard", "frames": [{}], "columns": 6, "rows": 0}),
    (FilmPaperworkTool, {"action": "schedule", "text": "x", "max_pages_per_day": 0, "work_days": [0, 9, -1]}),
    (FilmPaperworkTool, {"action": "call_sheet", "day": 0, "info": {"day": 0}}),
    (FilmMediaTool, {"action": "beats", "music": "m", "beats_per_bar": 0, "every_beats": -2}),
    (FilmMediaTool, {"action": "cuts", "path": "a", "threshold": 0}),
    (FilmMediaTool, {"action": "sync", "path": "a", "others": ["b"], "max_offset_s": 0}),
    (FilmMediaTool, {"action": "frame_stats", "path": "a", "time_s": -1}),
    (FilmProcessTool, {"action": "match_colour", "path": "a", "reference": "b", "time_s": -1,
                       "reference_time_s": -2}),
    (FilmProcessTool, {"action": "grade_lut", "contrast": 0}),
    (FilmProcessTool, {"action": "slow_motion", "path": "a", "speed": 0}),
    (FilmProcessTool, {"action": "titles", "path": "a", "text": "x", "start_s": -1}),
    (FilmProcessTool, {"action": "duck_music", "path": "a", "music": "m", "duck_db": 0}),
    (FilmTimelineTool, {"action": "export", "clips": [{"source": "a"}], "width": 0, "height": 0}),
    (FilmTimelineTool, {"action": "rough_cut", "script": "s", "takes": [{"transcript": "t"}], "threshold": 0}),
])
def test_values_the_code_clamps_or_defaults_pass(tool_class, arguments):
    assert _check(tool_class, arguments).violations == []
