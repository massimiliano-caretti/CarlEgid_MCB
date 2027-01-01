"""
The evidence beyond the record (engine/agents/runs/diagnosis/evidence.py): the log's clock-only lines dated across
midnight, the turn's window, the declared work files (only inside the chat's folder, only of that turn), excerpts.
"""

from __future__ import annotations

import json
import os
import time
from datetime import date, datetime
from types import SimpleNamespace

from engine.agents.runs.diagnosis.evidence import (
    dated_lines, excerpt, file_facts, flatten, log_lines, window, work_files,
)


def test_log_lines_are_dated_back_across_midnight():
    text = ("23:59:58 | INFO    | a | [c=abc] one\n00:00:03 | WARNING | b | [c=abc] two\n"
            "  continuation\n00:00:04 | ERROR   | c | [c=abc] three")
    lines = dated_lines(text, date(2026, 12, 18))
    days = [datetime.fromtimestamp(moment).day for moment, _, _ in lines]
    assert days == [17, 18, 18] and lines[1][2].endswith("two / continuation") and lines[2][1] == "ERROR"


def test_the_window_never_reaches_the_next_turn():
    assert window(None, None, None) is None
    assert window(100.0, 160.0, None) == (98.0, 190.0)
    assert window(100.0, 160.0, 170.0) == (98.0, 170.0)


def test_only_the_chats_notable_lines_in_the_window(tmp_path):
    base = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp() - 86400
    clock = time.strftime("%H:%M:%S", time.localtime(base))
    later = time.strftime("%H:%M:%S", time.localtime(base + 5))
    log = tmp_path / "engine.log"
    log.write_text(f"{clock} | INFO    | x | [t=1 c=abcdefgh] Frame 3 rendered\n"
                   f"{clock} | INFO    | x | [t=1 c=abcdefgh] Quality LOWERED to finish in time\n"
                   f"{clock} | WARNING | x | [t=2 c=zzzzzzzz] Not loaded: someone else's\n"
                   f"{later} | ERROR   | x | [t=1 c=abcdefgh] Render failed\n", encoding="utf-8")
    os.utime(log, (base + 5, base + 5))
    found = log_lines(log, "abcdefgh-rest-of-the-id", (base - 2, base + 30))
    assert found == [f"{clock} INFO x: Quality LOWERED to finish in time", f"{later} ERROR x: Render failed"]
    assert log_lines(log, "abcdefgh", (base + 100, base + 200)) == [] and log_lines(None, "a", (0, 1)) == []


def test_work_files_of_the_turn_inside_the_chats_folder_only(tmp_path):
    workspace, outside = tmp_path / "ws", tmp_path / "secret"
    (workspace / "scene3d" / "job").mkdir(parents=True)
    outside.mkdir()
    (outside / "plan.json").write_text('{"token": "x"}')
    plan = workspace / "scene3d" / "job" / "plan.json"
    plan.write_text(json.dumps({"camera": {"distance": 88}}))
    os.utime(plan, (1000, 1000))
    (workspace / "scene3d" / "link").symlink_to(outside)
    os.utime(outside / "plan.json", (1000, 1000))
    tool = SimpleNamespace(diagnostic_files=("scene3d/*/plan.json", "/etc/*.conf", "../*"))
    found = work_files(workspace, ["create_3d_scene", "create_3d_scene"], {"create_3d_scene": tool}.get, (990, 1010))
    assert [item["path"] for item in found] == [plan] and found[0]["text"] == "camera.distance=88"
    assert work_files(workspace, ["create_3d_scene"], {"create_3d_scene": tool}.get, (2000, 3000)) == []
    assert work_files(workspace, ["read_file"], {"read_file": SimpleNamespace()}.get, (990, 1010)) == []


def test_excerpts_put_the_diagnostic_keys_first_and_label_list_items(tmp_path):
    data = {"notes": "x" * 50, **{f"k{i}": i for i in range(300)},
            "steps": [{"kit": "camera", "params": {"distance": 88}}, {"kit": "sky", "params": {"path": "~/a.hdr"}}]}
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(data))
    text = excerpt(path, limit=200)
    assert "steps[camera].params.distance=88" in text and "steps[sky].params.path=~/a.hdr" in text
    assert text.endswith("more values)") and len(text) < 260
    assert flatten({"a": [1, 2], "b": [{"x": 1}]}) == ["a=[1, 2]", "b[0].x=1"]
    (tmp_path / "log.txt").write_text("plain text " * 300)
    assert len(excerpt(tmp_path / "log.txt", limit=100)) == 100


def test_file_facts_size_length_and_a_missing_file(tmp_path):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"0" * 10)
    facts = file_facts([{"name": "a.mp4", "path": str(video), "kind": "video"},
                        {"name": "gone.png", "path": str(tmp_path / "gone.png"), "kind": "image"}],
                       measure=lambda path: 12.5)
    assert facts[0] == {"name": "a.mp4", "kind": "video", "size": 10, "seconds": 12.5, "exists": True}
    assert facts[1]["exists"] is False and facts[1]["seconds"] is None
