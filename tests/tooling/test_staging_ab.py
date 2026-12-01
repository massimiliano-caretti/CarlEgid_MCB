"""
scripts/bench/staging_ab.py, the queued coding A/Bs on a staging engine: the plans' arms differ only in their flags or
overlay, the staging settings use the approved ports and never the live data, a live chat refuses the run, and the
summary reads the bench's rows by label. No engine is started, no model called.
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
ab = importlib.import_module("staging_ab")


def test_plans_arms_differ_only_in_the_measured_switch():
    i217 = {arm.name: arm.runs[0] for arm in ab.PLANS["i217"].arms}
    assert set(i217) == {"full", "lean", "core"} and all(run[:4] == ab.MICRO for run in i217.values())
    assert "core" in i217["core"] and "lean" in i217["lean"]
    f113b = {arm.name: arm.runs[0] for arm in ab.PLANS["f113b"].arms}
    assert f113b["one"][-1] == "off" and "split" in f113b["n2split"] and "--timeout-scale" not in f113b["n2split"]
    a, b = ab.PLANS["f111b"].arms
    assert a.runs == b.runs and not a.overlay
    assert b.overlay == {"agent": {"mutation_standard_mutants": 20, "mutation_standard_max_s": 240}}


def test_arm_config_uses_the_staging_ports_and_its_own_data(tmp_path):
    arm = ab.PLANS["f111b"].arms[1]
    config = ab.arm_config(ab.PROJECT_DIR / "config" / "settings.yaml", arm, tmp_path / "data")
    server = config["server"]
    assert (server["engine_port"], server["interface_port"], server["artifacts_port"]) == (8783, 8784, 0)
    assert config["paths"]["data_dir"] == str(tmp_path / "data") and server["lan_access"] is False
    assert config["agent"]["mutation_standard_mutants"] == 20
    plain = ab.arm_config(ab.PROJECT_DIR / "config" / "settings.yaml", ab.PLANS["f111b"].arms[0], tmp_path / "data")
    assert plain["agent"]["mutation_standard_mutants"] == 6


def test_a_live_chat_refuses_and_data_is_refused(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ab, "chats_active", lambda: ["c1"])
    assert ab.main(["--plan", "i217", "--stage", str(tmp_path)]) == 2
    assert "chat is in progress" in capsys.readouterr().out
    assert ab.main(["--plan", "i217", "--stage", str(ab.PROJECT_DIR / "data" / "x")]) == 2


def test_summary_by_arm_label(tmp_path):
    rows = [{"label": "L1", "passed": True, "seconds": 100, "false_done": False},
            {"label": "L1", "passed": False, "seconds": 300, "false_done": True},
            {"label": "L2", "passed": True, "seconds": 50},
            {"label": "L2", "skipped": "missing go"}, {"label": "other", "passed": True, "seconds": 1}]
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\nnot json\n")
    summary = ab.summarize(tmp_path, {"one": "L1", "two": "L2"})
    assert summary["one"] == {"tasks": 2, "passed": 1, "median_s": 200, "total_s": 400, "false_done": 1}
    assert summary["two"]["tasks"] == 1 and summary["two"]["passed"] == 1
