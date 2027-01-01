"""
scripts/bench/decode_diet.py (CODE-SPEED, docs/research/2026-12-22-decode-diet.md) on a fake recorded run:

  - every call's generated tokens are split over its kinds and add up to its eval_count; the seconds to its eval time
  - an edit is split into needed and re-sent with the engine's own measure (decode_diet.edit_cost)
  - thinking is grouped by the reason of the `think` event before the call; a call stopped by the thinking budget is
    counted at the task's median speed
  - OpenHands' proxy rows map file_editor / terminal onto the same kinds
  - the replay: the tip saves every re-sent edit, the note only the edits after the first one worth a note
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
dd = importlib.import_module("decode_diet")

BIG = "".join(f"value_{n} = {n}\n" for n in range(60))


def _edit(line: int) -> dict:
    lines = BIG.splitlines(True)
    lines[line] = f"value_{line} = 'changed'\n"
    return {"name": "edit_file", "arguments": {"path": "pkg/mod.py", "old_text": BIG, "new_text": "".join(lines)}}


def _call(n: int, tokens: int, seconds: float, tools: list[dict], content: int = 0, thinking: int = 0) -> dict:
    return {"type": "call", "kind": "step", "call": n, "think": bool(thinking), "thinking_chars": thinking,
            "content_chars": content, "eval_count": tokens, "tool_calls": tools,
            "durations_ns": {"eval_duration": int(seconds * 1e9)}}


def _run(tmp_path):
    traces = tmp_path / "run" / "v2" / "06_demo" / "traces"
    traces.mkdir(parents=True)
    rows = [
        {"type": "event", "kind": "think", "text": "think on: first step: localization and plan"},
        _call(1, 100, 3.0, [{"name": "read_file", "arguments": {"path": "pkg/mod.py"}}], content=50, thinking=200),
        {"type": "event", "kind": "think", "text": "think off: mechanical step after successful read_file"},
        _call(2, 2000, 60.0, [_edit(10)], content=40),
        _call(3, 1500, 50.0, [_edit(30)]),
        {"type": "event", "kind": "think", "text": "think on: after failing tests"},
        _call(4, 0, 0.0, [], thinking=400),                       # stopped by the thinking budget
        _call(5, 300, 10.0, [], content=900),                     # the answer
    ]
    (traces / "t.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return tmp_path / "run"


def test_the_split_adds_up_and_finds_the_re_sent_edit_lines(tmp_path):
    calls = dd.carlegid_calls([_run(tmp_path)])
    assert [c.index for c in calls] == [1, 2, 3, 5, 4]           # the stopped call last, at the median speed
    for call in calls[:4]:
        assert abs(sum(call.split().values()) - call.tokens) < 1e-6
        assert abs(sum(call.seconds().values()) - call.eval_s) < 1e-6
    edit = calls[1].split()
    assert edit["edit:re-sent"] > 10 * edit["edit:needed"] and edit["prose:narration"] > 0
    assert calls[1].noted and calls[2].noted
    table = dd.totals(calls, key=lambda k: k)
    assert set(table) >= {"thinking:first step: localization and plan", dd.STOPPED, "answer", "args", "structure"}
    stopped = calls[-1]
    assert stopped.tok_s == dd.statistics.median(c.tok_s for c in calls[:4])


def test_the_replay_counts_the_tip_and_the_note(tmp_path):
    calls = dd.carlegid_calls([_run(tmp_path)])
    row = dd.replay(calls)["06_demo"]
    resent = [c.split()["edit:re-sent"] / c.tok_s for c in calls[1:3]]
    assert abs(row["edits_prompt"] - sum(resent)) < 1e-6
    assert abs(row["edits_note"] - resent[1]) < 1e-6              # only the edit after the first noted one
    assert row["edits_prompt_2"] < row["edits_prompt"] and row["narration"] > 0
    assert "| **per task** |" in dd.format_replay(dd.replay(calls))


def test_openhands_rows_map_onto_the_same_kinds(tmp_path):
    rows = [{"task": "v2/06_demo", "generated": 400, "eval_s": 10.0, "thought_chars": 300}]
    edit = _edit(5)["arguments"]
    bodies = [{"answer": {"content": "", "tool_calls": [
        {"function": {"name": "file_editor", "arguments": json.dumps(
            {"command": "str_replace", "path": "pkg/mod.py", "old_str": edit["old_text"],
             "new_str": edit["new_text"]})}},
        {"function": {"name": "terminal", "arguments": json.dumps({"command": "pytest -q", "summary": "run"})}}]}}]
    (tmp_path / "proxy.jsonl").write_text(json.dumps(rows[0]), encoding="utf-8")
    (tmp_path / "proxy_bodies.jsonl").write_text(json.dumps(bodies[0]), encoding="utf-8")
    (call,) = dd.openhands_calls(tmp_path)
    kinds = call.split()
    assert {"thinking:openhands", "edit:re-sent", "edit:needed", "script", "args", "structure"} <= set(kinds)
    assert abs(sum(kinds.values()) - 400) < 1e-6
    assert dd.main(["--carlegid", str(_run(tmp_path / "c")), "--openhands", str(tmp_path), "--replay", "--json"]) == 0
