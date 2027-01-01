"""A data file converted to another format keeps its entries (engine/coding/verification/converted_data.py)."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from engine.coding.verification import converted_data, final_gate
from engine.coding.workspace.command_snapshot import take_file_snapshot, take_snapshot
from tests.unit.coding.verification.test_final_gate import make_loop

INI = "[weather]\napi_url = https://example.invalid\ntimeout_s = 8\ncities = Torino, Milano\ncache_enabled = yes\n"
GOOD = '[weather]\napi_url = "https://example.invalid"\ntimeout_s = 8\ncities = ["Torino", "Milano"]\ncache_enabled = true\n'
FLAT = GOOD.replace("[weather]\n", "")
REQUEST = "Convert settings.ini to settings.toml with the same values and delete settings.ini"


@pytest.mark.parametrize("target, kind, missing", [
    (GOOD, "toml", []),
    (FLAT, "toml", ["[weather]"]),                                              # the recorded false "done"
    (GOOD.replace("timeout_s = 8\n", ""), "toml", ["weather.timeout_s"]),
    ('{"weather": {"apiUrl": 1, "timeoutS": 8, "cities": [], "cacheEnabled": true}}', "json", []),      # renamed in style
    ("WEATHER_API_URL=1\nWEATHER_TIMEOUT_S=8\nWEATHER_CITIES=x\nWEATHER_CACHE_ENABLED=1\n", "env", []),
    ("API_URL=1\nTIMEOUT_S=8\nCITIES=x\nCACHE_ENABLED=1\n", "env", []),                  # a format without sections
    ("[http.weather]\napi_url = 1\ntimeout_s = 8\n[places]\ncities = []\n[cache]\ncache_enabled = true\n", "toml", []),
    ("[tool.other]\nname = 'x'\n", "toml", []),                                 # another kind of file: nothing said
    ("not = [valid", "toml", []),
    ("", "toml", []),
])
def test_what_is_lost(target, kind, missing):
    assert converted_data.lost(INI, "ini", target, kind) == missing


def test_an_entry_the_request_names_may_go_and_lists_of_records_compare_their_fields():
    short = GOOD.replace("cache_enabled = true\n", "")
    assert converted_data.lost(INI, "ini", short, "toml", "to TOML, and drop cache_enabled") == []
    rows = '[{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]'
    assert converted_data.lost(rows, "json", "- {id: 1, name: a}\n- {id: 2, name: b}\n", "yaml") == []
    assert converted_data.lost(rows, "json", "- {id: 1}\n- {id: 2}\n", "yaml") == ["name"]


def test_values_with_a_percent_sign_and_defaults_are_read():
    source = "[DEFAULT]\nlevel = %(x)s 50%\n[log]\nfile = a\n"
    assert converted_data.lost(source, "ini", 'level = "50%"\n[log]\nfile = "a"\n', "toml") == []


def project(tmp_path, git):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "settings.ini").write_text(INI)
    if git:
        for command in (["init", "-q"], ["add", "."],
                        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", *command], cwd=root, check=True)
    return root


@pytest.mark.parametrize("git", [True, False])
def test_the_gate_reads_a_source_that_a_command_deleted(tmp_path, git):
    root = project(tmp_path, git)
    if git:
        snapshot = take_snapshot(root, "chat", "1-t", token="t")
    else:
        snapshot = take_file_snapshot(root, tmp_path / "copies", "chat", "1-t")
    (root / "settings.ini").unlink()                                       # run_shell: rm settings.ini
    target = root / "settings.toml"
    target.write_text(FLAT)
    loop = make_loop(root, REQUEST, changes=[(target, None)])
    store = loop._services.checkpoints
    store.snapshots, store.turn_token = lambda _chat: [{**snapshot, "token": "t"}], lambda _chat: "t"
    lines, _advice = final_gate.review(loop)
    assert [line for line in lines if "settings.toml" in line and "[weather]" in line and "settings.ini" in line], lines
    target.write_text(GOOD)
    assert not [line for line in final_gate.review(loop)[0] if "every entry" in line]


def test_a_source_left_in_place_or_deleted_with_a_tool_is_read_and_unrelated_files_are_not(tmp_path):
    root = project(tmp_path, False)
    target = root / "settings.toml"
    target.write_text(FLAT)
    assert converted_data.findings(root, [(target, None)])
    (root / "settings.ini").unlink()
    assert converted_data.findings(root, [(target, None), (root / "settings.ini", INI)])
    assert converted_data.findings(root, [(target, None)]) == []           # nothing to compare with
    assert converted_data.findings(root, [(target, "old = 1\n"), (root / "settings.ini", INI)]) == []     # was there before
    other = root / "pyproject.toml"
    other.write_text("[project]\nname = 'x'\n")
    assert converted_data.findings(root, [(other, None), (root / "settings.ini", INI)]) == []


def test_no_data_file_created_reads_no_snapshot(tmp_path):
    def never(_chat):
        raise AssertionError("snapshot read")
    loop = SimpleNamespace(_ctx=SimpleNamespace(conversation_id="c"),
                           _services=SimpleNamespace(checkpoints=SimpleNamespace(snapshots=never, turn_token=never)))
    assert converted_data.of_turn(loop, tmp_path, [(tmp_path / "a.py", None), (tmp_path / "b.toml", "x=1")], "") == []
    assert converted_data.of_turn(loop, tmp_path, [(tmp_path / "b.toml", None)], "") == []     # a failure is no finding
