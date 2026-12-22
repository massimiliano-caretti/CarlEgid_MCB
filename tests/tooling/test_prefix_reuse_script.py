"""
scripts/bench/prefix_reuse.py (CODE-SPEED, docs/research/2026-12-22-prefix-reuse.md) on a fake recorded run:

  - the requests are rebuilt from their diffs; delta = prompt tokens minus the previous call's
  - Ollama's qwen3.5 renderer rule: a think switch with assistant messages after the last user message is a render
    break, its predicted re-read the tokens since the prompt that preceded the first such message; a note closing
    the thinking request (stable_prefix) leaves nothing to re-read
  - a reload (load time or a num_ctx change) and a render break right after it ("after-reload") are told apart
  - the speed is fitted on the clean calls; the replay saves the render and after-reload excess, minus the notes
  - OpenHands' proxy rows: same causes, the messages rebuilt from messages_from
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
pr = importlib.import_module("prefix_reuse")

U, A, T = {"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}, {"role": "tool", "content": "t"}
SPEED = 1000.0


def _call(n, think, shared, new, prompt, seconds, load=0.0, ctx=32768):
    return {"type": "call", "kind": "step", "call": n, "think": think, "shared_prefix": shared, "messages": new,
            "tools_hash": "h", "prompt_eval_count": prompt, "options": {"num_ctx": ctx},
            "durations_ns": {"prompt_eval_duration": int(seconds * 1e9), "load_duration": int(load * 1e9)}}


def _run(tmp_path, closing_note=False):
    traces = tmp_path / "run" / "v2" / "06_demo" / "traces"
    traces.mkdir(parents=True)
    note = [U] if closing_note else []
    rows = [
        _call(1, True, 0, [U], 5000, 5.0),                       # first: the whole prompt
        _call(2, False, 1, [A, T], 5500, 0.5),                    # clean: 500 new tokens in 0.5 s
        _call(3, False, 3, [A, T], 6500, 1.0),                    # clean: 1000 in 1.0 s (the fit: 1000 tokens/s)
        _call(4, True, 5, [A, T] + note, 7000, 0.5 if closing_note else 2.0),   # switch on: render break (1500)
        _call(5, False, 7 + len(note), [A, T], 7500, 0.5 if closing_note else 2.5),   # switch off: break (2000)
        _call(6, False, 9 + len(note), [A, T], 8000, 8.0, ctx=36864),            # reload
        _call(7, True, 11 + len(note), [A, T] + note, 8500, 0.5 if closing_note else 8.5, ctx=36864),  # after it
    ]
    (traces / "t.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return tmp_path / "run"


def test_render_breaks_follow_the_renderer_rule(tmp_path):
    calls = pr.carlegid_calls([_run(tmp_path)])
    assert [c.cause for c in calls] == ["first", "clean", "clean", "render", "render", "reload", "after-reload"]
    assert calls[3].divergence == 1 and calls[3].predicted == 1500   # back to the end of call 1's prompt (5000)
    assert calls[4].predicted == 2000                               # call 4 drew blocks from message 1 on
    assert [c.delta for c in calls[1:3]] == [500, 1000]
    a, v = calls[0].extra["A"], calls[0].extra["V"]
    assert abs(a) < 1e-6 and abs(v - SPEED) < 1e-6                 # the two clean calls: 500 tokens in 0.5 s
    assert abs(calls[3].excess_s - 1.5) < 1e-6 and abs(calls[6].excess_s - 8.0) < 1e-6
    assert [c.note for c in calls] == [False, False, False, True, False, False, True]


def test_a_closing_note_leaves_nothing_to_re_read(tmp_path):
    calls = pr.carlegid_calls([_run(tmp_path, closing_note=True)])
    assert [c.cause for c in calls] == ["first", "clean", "clean", "clean", "clean", "reload", "clean"]
    assert not any(c.note for c in calls[:4])


def test_summary_and_replay(tmp_path):
    calls = pr.carlegid_calls([_run(tmp_path)])
    row = pr.summary(calls)["v2/06_demo"]
    assert row["render_n"] == 2 and row["reload_n"] == 1 and abs(row["render_s"] - 3.5) < 1e-6
    assert abs(row["after-reload_s"] - 8.0) < 1e-6 and abs(row["first_s"] - 5.0) < 1e-6
    saved = pr.replay(calls)["v2/06_demo"]
    assert saved["notes"] == 2 and abs(saved["net"] - (11.5 - 2 * pr.NOTE_TOKENS / SPEED)) < 1e-6
    assert "| **per task** |" in pr.format_replay(pr.replay(calls))
    assert "render" in pr.format_calls(calls) and "**total**" in pr.format_summary("x", pr.summary(calls))


def test_openhands_rows_and_main(tmp_path):
    rows = [{"task": "v2/06_demo", "prompt_tokens": 5000 + 500 * i, "prompt_s": 5.0 if i == 0 else 0.5,
             "load_s": 0.0, "num_ctx": 32768, "think": None} for i in range(3)]
    bodies = [{"messages_from": 0, "messages": [{"role": "system"}, U]},
              {"messages_from": 2, "messages": [A, T]}, {"messages_from": 4, "messages": [A, T]}]
    (tmp_path / "proxy.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (tmp_path / "proxy_bodies.jsonl").write_text("\n".join(json.dumps(b) for b in bodies), encoding="utf-8")
    calls = pr.openhands_calls(tmp_path)
    assert [c.cause for c in calls] == ["first", "clean", "clean"] and len(calls[2].roles) == 6
    assert pr.main(["--carlegid", str(_run(tmp_path / "c")), "--openhands", str(tmp_path), "--replay", "--json"]) == 0
    assert pr.main(["--carlegid", str(_run(tmp_path / "d")), "--tasks", "06", "--replay", "--calls"]) == 0


def test_plan_tasks_reads_the_first_look():
    tasks = pr.plan_tasks("ca0-rematch")
    assert len(tasks) == 12 and "17" in tasks and "05" not in tasks   # the tuning set, never the clean test
