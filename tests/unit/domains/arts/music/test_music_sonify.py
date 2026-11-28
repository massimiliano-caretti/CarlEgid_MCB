"""
Data sonification (engine/domains/arts/music/sonify.py and music_create action=sonify): real data points become
notes by a stated parameter mapping, deterministically; generate_music says it uses no data.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from tests.unit.domains.arts.music.test_music_agent import _context, _run

BANDS = [(1050.0, 1.0, 15.0), (1716.0, 0.8, 12.0), (2920.0, 0.5, 20.0), (3300.0, 0.3, 60.0)]


def _absorbance() -> tuple[np.ndarray, np.ndarray]:
    """A synthetic mid-infrared absorbance spectrum: four Gaussian bands on a flat baseline."""
    x = np.arange(400.0, 4000.0 + 1, 2.0)
    y = 0.02 + sum(h * np.exp(-0.5 * ((x - c) / w) ** 2) for c, h, w in BANDS)
    return x, y


def _series(x, y):
    from engine.domains.arts.music.sonify import series_from_values

    return series_from_values(list(y), list(x))


def test_a_synthetic_spectrum_gives_deterministic_notes():
    from engine.domains.arts.music.sonify import sonify

    score, report = sonify(_series(*_absorbance()), "C major", 48, 84)
    rows = report["notes"]
    assert [row["x"] for row in rows] == [1050.0, 1716.0, 2920.0, 3300.0]          # every note is a data peak
    assert [row["note"] for row in rows] == ["G3", "D4", "D5", "F5"]                 # x -> pitch on C3-C6, C major
    assert [row["velocity"] for row in rows] == [127, 110, 84, 66]                   # intensity -> velocity
    assert [row["beats"] for row in rows] == [2.0, 1.75, 1.25, 1.0]                  # intensity -> length
    assert [row["beat"] for row in rows] == [0.0, 2.0, 3.75, 5.0]
    notes = score["tracks"][0]["notes"]
    assert [n["pitch"] for n in notes] == [row["midi"] for row in rows] == [55, 62, 74, 77]
    assert "Sonification Handbook" in report["method"] and report["data"]["bands"] == "up"
    assert "C major from C3 to C6" in report["mapping"]["x -> pitch"]
    again, _report = sonify(_series(*_absorbance()), "C major", 48, 84)
    assert again == score                                                             # deterministic


def test_transmittance_dips_are_recognised_and_give_the_same_notes():
    from engine.domains.arts.music.sonify import sonify

    x, y = _absorbance()
    _score, report = sonify(_series(x, 100 * 10 ** (-y)), "C major", 48, 84)
    assert [row["note"] for row in report["notes"]] == ["G3", "D4", "D5", "F5"]
    assert report["data"]["bands"].startswith("down")
    _score, up = sonify(_series(x, 100 * 10 ** (-y)), "C major", 48, 84, bands="up")
    assert [row["note"] for row in up["notes"]] != ["G3", "D4", "D5", "F5"]           # the maxima between the bands


def test_mapping_parameters_key_range_count_reverse_and_band_list():
    from engine.domains.arts.music.sonify import scale_pitches, sonify

    series = _series(*_absorbance())
    _score, two = sonify(series, "C major", 48, 84, count=2)
    assert [row["x"] for row in two["notes"]] == [1050.0, 1716.0]                     # the two most prominent
    _score, back = sonify(series, "C major", 48, 84, reverse=True)
    assert [row["x"] for row in back["notes"]] == [3300.0, 2920.0, 1716.0, 1050.0]
    _score, penta = sonify(series, "A minor pentatonic", 57, 81)
    pitches, label = scale_pitches("A minor pentatonic", 57, 81)
    assert label == "A minor pentatonic" and all(row["midi"] in pitches for row in penta["notes"])
    assert penta["notes"][0]["midi"] >= 57 and penta["notes"][-1]["midi"] <= 81
    from engine.domains.arts.music.sonify import series_from_values

    listed = series_from_values([0.2, 1.0, 0.6], [3300, 1715, 1050])
    _score, bands = sonify(listed, "C major", 48, 84, count=0)
    assert [row["x"] for row in bands["notes"]] == [1050.0, 1715.0, 3300.0]           # x order
    assert [row["note"] for row in bands["notes"]] == ["C3", "B3", "C6"]          # 1715: 30 % of the x range
    assert [row["velocity"] for row in bands["notes"]] == [84, 127, 40]             # the value scaled to its range
    assert "band list" in bands["mapping"]["selection"]


@pytest.mark.parametrize("kwargs, message", [
    ({"key": "H major"}, "not a key"),
    ({"key": "C major", "low": 60, "high": 61}, "fewer than two notes"),
    ({"bands": "sideways"}, "bands must be"),
])
def test_bad_parameters_are_explained(kwargs, message):
    from engine.domains.arts.music import MusicError
    from engine.domains.arts.music.sonify import sonify

    with pytest.raises(MusicError, match=message):
        sonify(_series(*_absorbance()), **kwargs)
    with pytest.raises(MusicError, match="no peak"):
        sonify(_series([1, 2, 3, 4], [1.0, 2.0, 3.0, 4.0]))                          # a ramp has no peak


def test_music_create_sonify_writes_midi_from_a_spectrum_file(services, tmp_path):
    from engine.domains.arts.music.tools import MusicCreateTool

    services.settings.midi.render_wav = False
    x, y = _absorbance()
    spectrum = tmp_path / "sample_ftir.csv"
    spectrum.write_text("wavenumber,absorbance\n" + "\n".join(f"{a:g},{b:.6f}" for a, b in zip(x[::-1], y[::-1])),
                        encoding="utf-8")
    context, _events = _context(services)
    result = _run(MusicCreateTool(), {"action": "sonify", "path": str(spectrum), "instrument": "cello"}, context)
    assert result.ok, result.output
    data = json.loads(result.output)
    assert [row["note"] for row in data["notes"]] == ["G3", "D4", "D5", "F5"]
    assert "cm-1" in data["mapping"]["x -> pitch"] and data["mapping"]["instrument"] == "cello"
    assert [f.suffix for f in result.files] == [".mid"] and result.files[0].stat().st_size > 0
    assert data["score"]["tracks"][0]["instrument"] == "cello" and "create_midi" in data["next"]
    inline = _run(MusicCreateTool(), {"action": "sonify", "values": [0.2, 1.0, 0.6], "peaks": 0}, context)
    assert inline.ok and [r["note"] for r in json.loads(inline.output)["notes"]] == ["C3", "F4", "C6"]
    missing = _run(MusicCreateTool(), {"action": "sonify"}, context)
    assert not missing.ok and "values" in missing.output


def test_sonify_calls_validate_against_the_catalogue():
    from engine.domains.arts.music.tools import MusicCreateTool
    from engine.tools.framework.arguments import tool_argument_check
    from engine.tools.framework.operations import operation_help

    tool = MusicCreateTool()
    good = tool_argument_check(tool, {"action": "sonify", "path": "ftir.csv", "peaks": 10, "bands": "down",
                                      "key": "A minor pentatonic", "voice_range": "C3-C6", "reverse": True}, True)
    assert good.violations == [], good.violations
    assert tool_argument_check(tool, {"action": "sonify", "values": [1, 2], "peaks": 100}, True).violations
    assert tool_argument_check(tool, {"action": "sonify", "values": [1, 2], "bands": "left"}, True).violations
    assert "Sonification" in operation_help(tool) or "sonification" in operation_help(tool)
    assert "REAL data" in tool.description


def test_generate_music_says_it_is_text_to_music_without_data():
    from engine.tools.media.generation import GenerateMusicTool

    description = GenerateMusicTool().description
    assert "Text-to-music" in description and "NO data" in description and "sonify" in description


def test_the_playbook_routes_sonification_to_the_data_tool():
    from engine.domains.framework import registry

    agent = registry.get("music")
    playbook = Path(agent.playbook).read_text(encoding="utf-8") if isinstance(agent.playbook, Path) else agent.playbook
    assert "music_create action=sonify" in playbook and "Sonification Handbook" in playbook
    assert "uses NO data" in playbook
    assert "web_search" in agent.tools and "music_create" in {factory.name for factory in agent.agent_tools}
