"""
scripts/bench/coding_ab_plans.py, the queued coding A/Bs on a staging engine: the plans' arms differ only in their flags or
overlay, the staging settings use the approved ports and never the live data, a live chat refuses the run, and the
summary reads the bench's rows by label. No engine is started, no model called.
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
ab = importlib.import_module("coding_ab_plans")


def test_plans_arms_differ_only_in_the_measured_switch():
    i217 = {arm.name: arm.runs[0] for arm in ab.PLANS["i217"].arms}
    assert set(i217) == {"full", "lean", "core"} and all(run[:4] == ab.MICRO for run in i217.values())
    assert "core" in i217["core"] and "lean" in i217["lean"]
    f113b = {arm.name: arm.runs[0] for arm in ab.PLANS["f113b"].arms}
    assert f113b["one"][-1] == "off" and "split" in f113b["n2split"] and "--timeout-scale" not in f113b["n2split"]
    # the engine's time_budget_s is the same in every arm; only the best-of-N arms' client stops later
    assert not any("--timeout-scale" in args or "--timeout" in args for args in f113b.values())
    assert "--stop-margin-s" not in f113b["one"]
    for name in ("n2full", "n2split"):
        assert float(f113b[name][f113b[name].index("--stop-margin-s") + 1]) > 0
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


def _free_port() -> int:
    import socket

    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if not 8770 <= port <= 8789:
            return port


def test_staging_engine_starts_and_always_stops(monkeypatch, tmp_path):
    """The engine's lifecycle with a stub HTTP server in its place (a free scratch port, never CarlEgid's)."""
    import sys

    port = _free_port()
    monkeypatch.setattr(ab, "ENGINE_PORT", port)
    monkeypatch.setattr(ab, "INTERFACE_PORT", _free_port())
    monkeypatch.setattr(ab, "ENGINE_MODULE", ("-m", "http.server", str(port), "--bind", "127.0.0.1"))
    monkeypatch.setattr(ab, "engine_python", lambda: sys.executable)
    arm = ab.PLANS["f111b"].arms[1]
    settings = ab.PROJECT_DIR / "config" / "settings.yaml"
    with ab.staging_engine(tmp_path / "stage", settings, arm, lambda _: None) as (url, env):
        assert url == f"http://127.0.0.1:{port}" and ab._port_taken(port)
        assert env["CARLEGID_STAGING"] == "1" and env["CARLEGID_CONFIG"].endswith("settings.yaml")
    assert not ab._port_taken(port)                                     # stopped
    try:
        with ab.staging_engine(tmp_path / "stage2", settings, arm, lambda _: None):
            raise KeyError("an arm failed")
    except KeyError:
        pass
    assert not ab._port_taken(port)                                     # stopped after a failure too


def test_run_plan_yields_to_a_chat_and_resumes_after_the_finished_arms(monkeypatch, tmp_path):
    from contextlib import contextmanager

    ran: list[str] = []
    chats: list[list] = [[], [], ["c1"]]                     # free, free, then a chat before the third arm

    @contextmanager
    def engine(stage, base_file, arm, log):
        yield "http://stub", {}

    def bench(args, url, env, label, results, log_file):
        ran.append(label.split("-")[1])
        results.mkdir(parents=True, exist_ok=True)
        with (results / "results.jsonl").open("a") as out:
            out.write(json.dumps({"label": label, "passed": True, "seconds": 10}) + "\n")
        return 0

    monkeypatch.setattr(ab, "staging_engine", engine)
    monkeypatch.setattr(ab, "_bench", bench)
    monkeypatch.setattr(ab, "chats_active", lambda: chats.pop(0) if chats else [])
    settings = ab.PROJECT_DIR / "config" / "settings.yaml"
    try:
        ab.run_plan("i217", tmp_path, settings, lambda _: None)
        raise AssertionError("not yielded")
    except ab.Yielded:
        pass
    assert ran == ["full", "lean"]
    assert ab.run_plan("i217", tmp_path, settings, lambda _: None) == 0
    assert ran == ["full", "lean", "core"]                     # resumed after the finished arms
    summary = json.loads((tmp_path / "i217" / "summary.json").read_text())["summary"]
    assert {name: row["passed"] for name, row in summary.items()} == {"full": 1, "lean": 1, "core": 1}
