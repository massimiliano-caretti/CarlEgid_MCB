"""scripts/bench/waste_report.py: what the generated tokens of a coding turn were spent on, avoidable-step patterns."""

import json

from scripts.bench import waste_report
from scripts.bench.profile_runs import Turn

DEBUG_CODE = "import x\nprint(1)\nprint(2)\nprint(x.f())\nvalue = 3\n"
REAL_CODE = "from pathlib import Path\nfor p in Path('.').glob('*.csv'):\n    convert(p)\nprint('done')\n"


def _call(step_tools, gen_s=10.0, tokens=100, kind="step", content_chars=0):
    return {"type": "call", "kind": kind, "durations_ns": {"eval_duration": int(gen_s * 1e9)}, "eval_count": tokens,
            "content_chars": content_chars,
            "tool_calls": [{"name": name, "arguments": args} for name, args in step_tools]}


def _tool(name, ok=True, denied=False):
    return {"type": "tool", "name": name, "ok": ok, "denied": denied}


def _turn(*records, **meta):
    return Turn(name="t", traces=list(records), meta=meta)


def test_debug_script_detection():
    assert waste_report.is_debug_script(DEBUG_CODE)
    assert not waste_report.is_debug_script(REAL_CODE)
    assert not waste_report.is_debug_script("")


def test_shell_kind():
    assert waste_report.shell_kind("cat src/a.py") == "tool"
    assert waste_report.shell_kind("ls -la") == "tool"
    assert waste_report.shell_kind("python -m pytest -q tests") == "test"
    assert waste_report.shell_kind("pytest tests/test_a.py") == "test"
    assert waste_report.shell_kind("sed -i 's/a/b/' x.py") == "write"
    assert waste_report.shell_kind("echo hi > out.txt") == "write"
    assert waste_report.shell_kind("cat a.py | grep def") is None      # a pipeline is not one dedicated tool
    assert waste_report.shell_kind("make build") is None


def test_products_split_harness_tools_and_text():
    turn = _turn(
        _call([], gen_s=4, tokens=40, kind="analysis", content_chars=100),
        _call([("read_file", {"path": "a.py"}), ("update_working_memory", {"content": "plan"})], gen_s=10, tokens=100),
        _tool("read_file"), _tool("update_working_memory"),
        _call([], gen_s=2, tokens=20, content_chars=50),
    )
    profile = waste_report.profile_turn(turn)
    assert profile.calls == 3 and profile.steps == 2
    assert profile.product["harness:analysis"]["gen_s"] == 4
    assert profile.product["tool:read_file"]["gen_s"] == 5            # split evenly between the two tool calls
    assert profile.product["harness:update_working_memory"]["gen_s"] == 5
    assert profile.product["answer text"]["calls"] == 1
    assert waste_report.harness_seconds(profile) == 9


def test_patterns_reread_rerun_debug_rewrite_failed():
    turn = _turn(
        _call([("read_file", {"path": "a.py"})]), _tool("read_file"),
        _call([("read_file", {"path": "./a.py"})]), _tool("read_file"),                  # same file, unchanged
        _call([("run_tests", {})]), _tool("run_tests"),
        _call([("run_tests", {})]), _tool("run_tests"),                                   # no change in between
        _call([("run_python", {"code": DEBUG_CODE})]), _tool("run_python"),               # probe
        _call([("run_tests", {})]), _tool("run_tests"),                                   # a script may change files
        _call([("write_file", {"path": "a.py", "content": "x"})]), _tool("write_file"),   # rewrite after a read
        _call([("read_file", {"path": "a.py"})]), _tool("read_file"),                     # changed: not a re-read
        _call([("edit_file", {"path": "a.py"})]), _tool("edit_file", ok=False),           # failed
        _call([("run_shell", {"command": "cat a.py"})]), _tool("run_shell"),
        _call([("run_shell", {"command": "rm -rf /"})]), _tool("run_shell", ok=False, denied=True),
    )
    profile = waste_report.profile_turn(turn)
    counts = {key: item["count"] for key, item in profile.patterns.items()}
    assert counts == {"reread": 1, "test_rerun": 1, "debug_script": 1, "rewrite": 1, "failed_call": 1,
                      "shell_for_tool": 1}
    assert profile.steps_before_change == 6           # the write_file is step 7


def test_no_change_and_merge_and_avoidable_cap():
    first = waste_report.profile_turn(_turn(_call([("read_file", {"path": "a"})], gen_s=3), _tool("read_file")))
    assert first.steps_before_change is None
    second = waste_report.profile_turn(_turn(_call([("run_python", {"code": DEBUG_CODE})], gen_s=7), _tool("run_python")))
    total = waste_report.merge([first, second])
    assert total.gen_s == 10 and total.steps == 2
    assert total.patterns["debug_script"]["gen_s"] == 7
    assert waste_report.avoidable_seconds(total) == 7
    assert waste_report.avoidable_seconds(second) <= second.gen_s


def test_string_arguments_and_unmatched_tool_records():
    turn = _turn(_call([("run_python", json.dumps({"code": DEBUG_CODE}))]), _tool("other_tool"), _tool("run_python"))
    profile = waste_report.profile_turn(turn)
    assert profile.patterns["debug_script"]["count"] == 1


def test_report_and_main_on_a_task_folder(tmp_path, capsys):
    folder = tmp_path / "v2" / "01_task"
    (folder / "traces").mkdir(parents=True)
    records = [_call([("run_python", {"code": DEBUG_CODE})], gen_s=8, tokens=80), _tool("run_python"),
               _call([("edit_file", {"path": "a.py"})], gen_s=2, tokens=20), _tool("edit_file")]
    (folder / "traces" / "x.jsonl").write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    out_json = tmp_path / "w.json"
    assert waste_report.main(["--dir", str(tmp_path), "--json", str(out_json)]) == 0
    report = capsys.readouterr().out
    assert "Debug scripts" in report and "| tool:run_python | 1 | 8 |" in report
    numbers = json.loads(out_json.read_text())
    assert numbers["total"]["avoidable_s"] == 8.0 and numbers["turns"][0]["steps_before_change"] == 1


def test_main_without_traces(tmp_path, capsys):
    (tmp_path / "task" / "traces").mkdir(parents=True)
    assert waste_report.main(["--dir", str(tmp_path)]) == 2


def test_empty_report():
    assert "nothing to analyse" in waste_report.format_report([waste_report.WasteProfile(name="x")], "T")
