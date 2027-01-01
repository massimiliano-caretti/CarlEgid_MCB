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


# --------------------------------------------------------------------------- #
# T38: every coding-bench run writes waste.json / waste.md next to its pass rate (run_coding_bench.finish_run)
# --------------------------------------------------------------------------- #

def _bench():
    from tests.support.script_folders import add_script_folders

    add_script_folders("bench")
    import run_coding_bench
    import waste_report as top_level      # the copy run_coding_bench imports (scripts/bench on sys.path)
    return run_coding_bench, top_level


def _bench_run(tmp_path, traced=True):
    """A results folder with one run: a traced v2 task that passed, an untraced failed one and a skipped one."""
    results_dir = tmp_path / "bench"
    run_dir = results_dir / "runs" / "20261201_120000"
    traced_dir, plain_dir = run_dir / "v2" / "01_fix", run_dir / "v2" / "02_feature"
    (traced_dir / "traces" if traced else traced_dir).mkdir(parents=True)
    plain_dir.mkdir(parents=True)
    (plain_dir / "events.jsonl").write_text("", encoding="utf-8")
    if traced:
        records = [_call([("read_file", {"path": "a.py"})], gen_s=4, tokens=40), _tool("read_file"),
                   _call([("read_file", {"path": "a.py"})], gen_s=6, tokens=60), _tool("read_file"),   # re-read
                   _call([("edit_file", {"path": "a.py"})], gen_s=10, tokens=100), _tool("edit_file")]
        (traced_dir / "traces" / "t.jsonl").write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    common = {"suite": "v2", "label": "cand", "run": run_dir.name, "category": "bugfix"}
    rows = [{**common, "task": "v2/01", "id": "01", "passed": True, "seconds": 30,
             "artifacts": str(traced_dir.relative_to(results_dir))},
            {**common, "task": "v2/02", "id": "02", "passed": False, "seconds": 40,
             "artifacts": str(plain_dir.relative_to(results_dir))},
            {**common, "task": "v2/03", "id": "03", "passed": False, "seconds": 0, "skipped": "missing toolchain"}]
    return results_dir, run_dir, rows


def _args(**change):
    from types import SimpleNamespace

    values = {"gate_pass_rate": None, "repeat": 1, "label": "cand", "baseline": None, "gate": False,
              "no_waste_report": False}
    values.update(change)
    return SimpleNamespace(**values)


def test_finish_run_writes_waste_next_to_the_pass_rate(tmp_path, capsys):
    bench, _ = _bench()
    results_dir, run_dir, rows = _bench_run(tmp_path)
    assert bench.finish_run(_args(), rows, run_dir, results_dir / "results.jsonl", None) == 1    # one task failed
    data = json.loads((run_dir / "waste.json").read_text())
    assert (data["pass_rate"], data["passed"], data["ran"], data["label"]) == (0.5, 1, 2, "cand")
    assert [turn["name"] for turn in data["turns"]] == ["v2/01"]          # named by its result row; untraced left out
    assert data["turns"][0]["outcome"] == "pass"
    summary = data["summary"]
    assert (summary["turns"], summary["gen_s"], summary["tokens"], summary["avoidable_s"]) == (1, 20.0, 200, 6.0)
    assert summary["avoidable_share"] == 0.3 and summary["patterns"]["reread"] == 1
    assert data["total"]["avoidable_s"] == 6.0                             # the same numbers as report_json
    assert "Waste report: run 20261201_120000 (cand), 1/2 passed" in (run_dir / "waste.md").read_text()
    record = json.loads((run_dir / "record.json").read_text())
    assert record["waste"] == summary
    out = capsys.readouterr().out
    assert "WASTE: avoidable generation 30% at most (6.0 of 20.0 s)" in out
    assert "  waste                avoidable generation 30% at most" in out   # format_record line


def test_finish_run_without_traces_or_with_the_opt_out(tmp_path, capsys):
    bench, _ = _bench()
    results_dir, run_dir, rows = _bench_run(tmp_path, traced=False)
    assert bench.finish_run(_args(), rows, run_dir, results_dir / "results.jsonl", None) == 1
    assert not (run_dir / "waste.json").exists() and not (run_dir / "waste.md").exists()
    assert "waste" not in json.loads((run_dir / "record.json").read_text())
    assert "WASTE" not in capsys.readouterr().out                          # silent when there is nothing to read

    results_dir, run_dir, rows = _bench_run(tmp_path / "opt_out")
    assert bench.finish_run(_args(no_waste_report=True), rows, run_dir, results_dir / "results.jsonl", None) == 1
    assert not (run_dir / "waste.json").exists()
    assert "waste" not in json.loads((run_dir / "record.json").read_text())


def test_a_broken_waste_report_never_changes_the_exit_code(tmp_path, monkeypatch, capsys):
    bench, top_level = _bench()
    results_dir, run_dir, rows = _bench_run(tmp_path)
    rows = [dict(row, passed=True) for row in rows]

    def broken(*_args, **_kwargs):
        raise ValueError("bad trace")
    monkeypatch.setattr(top_level, "write_run_report", broken)
    assert bench.finish_run(_args(), rows, run_dir, results_dir / "results.jsonl", None) == 0
    assert "Waste report not written: ValueError: bad trace" in capsys.readouterr().err
    assert (run_dir / "record.json").exists() and not (run_dir / "waste.json").exists()


def test_cli_has_the_opt_out():
    _bench()
    from coding_bench_cli import build_parser

    assert build_parser().parse_args(["--no-waste-report"]).no_waste_report is True
    assert build_parser().parse_args([]).no_waste_report is False


def test_baseline_waste_comparison(tmp_path):
    bench, _ = _bench()
    results_dir, run_dir, rows = _bench_run(tmp_path)
    current = waste_report.write_run_report(run_dir, rows, results_dir)
    base_dir = results_dir / "runs" / "20261130_090000"
    base_dir.mkdir(parents=True)
    base = dict(current, avoidable_share=0.5, patterns=dict(current["patterns"], reread=3))
    (base_dir / "record.json").write_text(json.dumps({"pass_rate": 1.0, "waste": base}), encoding="utf-8")
    assert waste_report.run_totals(base_dir) == base and waste_report.run_totals(run_dir) == current   # waste.json
    text = bench.compare_waste([{"run": base_dir.name}], current, results_dir, "base")
    assert "Waste vs base (20261130_090000)" in text
    assert "| avoidable_share | 0.5 | 0.3 | -0.2 |" in text and "| patterns.reread | 3 | 1 | -2 |" in text
    older = results_dir / "runs" / "20261001_000000"
    older.mkdir()
    (older / "record.json").write_text(json.dumps({"pass_rate": 1.0}), encoding="utf-8")   # before T38
    assert "has no waste numbers" in bench.compare_waste([{"run": older.name}], current, results_dir, "old")
    assert "not compared (TypeError" in bench.compare_waste([{"run": 5}], current, results_dir, "bad")   # never raises


def test_repeated_rows_name_their_turns(tmp_path):
    results_dir, run_dir, rows = _bench_run(tmp_path)
    rows[0]["repeat"] = 2
    turns = waste_report.load_run_turns(run_dir, rows, results_dir)
    assert [t.name for t in turns] == ["v2/01#2"] and turns[0].meta["passed"] is True
    assert [t.name for t in waste_report.load_run_turns(run_dir)] == ["01_fix"]      # no rows: the folder name
