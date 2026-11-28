"""
Offline harness self-improvement (scripts/evolve/evolve_harness.py) with a fake bench runner: no engine, no model calls.

  - knobs: whitelist enforced, fragment values from the library, overlays, mutation / crossover
  - statistics: summary, paired bootstrap, verdicts (better / faster / no gain / worse / insufficient)
  - search: successive halving keeps the baseline measured, the budget stops it cleanly, a second invocation
    resumes from the records without re-running anything
  - report / proposal / --apply (backup, whitelist), dry run, staging configuration (own ports and data, channels off)
  - the coding prompt fragment setting reaches the stable coding prompt only when chosen
"""

from __future__ import annotations

import importlib
import json
import random
import sys
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("evolve")
evolve = importlib.import_module("evolve_harness")

TASKS = ["v2/01", "v2/02", "v2/03", "v2/04", "v2/05", "v2/06"]


class FakeRunner:
    """Pass probability and time depend on the variant's overlay; deterministic per (variant, call)."""

    def __init__(self, store=None, bench_args=None, good: dict | None = None, tasks=TASKS):
        self.calls: list[tuple[str, int]] = []
        self.good = good or {"agent": {"verification": "thorough"}}
        self.tasks = tasks

    def _quality(self, overlay: dict) -> float:
        def contains(big, small):
            return all(k in big and (contains(big[k], v) if isinstance(v, dict) else big[k] == v)
                       for k, v in small.items())
        return 0.95 if contains(overlay, self.good) else 0.45

    def run(self, vid, overlay, repeats):
        self.calls.append((vid, repeats))
        rng = random.Random(f"{vid}-{len(self.calls)}")
        rows = []
        for repeat in range(1, repeats + 1):
            for task in self.tasks:
                rows.append({"task": task, "passed": rng.random() < self._quality(overlay), "seconds": 100 + rng.random() * 10,
                             "prompt_tokens": 1000, "output_tokens": 200, "freeze_memory": True,
                             **({"repeat": repeat} if repeats > 1 else {})})
        return rows


def knobs_file(tmp_path: Path, fragments: Path | None = None) -> Path:
    data = {"knobs": {
        "verification": {"setting": "agent.verification", "values": ["light", "standard", "thorough"]},
        "recitation": {"setting": "agent.recitation_every_steps", "values": [0, 8]},
        "temperature": {"setting": "agent.coding_options.temperature", "values": [0.3, 0.5]},
    }}
    path = tmp_path / "knobs.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def rows(task_passes: dict[str, list[bool]], seconds: float = 100.0) -> list[dict]:
    out = []
    for task, passes in task_passes.items():
        for index, passed in enumerate(passes, 1):
            out.append({"task": task, "repeat": index, "passed": passed, "seconds": seconds, "tokens": 1200})
    return out


# --------------------------------------------------------------------------- knobs


def test_repository_knobs_are_whitelisted_and_fragments_resolved():
    knobs = evolve.load_knobs()
    assert {knob.setting for knob in knobs.values()} <= evolve.ALLOWED_SETTINGS
    fragment = knobs["coding_prompt_fragment"]
    assert fragment.values[0] == "" and "root_cause" in fragment.values
    for knob in knobs.values():                       # every tuned setting exists in the versioned defaults
        config = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text())
        assert evolve.get_path(config, knob.setting) is not None, knob.setting


def test_knob_outside_the_whitelist_is_refused(tmp_path):
    path = tmp_path / "knobs.yaml"
    path.write_text(yaml.safe_dump({"knobs": {"perm": {"setting": "agent.permissions.run_shell", "values": ["auto", "ask"]}}}))
    with pytest.raises(ValueError, match="whitelist"):
        evolve.load_knobs(path)
    with pytest.raises(ValueError, match="unknown knob"):
        evolve.load_knobs(knobs_file(tmp_path), only=["nope"])


def test_overlay_mutation_and_crossover(tmp_path):
    knobs = evolve.load_knobs(knobs_file(tmp_path))
    base = {"verification": "standard", "recitation": 8, "temperature": 0.5}
    overlay = evolve.overlay_of({"verification": "thorough", "temperature": 0.3}, knobs)
    assert overlay == {"agent": {"verification": "thorough", "coding_options": {"temperature": 0.3}}}
    assert evolve.variant_id({}) == evolve.BASE
    assert evolve.variant_id({"a": 1}) == evolve.variant_id({"a": 1}) != evolve.variant_id({"a": 2})
    rng = random.Random(1)
    for _ in range(50):
        child = evolve.mutate({}, knobs, base, rng)
        assert child and all(child[name] != base[name] for name in child)     # never a no-op knob in a variant
        assert all(child[name] in knobs[name].values for name in child)
    mixed = evolve.crossover({"verification": "light"}, {"recitation": 0}, random.Random(3))
    assert set(mixed) <= {"verification", "recitation"}


# --------------------------------------------------------------------------- statistics


def test_summary_reports_variance_time_and_tokens():
    data = rows({"a": [True, False], "b": [True, True]}, seconds=50)
    summary = evolve.summarize(data)
    assert summary["pass_rate"] == 0.75 and summary["repeats"] == 2 and summary["tasks"] == 2
    assert summary["pass_std"] == pytest.approx(0.25)     # repeat 1: 100%, repeat 2: 50%
    assert summary["median_s"] == 50 and summary["mean_tokens"] == 1200


def test_bootstrap_guard_verdicts():
    tasks = [f"t{i}" for i in range(8)]
    base = rows({t: [False, False, True] for t in tasks})
    better = rows({t: [True, True, True] for t in tasks})
    same = rows({t: [False, True, False] for t in tasks})
    worse = rows({t: [False, False, False] for t in tasks})
    faster = rows({t: [False, False, True] for t in tasks}, seconds=50)
    check = lambda variant: evolve.verdict(evolve.bootstrap_compare(base, variant, samples=500))   # noqa: E731
    assert check(better) == "better"
    assert check(same) == "no_gain"
    assert check(worse) == "worse"
    assert check(faster) == "no_gain"            # same noisy pass rate: the interval is too wide to call it equal
    stable_base = rows({t: [True, True, True] for t in tasks})
    stable_faster = rows({t: [True, True, True] for t in tasks}, seconds=50)
    assert evolve.verdict(evolve.bootstrap_compare(stable_base, stable_faster, samples=500)) == "faster"
    slower = rows({t: [True, True, True] for t in tasks}, seconds=95)
    assert evolve.verdict(evolve.bootstrap_compare(stable_base, slower, samples=500)) == "no_gain"   # < 10% faster
    single = rows({t: [True] for t in tasks})
    assert evolve.verdict(evolve.bootstrap_compare(rows({t: [False] for t in tasks}), single)) == "insufficient"
    comparison = evolve.bootstrap_compare(base, better, samples=500)
    assert comparison["pass_lo"] > 0 and comparison["tasks"] == 8 and comparison["time_ratio"] == pytest.approx(1.0)


def test_runs_during_other_gpu_jobs_do_not_count_for_time():
    base = rows({"a": [True, True]}, seconds=100)
    variant = rows({"a": [True, True]}, seconds=10)
    for row in variant:
        row["gpu_busy"] = True
    assert evolve.bootstrap_compare(base, variant, samples=100)["time_ratio"] is None


# --------------------------------------------------------------------------- search


def make_evolver(tmp_path, runner, budget=None, search=None):
    knobs = evolve.load_knobs(knobs_file(tmp_path))
    base = {"verification": "standard", "recitation": 8, "temperature": 0.5}
    store = evolve.Store(tmp_path / "session")
    search = search or evolve.SearchConfig(population=4, generations=2, eta=2, min_repeats=1, max_repeats=4, seed=7)
    return evolve.Evolver(store, knobs, base, runner, search, budget or evolve.Budget(10_000, 100, len(TASKS)),
                          log=lambda _: None)


def test_successive_halving_finds_the_good_variant_and_measures_the_baseline(tmp_path):
    runner = FakeRunner()
    evolver = make_evolver(tmp_path, runner)
    evolver.run()
    store = evolver.store
    assert store.repeats_done(evolve.BASE) == 4                   # the baseline reaches the top rung
    repeats = sorted(store.repeats_done(v) for v in evolver.variants if v != evolve.BASE)
    assert repeats[0] < repeats[-1] == 4                          # eliminated candidates got fewer repeats
    lines = evolve.evaluate_variants(store, evolver.variants, {"samples": 300, "confidence": 0.95, "seed": 0,
                                                               "min_repeats": 2, "pass_tolerance": 0.05,
                                                               "min_speedup": 0.1})
    winner = evolve.pick_winner(lines)
    if any(evolver.variants[v].get("verification") == "thorough" for v in evolver.variants):
        assert winner is not None and winner["changes"].get("verification") == "thorough"
        assert winner["verdict"] == "better"


def test_budget_stops_cleanly_and_a_second_invocation_resumes(tmp_path):
    runner = FakeRunner()
    evolver = make_evolver(tmp_path, runner, budget=evolve.Budget(max_task_runs=len(TASKS) * 5, max_hours=100,
                                                                  task_count=len(TASKS)))
    evolver.run()
    assert "task-run budget" in evolver.stopped
    done = evolver.store.task_runs()
    assert done <= len(TASKS) * 5
    # resume: same seed and records, bigger budget; recorded evaluations are not run again
    resumed_runner = FakeRunner()
    resumed = make_evolver(tmp_path, resumed_runner)
    resumed.run()
    assert not resumed.stopped
    first_calls = {vid for vid, _ in runner.calls}
    for vid, _ in resumed_runner.calls[:1]:
        assert vid not in first_calls or resumed.store.repeats_done(vid) > 1
    total_repeats_first = sum(n for _, n in runner.calls)
    assert sum(n for _, n in resumed_runner.calls) + total_repeats_first == \
        sum(resumed.store.repeats_done(v) for v in resumed.variants)


def test_time_budget_uses_the_measured_run_time(tmp_path):
    runner = FakeRunner()
    evolver = make_evolver(tmp_path, runner, budget=evolve.Budget(max_task_runs=10_000, max_hours=0.01,
                                                                  task_count=len(TASKS)))
    evolver.run()                                             # 6 tasks x 300 s default estimate > 36 s
    assert "time budget" in evolver.stopped and runner.calls == []


# --------------------------------------------------------------------------- CLI, report, proposal, apply


@pytest.fixture()
def config_dir(tmp_path, monkeypatch):
    config = {"server": {"engine_port": 1}, "agent": {"verification": "standard", "recitation_every_steps": 8,
                                                      "coding_options": {"temperature": 0.5}}}
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "settings.yaml").write_text(yaml.safe_dump(config))
    (folder / "settings.local.yaml").write_text("# my machine\nagent:\n  python_executable: /opt/py\n")
    monkeypatch.setenv("CARLEGID_CONFIG", str(folder / "settings.yaml"))
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    return folder


def run_main(tmp_path, *extra, runner=None):
    runner = runner or FakeRunner()
    code = evolve.main(["--session", "s1", "--suite", "v2", "--task", "01", "--knobs-file", str(knobs_file(tmp_path)),
                        "--population", "4", "--max-repeats", "4", "--bootstrap", "300", "--max-task-runs", "100000",
                        *extra], runner_factory=lambda **_: runner, evolve_dir=tmp_path / "evolve")
    return code, runner


def test_main_writes_report_and_proposal_but_never_applies(tmp_path, config_dir, capsys):
    before = (config_dir / "settings.local.yaml").read_text()
    code, runner = run_main(tmp_path, "--seed", "3")
    assert code == 0 and runner.calls
    session = tmp_path / "evolve" / "s1"
    report = (session / "report.md").read_text()
    assert "| variant |" in report and "base" in report and "pass sd" in report
    assert (config_dir / "settings.local.yaml").read_text() == before          # never automatic
    records = [json.loads(line) for line in (session / "evaluations.jsonl").read_text().splitlines()]
    assert records and all(r["freeze_memory"] for r in records)
    # a second identical invocation runs nothing new (resumed from the records)
    code, again = run_main(tmp_path, "--seed", "3")
    assert code == 0 and again.calls == []
    if (session / "proposal.yaml").exists():
        proposal = yaml.safe_load((session / "proposal.yaml").read_text())
        assert "Recommendation" in report and "--apply" in report
        assert (session / "settings.local.diff").read_text().startswith("--- a/settings.local.yaml")
        # --apply: backup + merged local settings, the machine values kept
        assert evolve.main(["--session", "s1", "--apply"], evolve_dir=tmp_path / "evolve") == 0
        merged = yaml.safe_load((config_dir / "settings.local.yaml").read_text())
        assert merged["agent"]["python_executable"] == "/opt/py"
        for path in evolve._leaf_paths(proposal):
            assert evolve.get_path(merged, path) == evolve.get_path(proposal, path)
        backups = list(config_dir.glob("settings.local.yaml.bak-*"))
        assert len(backups) == 1 and backups[0].read_text() == before
        # the applied values are the new baseline: the old session no longer matches it
        assert run_main(tmp_path, "--seed", "3")[0] == 2


def test_session_with_other_settings_is_refused(tmp_path, config_dir):
    assert run_main(tmp_path)[0] == 0
    code, _ = run_main(tmp_path, "--seed", "99")
    assert code == 2


def test_apply_refuses_without_proposal_or_outside_the_whitelist(tmp_path, config_dir):
    session = tmp_path / "evolve" / "s2"
    session.mkdir(parents=True)
    assert evolve.main(["--session", "s2", "--apply"], evolve_dir=tmp_path / "evolve") == 2
    (session / "proposal.yaml").write_text(yaml.safe_dump({"agent": {"permissions": {"run_shell": "auto"}}}))
    assert evolve.main(["--session", "s2", "--apply"], evolve_dir=tmp_path / "evolve") == 2
    assert "permissions" not in (config_dir / "settings.local.yaml").read_text()


def test_dry_run_and_list_knobs_run_nothing(tmp_path, config_dir, capsys):
    code, runner = run_main(tmp_path, "--dry-run")
    out = capsys.readouterr().out
    assert code == 0 and runner.calls == [] and "Generation 1 candidates" in out and "Upper bound" in out
    assert not (tmp_path / "evolve" / "s1").exists()
    assert evolve.main(["--list-knobs", "--knobs-file", str(knobs_file(tmp_path))]) == 0
    assert "agent.verification" in capsys.readouterr().out


def test_reserved_bench_arguments_are_refused(tmp_path, config_dir):
    code, _ = run_main(tmp_path, "--bench-arg=--no-freeze-memory")
    assert code == 2
    code, _ = run_main(tmp_path, "--bench-arg=--allow-busy-gpu")
    assert code == 2


def test_staging_config_isolates_the_engine(tmp_path):
    config = {"server": {"engine_port": 8770, "interface_port": 8771, "lan_access": True},
              "paths": {"data_dir": "data"}, "agent": {"verification": "standard"},
              "integrations": {"telegram": {"enabled": True}, "email": {"enabled": True}},
              "editor_completion": {"enabled": True}}
    staged = evolve.staging_config(config, {"agent": {"verification": "thorough"}}, 9001, 9002, tmp_path / "d")
    assert staged["server"]["engine_port"] == 9001 and staged["server"]["lan_access"] is False
    assert staged["paths"]["data_dir"] == str(tmp_path / "d")
    assert staged["agent"]["verification"] == "thorough"
    assert staged["integrations"]["telegram"]["enabled"] is False and staged["integrations"]["email"]["enabled"] is False
    assert staged["editor_completion"]["enabled"] is False
    assert config["server"]["engine_port"] == 8770                 # the live configuration is not modified


def test_staging_runner_refuses_when_the_bench_refuses(tmp_path, monkeypatch):
    """The bench's busy-GPU refusal (exit code 2) stops the search instead of recording failures."""
    calls = []

    class FakeProcess:
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            calls.append("terminate")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(evolve.subprocess, "Popen", lambda *a, **k: FakeProcess())
    monkeypatch.setattr(evolve.subprocess, "run", lambda command, **k: type("R", (), {"returncode": 2})())
    monkeypatch.setattr(evolve.StagingBenchRunner, "_wait_ready", lambda self, *a: None)
    config = tmp_path / "settings.yaml"
    config.write_text(yaml.safe_dump({"server": {"engine_port": 1}, "paths": {"data_dir": "data"}}))
    runner = evolve.StagingBenchRunner(tmp_path / "session", config, ["--suite", "v2"], log=lambda _: None)
    with pytest.raises(evolve.BenchRefused):
        runner.run("base", {}, 1)
    assert calls == ["terminate"]                                   # the staging engine is always stopped
    staged = yaml.safe_load(next((tmp_path / "session" / "staging").glob("*/settings.yaml")).read_text())
    assert staged["server"]["engine_port"] != 1


# --------------------------------------------------------------------------- prompt fragment setting


def test_coding_prompt_fragment_in_the_stable_coding_prompt_only_when_chosen(tmp_path):
    from engine.agents.prompts.prompt_fragments import coding_fragment_section, load_fragments
    from engine.agents.prompts.prompts import CODING_MODE, PromptContext, build_orchestrator_prompt

    assert coding_fragment_section("") == "" and coding_fragment_section("does-not-exist") == ""
    assert set(load_fragments()) >= {"test_first", "minimal_diff", "root_cause", "read_callers", "self_review",
                                     "conventions_first"}
    section = coding_fragment_section("minimal_diff")
    assert section.startswith("## Additional coding guidance") and len(section) < 400
    ctx = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path,
               computer_access=True, coding_task=True)
    plain = build_orchestrator_prompt(PromptContext(**ctx)).stable
    chosen = build_orchestrator_prompt(PromptContext(**ctx, coding_fragment=section)).stable
    assert section not in plain and section in chosen
    assert chosen.index(CODING_MODE) < chosen.index(section)
    too_long = tmp_path / "fragments.yaml"
    too_long.write_text(yaml.safe_dump({"long": "x " * 400, "ok": "short text"}))
    assert set(load_fragments(too_long)) == {"ok"}
