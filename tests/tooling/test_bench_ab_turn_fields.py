"""
The coding bench's A/B flags of the tool-count A/B (I217 M0 e: --tool-extras) and of best-of-N's budget (F113b:
--best-of-n, --best-of-n-budget): parsed, carried by RunOptions and sent in the turn body; without them the body is
exactly as before. A fake engine object, no HTTP, no model.
"""

from __future__ import annotations

import importlib

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
cli = importlib.import_module("coding_bench_cli")
turns = importlib.import_module("coding_bench_turns")


class _Engine:
    def __init__(self):
        self.bodies: list[dict] = []

    def create_chat(self, temporary=True):
        return "c1"

    def set_code_folder(self, conversation_id, folder):
        return None

    def enable_trace(self, conversation_id):
        return None

    def stream_turn(self, body, **options):
        self.bodies.append(dict(body))
        self.stops = getattr(self, "stops", []) + [options.get("budget_s")]
        return {"errors": []}

    def collect_run_data(self, conversation_id, artifacts, **measured):
        return {}

    def delete(self, conversation_id):
        return None


class _Sampler:
    def start(self):
        return self

    def stop(self):
        return 0, 0


def _body(tmp_path, monkeypatch, engine=None, **options) -> dict:
    engine = engine or _Engine()
    monkeypatch.setattr(turns, "engine_for", lambda client, base, transport="httpx": engine)
    monkeypatch.setattr(turns, "ResourceSampler", _Sampler)
    task = bench.load_tasks("v2", ["01"])[0]
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir(exist_ok=True)
    turns._engine_turn(None, "http://engine", task, tmp_path / "work", artifacts, bench.RunOptions(model="m", **options))
    return engine.bodies[0]


def test_the_flags_parse_and_default_to_the_engines_settings():
    parser = cli.build_parser()
    args = parser.parse_args([])
    assert (args.tool_extras, args.best_of_n, args.best_of_n_budget) == (None, None, None)
    args = parser.parse_args(["--tool-extras", "core", "--best-of-n", "2", "--best-of-n-budget", "split"])
    assert (args.tool_extras, args.best_of_n, args.best_of_n_budget) == ("core", "2", "split")


def test_the_arms_reach_the_turn_body_and_nothing_else_changes(tmp_path, monkeypatch):
    plain = _body(tmp_path, monkeypatch)
    assert not {"tool_extras", "best_of_n", "best_of_n_budget"} & set(plain)
    armed = _body(tmp_path, monkeypatch, tool_extras="core", best_of_n=2, best_of_n_budget="split")
    assert (armed["tool_extras"], armed["best_of_n"], armed["best_of_n_budget"]) == ("core", 2, "split")
    assert {k: v for k, v in armed.items() if k not in turns.AB_TURN_FIELDS} == plain
    assert _body(tmp_path, monkeypatch, best_of_n=0)["best_of_n"] == 0            # off is sent, not dropped


def test_stop_margin_delays_the_clients_stop_only(tmp_path, monkeypatch):
    """F113b: --stop-margin-s moves the client's stop (which cancels the turn) past the task budget; the engine's
    time_budget_s and the rest of the body are unchanged."""
    assert cli.build_parser().parse_args([]).stop_margin_s == 0.0
    assert cli.build_parser().parse_args(["--stop-margin-s", "300"]).stop_margin_s == 300.0
    plain_engine, late_engine = _Engine(), _Engine()
    plain = _body(tmp_path, monkeypatch, engine=plain_engine)
    late = _body(tmp_path, monkeypatch, engine=late_engine, stop_margin_s=300.0)
    assert late == plain
    assert plain_engine.stops == [plain["time_budget_s"]] and late_engine.stops == [plain["time_budget_s"] + 300.0]


def test_the_lean_coding_mode_arm_reaches_the_turn_body(tmp_path, monkeypatch):
    """G2.1: --coding-lean-mode on | off | auto is the per-turn coding_lean_mode (the lean arm of eval/plans/
    ca0-lean3.yaml); without it the body does not carry the field (the engine's agent.coding_lean_mode decides)."""
    parser = cli.build_parser()
    assert parser.parse_args([]).coding_lean_mode is None
    args = parser.parse_args(["--coding-lean-mode", "on"])
    assert cli.ab_turn_options(args)["coding_lean_mode"] == "on"
    plain = _body(tmp_path, monkeypatch)
    lean = _body(tmp_path, monkeypatch, coding_lean_mode="on")
    assert "coding_lean_mode" not in plain and lean["coding_lean_mode"] == "on"
    assert {k: v for k, v in lean.items() if k != "coding_lean_mode"} == plain
