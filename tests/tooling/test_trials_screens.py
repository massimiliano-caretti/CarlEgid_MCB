"""
The switch screens and verdicts of scripts/trials (owner 2026-12-11), with fakes only: no engine, no staging copy, no
model, no GPU. The pre-registered decision rule, the joint rule of the coding copies, the staging copies of each
group, a group run with fake copies and runners (shared controls, a copy that does not start, the slot), the verdict
file and its plain words, the judge's calibration, the benches' verdict rules, the runner's verdict lines, agent A's
guarded CPU plan, the preparation, adopt.py's dry-run and the coverage file.
"""

from __future__ import annotations

import importlib
import json
import types
from pathlib import Path

import pytest
import yaml

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials", "bench")
import run_all  # noqa: E402
import screen_runner as sr  # noqa: E402
import screen_samples  # noqa: E402
import screens as sc  # noqa: E402
import supervise  # noqa: E402
import trial_collect as collect  # noqa: E402
import trial_gpu_benches as gpu  # noqa: E402
import trial_judges as judges  # noqa: E402
import trial_latency as latency  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_training_switches as training  # noqa: E402
import verdicts as vd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
GROUPS = ("chat", "code", "engine", "media")
WORDS = sc.Check("metric", "words")
SHORT = sc.Check("max_words", 5)


# --------------------------------------------------------------------------- #
# The pre-registered rule
# --------------------------------------------------------------------------- #

def test_adopt_needs_a_gain_on_the_probe_and_no_worse_control():
    probe_off, probe_on = {"text": "uno due tre quattro cinque sei sette"}, {"text": "uno due"}
    control = (SHORT, {"text": "ciao"}, {"text": "ciao a te"})
    assert sc.decide(SHORT, probe_off, probe_on, [control])[0] == "adopt"
    worse = (SHORT, {"text": "ciao"}, {"text": "uno due tre quattro cinque sei"})
    verdict, reason = sc.decide(SHORT, probe_off, probe_on, [worse])
    assert verdict == "keep_off" and "control worse" in reason
    assert sc.decide(SHORT, probe_on, probe_on, [control])[0] == "keep_off"                  # no gain


def test_an_error_or_a_missing_run_never_adopts():
    good = {"text": "uno"}
    verdict, reason = sc.decide(SHORT, {"text": "a b c d e f g"}, {**good, "error": "boom"}, [])
    assert verdict == "keep_off" and "boom" in reason
    assert sc.decide(SHORT, None, good, [])[0] == "not_measured"
    assert sc.decide(SHORT, good, good, [(SHORT, good, None)])[0] == "not_measured"
    assert sc.decide(sc.Check("judge", "q"), {"text": "x"}, {"text": "y"}, [])[0] == "not_measured"   # unscored


def test_a_metric_needs_its_margin_in_its_direction():
    tokens = sc.Check("metric", "prompt_tokens")
    assert sc.better(tokens, 1000, 850) and not sc.better(tokens, 1000, 950)
    assert sc.not_worse(tokens, 1000, 1080) and not sc.not_worse(tokens, 1000, 1200)
    assert sc.better(WORDS, 100, 80) and not sc.better(WORDS, 100, 120)


def test_resolved_time_counts_resolution_first_then_seconds():
    check = sc.Check("metric", "resolved_time")
    solved_slow, solved_fast, unsolved = (sc.resolved_time(True, 120), sc.resolved_time(True, 90),
                                          sc.resolved_time(False, 30))
    assert sc.better(check, unsolved, solved_slow) and sc.better(check, solved_slow, solved_fast)
    assert not sc.better(check, solved_fast, sc.resolved_time(True, 85))                # under the margin
    assert not sc.not_worse(check, solved_fast, unsolved)                               # lost a resolution
    assert sc.not_worse(check, unsolved, sc.resolved_time(False, 300))                  # both unresolved
    assert not sc.not_worse(check, solved_fast, sc.resolved_time(True, 90 * 1.3))       # 2.5 margins slower


def test_the_joint_rule_adopts_only_with_a_gain_and_no_loss():
    assert sc.joint([("adopt", "probe gain"), ("keep_off", "probe: no gain")])[0] == "adopt"
    assert sc.joint([("adopt", "probe gain"), ("keep_off", "control worse: x")])[0] == "keep_off"
    assert sc.joint([("adopt", "g"), ("not_measured", "copy did not start")])[0] == "not_measured"
    assert sc.joint([("keep_off", "no gain")])[0] == "keep_off"


def test_scores_read_language_tools_and_events():
    run = {"text": "Il gatto è sul tavolo e non si muove", "tools": ["web_search"], "events": ["token", "done"]}
    assert sc.score(sc.Check("language", "it"), run) == 1.0 and sc.score(sc.Check("language", "en"), run) == 0.0
    assert sc.score(sc.Check("tool", "web_search"), run) == 1.0 and sc.score(sc.Check("no_tool", "web_search"), run) == 0
    assert sc.score(sc.Check("event", "agent_update|done"), run) == 1.0
    assert sc.score(sc.Check("all", (sc.Check("present", "gatto"), sc.Check("absent", "cane"))), run) == 1.0
    assert sc.code_lines("x\n```py\na = 1\nb = 2\n```\n") == 2


# --------------------------------------------------------------------------- #
# The groups and their staging copies
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("group", GROUPS)
def test_every_group_plans_its_copies_without_conflicts(group):
    module = importlib.import_module(f"screens_{group}")
    assert sc.conflicts(module.SCREENS) == []
    names = [screen.switch for screen in module.SCREENS] + [item.switch for item in module.NOT_TRIALLED]
    assert len(names) == len(set(names))
    assert {item.kind for item in module.NOT_TRIALLED} <= {"deployer", "retired", "cannot_trigger", "dependency",
                                                          "elsewhere"}
    copies = sc.plan_copies(module.SCREENS, module.BASE, module.JOINT)
    assert copies[0].name == "off" and all(f"{s.switch}=" not in " ".join(copies[0].settings)
                                           for s in module.SCREENS if not s.fields_arm)
    for screen in module.SCREENS:
        assert screen.probe.check.kind in sc.BOOLEAN + ("metric", "all", "any"), screen.switch
        on = next(copy for copy in copies if copy.name == screen.copy)
        assert all(item in on.settings for item in screen.requires), screen.switch


def test_a_dependent_switch_runs_with_its_prerequisite_on_in_both_arms():
    import screens_chat as chat
    copies = {copy.name: copy for copy in sc.plan_copies(chat.SCREENS, chat.BASE, chat.JOINT)}
    dependents = [s for s in chat.SCREENS if s.requires and not s.fields_arm]
    assert dependents
    for screen in dependents:
        assert all(item in copies[screen.off_copy].settings for item in screen.requires)
        assert f"{screen.switch}={screen.on}" not in copies[screen.off_copy].settings


def test_the_dry_count_starts_nothing_and_shares_runs():
    copies, runs = sr.planned_runs(importlib.import_module("screens_code"))
    assert copies == 4 and runs < len(importlib.import_module("screens_code").SCREENS)  # the joint tasks are shared


def fake_group(**extra) -> types.SimpleNamespace:
    control = sc.Probe("control?", SHORT)
    screens = (sc.Screen("a.one", "true", sc.Probe("p1", SHORT), "c1"),
               sc.Screen("a.two", "auto", sc.Probe("p2", SHORT), "c2"),
               sc.Screen("a.three", "true", sc.Probe("p3", SHORT), "c3"))
    base = dict(SCREENS=screens, BASE=("base.x=1",), JOINT=(), CONTROLS=(control,),
                NOT_TRIALLED=(sc.NotTrialled("a.deploy", "deployer", "the owner's choice of network"),))
    return types.SimpleNamespace(**{**base, **extra})


class FakeCopy:
    def __init__(self, name, settings, log, fail=""):
        self.name, self.settings, self.log, self.fail = name, settings, log, fail

    def start(self):
        self.log.append(("start", self.name))
        return self.fail

    def stop(self):
        self.log.append(("stop", self.name))


def test_a_group_runs_each_copy_once_and_writes_one_verdict_per_switch():
    module, log, calls = fake_group(), [], []

    def runner(copy):
        def run(probe, fields, checks):
            calls.append((copy.name, probe.message))
            if probe.message == "control?":
                return {"text": "ok"}
            on = "-" in copy.name or copy.name.startswith("c")
            return {"text": "si" if on and probe.message != "p2" else "uno due tre quattro cinque sei"}
        return run

    result = sr.run_group(module, lambda name, settings: FakeCopy(name, settings, log, "port taken" if name == "c3"
                                                                    else ""), runner, log=lambda line: None)
    assert [item for item in log if item[0] == "start"] == [("start", "off"), ("start", "c1"), ("start", "c2"),
                                                            ("start", "c3")]
    assert result.copies_started == 3 and result.failed == {"c3": "port taken"}
    assert calls.count(("off", "control?")) == 1                          # a shared control: once per copy
    rows = {row["switch"]: row for row in sr.decide_group(module, result, "screens-x", True, "x.runs.json")}
    assert rows["a.one"]["verdict"] == "adopt" and rows["a.one"]["value"] == "true"
    assert rows["a.two"]["verdict"] == "keep_off"
    assert rows["a.three"]["verdict"] == "not_measured" and "port taken" in rows["a.three"]["reason"]
    assert rows["a.deploy"]["verdict"] == "not_measured" and rows["a.deploy"]["reason"].startswith("deployer:")


def test_a_joint_copy_gives_every_switch_the_copy_verdict():
    probe, control = sc.Probe("task", sc.Check("metric", "resolved_time"), task="m01"), sc.Probe(
        "ctl", sc.Check("metric", "resolved_time"), task="m05")
    screens = tuple(sc.Screen(f"k.{n}", "true", probe, "k1", controls=(control,)) for n in ("a", "b"))
    module = types.SimpleNamespace(SCREENS=screens, BASE=(), JOINT=("k1",), CONTROLS=(), NOT_TRIALLED=())

    def runner(copy):
        def run(probe_, fields, checks):
            passed = copy.name == "k1" or probe_.task == "m05"
            return {"resolved_time": sc.resolved_time(passed, 60)}
        return run

    result = sr.run_group(module, lambda name, settings: FakeCopy(name, settings, []), runner, log=lambda line: None)
    assert len(result.runs) == 4                                          # one task per arm, shared by both screens
    rows = sr.decide_group(module, result, "screens-code", True, "")
    assert {row["verdict"] for row in rows} == {"adopt"} and "screened together with k.b" in rows[0]["reason"]


def test_the_slot_stops_new_runs_and_their_screens_are_not_measured():
    module, clock = fake_group(), {"now": 0.0}

    def runner(copy):
        def run(probe, fields, checks):
            clock["now"] += 100
            return {"text": "ok"}
        return run

    result = sr.run_group(module, lambda name, settings: FakeCopy(name, settings, []), runner,
                          log=lambda line: None, clock=lambda: clock["now"], slot_s=350)
    assert result.late and result.copies_started < 4
    rows = {row["switch"]: row["verdict"] for row in sr.decide_group(module, result, "t", True, "")}
    assert rows["a.three"] == "not_measured"


def test_a_judged_screen_waits_for_a_valid_judge():
    probe = sc.Probe("p", sc.Check("judge", "Is it ironic?"))
    module = types.SimpleNamespace(SCREENS=(sc.Screen("j.one", "true", probe, "c1"),), BASE=(), JOINT=(),
                                   CONTROLS=(), NOT_TRIALLED=())
    result = sr.run_group(module, lambda name, settings: FakeCopy(name, settings, []),
                          lambda copy: lambda p, f, c: {"text": copy.name}, log=lambda line: None)
    sr.judge_runs(module, result, lambda q, m, text, tools: text == "c1", True)
    assert sr.decide_group(module, result, "t", True, "")[0]["verdict"] == "adopt"
    assert sr.decide_group(module, result, "t", False, "")[0]["verdict"] == "not_measured"


def test_the_coding_probe_maps_request_fields_to_bench_flags(tmp_path):
    runner = sr.CodeRunner("http://127.0.0.1:8783", {}, "qwen3.5:9b", tmp_path, 150)
    command = runner.command(sc.Probe("", sc.Check("metric", "resolved_time"), task="m01_clamp_order",
                                      scenario="delegation"), {"blueprints": True, "best_of_n": False}, "x")
    assert command[command.index("--task") + 1] == "m01_clamp_order" and "--scenario" in command
    assert command[command.index("--blueprints") + 1] == "on" and ":877" not in " ".join(command)
    assert sr.parse_yes_no("Yes.") is True and sr.parse_yes_no("**No**") is False and sr.parse_yes_no("maybe") is None


# --------------------------------------------------------------------------- #
# The verdict file
# --------------------------------------------------------------------------- #

def test_the_verdict_file_keeps_one_line_per_switch_and_trial(tmp_path):
    with pytest.raises(ValueError):
        vd.row("x", "t", "maybe", "")
    vd.replace_trial(tmp_path, "t1", [vd.row("a", "t1", "adopt", "LAB-2c rule: gain"),
                                         vd.row("b", "t1", "keep_off", "LAB-2c rule: no")])
    vd.replace_trial(tmp_path, "t2", [vd.row("c", "t2", "not_measured", "skipped: x")])
    vd.replace_trial(tmp_path, "t1", [vd.row("a", "t1", "keep_off", "LAB-2c rule: rerun")])          # --rerun replaces
    rows = vd.read(tmp_path)
    assert [(row["switch"], row["verdict"]) for row in rows] == [("c", "not_measured"), ("a", "keep_off")]
    assert all(set(vd.FIELDS) <= set(row) for row in rows)
    lines = (tmp_path / vd.FILE).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and all(json.loads(line)["trial"] in ("t1", "t2") for line in lines)


def test_complete_fills_every_covered_switch_and_plain_words_summarise(tmp_path):
    found = [vd.row("a", "t", "adopt", "LAB-2c rule: gain", value="auto")]
    rows = vd.complete("t", ("a", "b"), found, "the trial was stopped: its cap")
    assert [(row["switch"], row["verdict"]) for row in rows] == [("a", "adopt"), ("b", "not_measured")]
    words = vd.plain_words(rows)
    assert "1 to switch on" in words[0] and "a = auto" in words[1] and "b" in words[2]


# --------------------------------------------------------------------------- #
# The judge and the benches' rules
# --------------------------------------------------------------------------- #

def test_the_judge_is_valid_only_with_kappa_and_every_answer():
    assert judges.kappa([(True, True), (False, False)]) == 1.0 and judges.kappa([]) is None
    assert judges.kappa([(True, False), (False, True)]) < 0
    items = [json.loads(line) for line in (ROOT / "eval" / "trials" / "judge_calibration.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    assert len(items) == 20 and {item["label"] for item in items} == {True, False}
    perfect = judges.calibrate(items, lambda q, m, a, t: next(i["label"] for i in items if i["answer"] == a))
    assert perfect["screens_judge_valid"] and perfect["screens_judge_kappa"] == 1.0
    assert not judges.calibrate(items, lambda q, m, a, t: True)["screens_judge_valid"]
    assert not judges.calibrate(items, lambda q, m, a, t: None)["screens_judge_valid"]


def test_the_present_world_rule_needs_no_miss_and_fewer_false_alarms():
    good = {"judge": {"missed": 0, "false_alarm_rate": 0.0}, "word_rule": {"false_alarm_rate": 0.84}}
    assert judges.present_world_verdict(good)["verdict"] == "adopt"
    missed = {"judge": {"missed": 1, "false_alarm_rate": 0.1}, "word_rule": {"false_alarm_rate": 0.84}}
    assert judges.present_world_verdict(missed)["verdict"] == "keep_off"
    assert judges.present_world_verdict(None, "no set")["verdict"] == "not_measured"


def test_the_gpu_benches_rules():
    assert gpu.compile_verdict({"bucket": {"tokens_per_s": 100}, "compile": {"tokens_per_s": 104, "loss_ok": True}},
                               "e")["verdict"] == "adopt"
    assert gpu.compile_verdict({"bucket": {"tokens_per_s": 100}, "compile": {"tokens_per_s": 101, "loss_ok": True}},
                               "e")["verdict"] == "keep_off"
    stt = {"results": [{"engine": "parakeet", "wer": 0.10, "rtf": 0.05}, {"engine": "faster-whisper-large-v3",
                                                                          "wer": 0.12, "rtf": 0.3},
                       {"engine": "faster-whisper-small", "wer": 0.2, "rtf": 0.1}]}
    row = gpu.parakeet_verdict(stt, "e")
    assert row["verdict"] == "adopt" and row["value"] == "both"
    assert gpu.parakeet_verdict({"results": []}, "e")["verdict"] == "not_measured"
    assert gpu.speculation_verdict("- faster\nDecision: keep it OFF\n", "e")["verdict"] == "keep_off"
    assert gpu.speculation_verdict("Decision: switch llamacpp.speculation_per_turn ON", "e")["verdict"] == "adopt"
    assert gpu.frame_labels_verdict({"summary": {"decision": "ON", "on_better": 2, "on_worse": 0}}, "e")[
        "verdict"] == "adopt"
    assert gpu.nf4_verdict({"verdicts": {"INF-9": "KEEP", "ratio": 0.95}}, "e")["verdict"] == "adopt"
    assert gpu.nf4_verdict({}, "e")["verdict"] == "not_measured"


def test_the_training_and_latency_rules():
    off, on = {"finished": True, "seconds": 100, "loss": 1.0}, {"finished": True, "seconds": 85, "loss": 1.03}
    assert training.packing_verdict(off, on, "e")["verdict"] == "adopt"
    assert training.packing_verdict(off, {**on, "loss": 1.2}, "e")["verdict"] == "keep_off"
    assert training.packing_verdict({"finished": False}, on, "e")["verdict"] == "not_measured"
    grpo_on = {"finished": True, "seconds": 70, "loss": 0.3}
    assert training.grpo_verdict({"finished": True, "seconds": 100, "loss": 0.25}, grpo_on, "e")["verdict"] == "adopt"
    cell = lambda idle, busy: {"one_line/idle": {"total_p90": idle}, "one_line/coding_busy": {"total_p90": busy}}  # noqa: E731
    assert latency.verdict(cell(2.0, 30.0), cell(2.1, 5.0), "e")["verdict"] == "adopt"
    assert latency.verdict(cell(2.0, 30.0), cell(2.5, 5.0), "e")["verdict"] == "keep_off"   # idle 25 % slower
    assert latency.verdict({}, cell(2.0, 5.0), "e")["verdict"] == "not_measured"
    assert latency.run_name("d", "lane_on", latency.RUNS) == "trials-d-lane_on-reduced"     # the runner's 3 runs
    assert latency.run_name("d", "lane_on", latency.FULL_RUNS) == "trials-d-lane_on"         # --runs 30: the claim


# --------------------------------------------------------------------------- #
# The runner's verdict lines
# --------------------------------------------------------------------------- #

def judging(trial_id: str, switches: tuple, verdicts: str = "file", **extra) -> plan.Trial:
    return plan.Trial(trial_id, "X", trial_id, plan.GPU, 10, 5, "", lambda c: ["fake", "1"], switches=switches,
                      verdicts=verdicts, **extra)


def test_the_bench_readers_turn_their_rules_into_verdicts(tmp_path):
    ctx = plan.Ctx(out=tmp_path, work=tmp_path)
    lines = [{"backend": "carlegid", "technique": "", "verdict": ""},
             {"backend": "carlegid", "technique": "compact_rows", "verdict": "keep"},
             {"backend": "carlegid_triton", "technique": "step_report", "verdict": "error"}]
    (tmp_path / "pc51-techniques.bench.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")
    rows = collect.trial_verdicts(judging("pc51-techniques", tuple(collect.PC51_SWITCHES.values()), "pc51"), ctx,
                                  "passed", "")
    found = {row["switch"]: row["verdict"] for row in rows}
    assert found["mlresearch.training_compact_rows"] == "adopt"
    assert found["mlresearch.training_step_report"] == "keep_off"
    assert found["mlresearch.training_precise_loss"] == "not_measured"
    (tmp_path / "inf7-decode.bench.json").write_text(json.dumps({"verdicts": {"INF-7": "DROP", "INF-8": "KEEP"}}),
                                                     encoding="utf-8")
    rows = collect.verdicts_inf7(judging("inf7-decode", ()), ctx)
    assert [(row["switch"], row["verdict"]) for row in rows] == [("steering.decode_loop", "keep_off"),
                                                                 ("steering.decode_int4", "keep_off")]
    live = {"summary": {"cold": {"median_ttft_s": 9.0}, "prewarm": {"median_ttft_s": 1.5}},
            "rows": [{"arm": "prewarm", "prewarm": {"state": "loading"}}]}
    (tmp_path / "pc24-editor-live.bench.json").write_text(json.dumps(live), encoding="utf-8")
    assert collect.verdicts_editor_live(judging("pc24-editor-live", ()), ctx)[0]["verdict"] == "adopt"
    live["rows"].append({"arm": "prewarm", "prewarm": {"state": "skipped"}})
    (tmp_path / "pc24-editor-live.bench.json").write_text(json.dumps(live), encoding="utf-8")
    assert collect.verdicts_editor_live(judging("pc24-editor-live", ()), ctx)[0]["verdict"] == "keep_off"


def test_the_visual_proof_adopts_frontend_qa_only_with_every_check(tmp_path):
    ctx = plan.Ctx(out=tmp_path, work=tmp_path)
    item = judging("pc8-proof-live", ("agent.frontend_qa",), "proof_live")
    checks = {"A.after_passes": {"ok": True}, "B.before_fails": {"ok": True}, "B.after_passes": {"ok": True}}
    ctx.facts(item.id).write_text(json.dumps({"numbers": {"checks": checks}}), encoding="utf-8")
    assert collect.verdicts_proof_live(item, ctx)[0]["verdict"] == "adopt"
    checks["B.after_passes"] = {"ok": None, "detail": "no headless browser"}
    ctx.facts(item.id).write_text(json.dumps({"numbers": {"checks": checks}}), encoding="utf-8")
    assert collect.verdicts_proof_live(item, ctx)[0]["verdict"] == "not_measured"


def test_the_runner_writes_not_measured_for_a_skipped_trial_and_moves_a_trials_own(tmp_path):
    clock = {"now": 0.0}
    budget = supervise.Budget(5 * 3600, clock=lambda: clock["now"])

    class Sup:
        abort = types.SimpleNamespace(set=lambda: None)

        def wait_free(self, counts_in_budget=False, cool_c=0):
            return 0.0

        def run(self, command, env, cwd, log, cap_s, pause, engine, gpu):
            vd.write_trial(tmp_path / "out", "own", [vd.row("s.one", "own", "adopt", "LAB-2c rule: gain")])
            return types.SimpleNamespace(exit_code=0, stopped="", yielded=0,
                                         as_dict=lambda: {"active_s": 60.0, "paused_s": 0.0, "pauses": []})

    ctx = plan.Ctx(out=tmp_path / "out", work=tmp_path / "work")
    trials = [judging("own", ("s.one", "s.two")), judging("needs", ("s.three",), needs=("model",))]
    runner = run_all.Runner(ctx, trials, {"model": {"ok": False}}, budget, Sup(), parallel=False,
                            log=lambda text: None)
    runner.run()
    rows = {row["switch"]: row for row in vd.read(ctx.out)}
    assert rows["s.one"]["verdict"] == "adopt" and rows["s.two"]["verdict"] == "not_measured"
    assert rows["s.three"]["verdict"] == "not_measured" and "skipped" in rows["s.three"]["reason"]
    assert "## Switches" in (ctx.out / "SUMMARY.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Agent A's CPU plan, the preparation, adopt.py, the coverage file
# --------------------------------------------------------------------------- #

def test_agent_as_plan_is_optional_and_its_trials_join_their_lanes():
    def missing(name):
        raise ModuleNotFoundError(f"No module named {name!r}")

    cpu, gpu_extra, module, note = run_all.load_cpu_extra(missing)
    assert cpu == gpu_extra == () and module is None and "not in this plan" in note
    assert run_all.staging_sets(None) == run_all.STAGING_SETS and run_all.cleanup_extra(None) == []
    one = plan.Trial("matrix-standin", "A", "t", plan.CPU, 5, 3, "", lambda c: ["fake", "1"], needs=("matrix_image",))
    shared = plan.Trial("gpu-thing", "A", "t", plan.GPU, 5, 3, "", lambda c: ["fake", "1"], staging=True)
    fake = types.SimpleNamespace(cpu_trials=lambda: (one,), gpu_trials=lambda: (shared,),
                                 SKIP_TEXT={"matrix_image": "pull it with --prepare"}, STAGING_SETS=("a.b=true",),
                                 cleanup=lambda: ["left-1"])
    cpu, gpu_extra, module, note = run_all.load_cpu_extra(lambda name: fake)
    assert cpu == (one,) and gpu_extra == (shared,) and note.startswith("1 CPU and 1 GPU trial(s)")
    order = run_all.with_extra(plan.PLAN, cpu, gpu_extra)
    ids = [t.id for t in order]
    last_shared = max(index for index, t in enumerate(plan.PLAN) if t.staging and not t.own_staging)
    assert ids[last_shared + 1] == "gpu-thing" and ids[-1] == "matrix-standin"      # contiguous shared staging
    assert run_all.staging_sets(fake)[-1] == "a.b=true" and run_all.cleanup_extra(fake, log=lambda t: None) == ["left-1"]
    ctx = plan.Ctx(out=Path("o"), work=Path("w"), skip_text=dict(fake.SKIP_TEXT))
    assert plan.skip_reason(one, {}, ctx) == "pull it with --prepare"               # the global text is untouched
    assert "matrix_image" not in plan.SKIP_TEXT
    checks = run_all.extra_preconditions(types.SimpleNamespace(preconditions=lambda: {
        "matrix_image": {"ok": False, "detail": "the Matrix stand-in image"}}), None)
    assert checks["matrix_image"]["ok"] is False


def test_the_whole_plan_with_agent_as_trials_fits_the_five_hours():
    """Owner 2026-12-11: the GPU lane under 4 h 45 min at every cap (setup included), about 4 h expected; the CPU
    lane ends before the next trial that measures times."""
    import plan_cpu_extra as extra

    whole = run_all.with_extra(plan.PLAN, extra.cpu_trials(), extra.gpu_trials())
    times = plan.estimate(whole)
    assert times["max_min"] < plan.GPU_CAP_MIN and times["expected_min"] <= plan.GPU_EXPECTED_MIN
    assert times["cpu_expected_min"] <= times["cpu_window_min"] and times["cpu_max_min"] <= times["max_min"]
    gpu_ids = [t.id for t in whole if t.lane == plan.GPU]
    shared = [index for index, t in enumerate(whole) if t.lane == plan.GPU and t.staging and not t.own_staging]
    assert shared == list(range(shared[0], shared[-1] + 1)) and "gpu-artifact-list" in gpu_ids
    assert "interface.artifact_list_guess=true" in run_all.staging_sets(extra)
    # the media LoRA: quiet, at the end of the GPU lane (the CPU lane over), before the "if time remains" block
    later = [index for index, t in enumerate(whole) if t.if_time]
    media = next(index for index, t in enumerate(whole) if t.id == "gpu-media-lora")
    assert whole[media].quiet and media == later[0] - 1 and later == list(range(later[0], later[-1] + 1))
    # with the "if time remains" block, the expected run stays inside the 5-hour hard stop
    assert times["expected_min"] + times["if_time_expected_min"] < plan.TOTAL_CAP_MIN
    assert all(t.cap_min * 60 <= (plan.TOTAL_CAP_MIN - times["expected_min"]) * 60 for t in whole if t.if_time)


def test_the_preparation_makes_samples_and_calls_agent_as_step(tmp_path):
    ctx, calls = plan.Ctx(out=tmp_path / "o", work=tmp_path / "w"), []
    module = types.SimpleNamespace(prepare=lambda log: calls.append(log) or {"matrix": {"error": ""},
                                                                         "ldap": {"error": "no network"}})
    found = run_all.prepare(ctx, module, log=lambda text: None,
                            make_samples=lambda folder, python: {"a.mp4": "", "b.wav": "ffmpeg is not installed"},
                            make_gguf=lambda ctx, log: "")
    assert len(calls) == 1 and found["samples"]["why"] == "1 of 2 not made"
    assert found["cpu_extra"]["why"] == "ldap: no network" and found["yarn_gguf"]["why"] == ""
    assert all(row["seconds"] >= 0 for row in found.values())
    assert run_all.prepare(ctx, None, log=lambda text: None, make_samples=lambda folder, python: {},
                           make_gguf=lambda ctx, log: "")["cpu_extra"]["why"].startswith("absent")


def test_the_preparation_runs_only_the_steps_asked(tmp_path):
    ctx = plan.Ctx(out=tmp_path / "o", work=tmp_path / "w")
    boom = lambda *args, **kwargs: pytest.fail("a step that was not asked ran")  # noqa: E731
    assert run_all.prepare(ctx, None, log=lambda text: None, make_samples=boom, make_gguf=boom, steps=()) == {}
    found = run_all.prepare(ctx, None, log=lambda text: None, make_samples=boom, make_gguf=lambda ctx, log: "",
                            steps=("yarn_gguf",))
    assert list(found) == ["yarn_gguf"]


def test_adopt_runs_last_as_its_default_dry_run_only_when_present(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(run_all, "ADOPT", tmp_path / "adopt.py")
    assert run_all.adopt_dry_run(tmp_path, "python", run=seen.append, log=lambda text: None) is None and not seen
    (tmp_path / "adopt.py").write_text("", encoding="utf-8")
    run = lambda command, cwd: seen.append(command) or types.SimpleNamespace(returncode=0)  # noqa: E731
    assert run_all.adopt_dry_run(tmp_path, "python", run=run, log=lambda text: None) == 0
    assert seen[0][-1] == str(tmp_path) and "--apply" not in seen[0] and "--dry-run" not in seen[0]
    import adopt                                                             # it has no --dry-run flag: a dry run is
    with pytest.raises(SystemExit):                                         # its default, --apply writes
        adopt.main([str(tmp_path), "--dry-run"])


def test_the_samples_are_written_here_without_a_download(tmp_path):
    screen_samples.docx(tmp_path / "t.docx", True)
    import zipfile
    with zipfile.ZipFile(tmp_path / "t.docx") as package:
        body = package.read("word/document.xml").decode()
    assert "<w:ins" in body and "<w:del" in body and "90" in body
    screen_samples.text_pdf(tmp_path / "t.pdf")
    assert (tmp_path / "t.pdf").read_bytes().startswith(b"%PDF-1.4") and b"1240" in (tmp_path / "t.pdf").read_bytes()
    ran = []
    found = screen_samples.make_all(tmp_path / "s", "python", run=lambda command, **kw: ran.append(command) or
                                    types.SimpleNamespace(returncode=1, stdout="", stderr="x"))
    assert found["meeting_note.txt"] == "" and "sala B" in (tmp_path / "s" / "meeting_note.txt").read_text()
    assert found["tone_speech.wav"] and not any("pull" in " ".join(map(str, c)) for c in ran)


def test_the_coverage_file_matches_the_plan_and_names_real_settings():
    written = yaml.safe_load((ROOT / "eval" / "trials" / "coverage_gpu.yaml").read_text(encoding="utf-8"))
    import plan_cpu_extra

    assert written == plan.coverage(run_all.with_extra(plan.PLAN, (), plan_cpu_extra.gpu_trials()))
    assert len(written) == 187
    assert set(written.values()) <= {trial.id for trial in (*plan.PLAN, *plan_cpu_extra.gpu_trials())}
