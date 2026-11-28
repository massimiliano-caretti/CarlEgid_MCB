"""
scripts/dev/structural_measure.py (AR-33 tier a): the deterministic parts (request sizes, the compared metrics, the
thresholds, the choice of the previous record, saving and the exit code) on fabricated records in a temporary
folder; the real fixture turns once, in a child process (slow).
"""

import json
import subprocess
import sys

import pytest

from scripts.dev import structural_measure as sm


def chars(text: str) -> int:                          # a transparent estimator: one token per character
    return len(text)


def record(commit, metrics, recorded_at="2026-10-15T10:00:00+00:00", **extra):
    return {"commit": commit, "recorded_at": recorded_at, "metrics": metrics,
            "fingerprint": {"python": "3.12", "cpus": 8}, **extra}


def test_request_and_turn_size_split_system_messages_and_tools():
    first = {"messages": [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "hi"}],
             "tools": [{"function": {"name": "read_file"}}]}
    size = sm.request_size(first, chars)
    rest, tools = json.dumps([{"role": "user", "content": "hi"}]), json.dumps(first["tools"])
    assert size == {"system_tokens": 6, "messages_tokens": len(rest), "tools_tokens": len(tools), "tools": 1,
                    "chars": 6 + len(rest) + len(tools), "total_tokens": 6 + len(rest) + len(tools)}
    no_system = sm.request_size({"messages": [{"role": "user", "content": "x"}], "tools": []}, chars)
    assert no_system["system_tokens"] == 0 and no_system["tools_tokens"] == 0 and no_system["tools"] == 0
    turn = sm.turn_size([first, first], chars)
    assert turn["requests"] == 2 and turn["turn_tokens"] == 2 * size["total_tokens"]
    assert turn["first.system_tokens"] == 6 and sm.turn_size([], chars) == {"requests": 0}


def test_schema_and_prompt_metrics():
    current = {"tools": {"a": 10, "b": 20},
               "sets": {"default_tools": 100, "hot:conversation": 40, "hot:coding": 60, "domain:chemistry": 70,
                        "domain:physics": 90, "specialist:researcher": 30}}
    assert sm.schema_metrics(current) == {
        "schema.default_tools": 100, "schema.hot:conversation": 40, "schema.hot:coding": 60, "schema.all_tools": 30,
        "schema.domain_sets": 160, "schema.specialist_sets": 30, "schema.largest_run": 90}
    turns = {"coding": {"first.system_tokens": 5, "first.messages_tokens": 1, "first.tools_tokens": 2,
                        "first.total_tokens": 8, "first.tools": 3, "requests": 2, "turn_tokens": 16},
             "_network_attempts": {"count": 0}}
    assert sm.prompt_metrics(turns) == {"prompt.coding.system": 5, "prompt.coding.messages": 1,
                                        "prompt.coding.tools": 2, "prompt.coding.first": 8, "prompt.coding.turn": 16}


def test_thresholds_flag_real_growth_only():
    base = record("aaa", {"schema.default_tools": 10000, "prompt.coding.first": 500, "time.import_s": 2.0,
                          "time.start_s": 1.0, "suite.prompts_s": 30.0, "suite.prompts_failed": 0, "schema.gone": 5})
    cur = record("bbb", {"schema.default_tools": 10150,             # +1.5%: within the ratchet's 2%
                         "prompt.coding.first": 530,          # +6% but +30 tokens > floor 20: flagged
                         "time.import_s": 2.2,                       # +10%: noise
                         "time.start_s": 1.5,                        # +50% and +0.5 s: flagged
                         "suite.prompts_s": 33.0,                    # +3 s: below the 5 s floor
                         "suite.prompts_failed": 1,                  # a suite that now fails: always flagged
                         "schema.new": 7})
    verdicts = {row["metric"]: row["verdict"] for row in sm.compare(base, cur)}
    assert verdicts == {"schema.default_tools": "ok", "prompt.coding.first": "regression",
                        "time.import_s": "ok", "time.start_s": "regression", "suite.prompts_s": "ok",
                        "suite.prompts_failed": "regression", "schema.new": "unknown", "schema.gone": "unknown"}
    shrunk = record("ccc", {"schema.default_tools": 9000})
    assert sm.compare(base, shrunk)[0]["verdict"] == "better"


def test_previous_record_is_the_latest_other_commit_or_the_baseline(tmp_path):
    assert sm.previous_record(tmp_path / "missing", "x") is None
    for commit, when in (("old1", "2026-10-01T00:00:00+00:00"), ("new2", "2026-10-10T00:00:00+00:00"),
                         ("head3", "2026-10-15T00:00:00+00:00")):
        sm.save(record(commit, {"m": 1}, recorded_at=when), tmp_path)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "other.json").write_text('["not a record"]', encoding="utf-8")
    assert sm.previous_record(tmp_path, "head3")["commit"] == "new2"     # the record of this commit is skipped
    assert sm.previous_record(tmp_path, "head3", baseline="old")["commit"] == "old1"
    assert sm.previous_record(tmp_path, "head3", baseline="zzz") is None


def test_report_without_and_with_a_baseline():
    text, rows = sm.report(record("bbb", {"schema.default_tools": 10}), None)
    assert rows == [] and "no earlier record" in text and "schema.default_tools" in text
    base = record("aaa", {"schema.default_tools": 10}, fingerprint={"python": "3.11"})
    text, rows = sm.report(record("bbb", {"schema.default_tools": 10}), base)
    assert "aaa -> bbb" in text and "not comparable" in text and rows[0]["verdict"] == "ok"


def test_main_saves_only_into_the_given_folder_and_gates(tmp_path, monkeypatch, capsys):
    calls = []

    def fake_measure(repeat, suites):
        calls.append((repeat, suites))
        return record("head", {"schema.default_tools": 200 if len(calls) > 1 else 100},
                      recorded_at=f"2026-10-15T10:00:0{len(calls)}+00:00")

    monkeypatch.setattr(sm, "measure", fake_measure)
    out = tmp_path / "structural"
    assert sm.main(["--out-dir", str(out), "--repeat", "0", "--no-save"]) == 0
    assert not out.exists() and calls == [(1, False)]                 # --no-save writes nothing; repeat >= 1
    sm.save(record("base", {"schema.default_tools": 100}, recorded_at="2026-10-14T00:00:00+00:00"), out)
    assert sm.main(["--out-dir", str(out), "--suites", "--gate"]) == 1     # 100 -> 200 tokens: a regression
    assert json.loads((out / "head.json").read_text(encoding="utf-8"))["metrics"]["schema.default_tools"] == 200
    assert "base -> head" in capsys.readouterr().out
    assert sm.main(["--out-dir", str(out)]) == 0                      # without --gate the exit code stays 0
    assert sorted(path.name for path in out.iterdir()) == ["base.json", "head.json"]


def test_default_output_folder_and_commit_name(tmp_path):
    assert sm.OUT_DIR == sm.ROOT / "data" / "bench" / "structural"
    assert sm.git_commit(tmp_path) == "unknown"                       # not a git checkout
    commit = sm.git_commit()
    assert commit.removesuffix("-dirty").isalnum() and len(commit.removesuffix("-dirty")) == 12


def test_every_targeted_suite_exists():
    for paths in sm.SUITES.values():
        assert all((sm.ROOT / path).exists() for path in paths), paths


@pytest.mark.slow
def test_fixture_turns_run_offline_in_a_child_process(tmp_path):
    done = subprocess.run([sys.executable, str(sm.ROOT / "scripts" / "dev" / "structural_measure.py"), "--child",
                           "fixtures", str(tmp_path / "fixtures")], cwd=sm.ROOT, capture_output=True, text=True,
                          timeout=600)
    assert done.returncode == 0, done.stderr[-2000:]
    turns = json.loads(done.stdout.strip().splitlines()[-1])
    assert turns["_network_attempts"] == {"count": 0}
    for name in ("conversation", "coding", "deleg_researcher", "deleg_chemistry"):
        assert turns[name]["requests"] >= 1 and turns[name]["first.system_tokens"] > 0
        assert turns[name]["first.tools"] > 0


def test_gate_resources_fails_on_size_only(tmp_path, monkeypatch):
    """--gate-resources (verify's stage 1b): a slower micro-benchmark is reported, a bigger import fails."""
    out = tmp_path / "structural"
    sm.save(record("base", {"load.import_modules": 900, "micro.echo_guard_6000_s": 0.4},
                   recorded_at="2026-10-14T00:00:00+00:00"), out)
    slower = record("head", {"load.import_modules": 900, "micro.echo_guard_6000_s": 0.9})
    monkeypatch.setattr(sm, "measure", lambda repeat, suites: slower)
    assert sm.main(["--out-dir", str(out), "--no-save", "--gate-resources"]) == 0
    assert sm.main(["--out-dir", str(out), "--no-save", "--gate"]) == 1
    bigger = record("head", {"load.import_modules": 1000, "micro.echo_guard_6000_s": 0.4})
    monkeypatch.setattr(sm, "measure", lambda repeat, suites: bigger)
    assert sm.main(["--out-dir", str(out), "--no-save", "--gate-resources"]) == 1
