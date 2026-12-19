"""
The "if time remains" trials (scripts/trials/trial_calibration.py, trial_reliability.py, trial_engine_selector.py,
trial_lean.py), with fakes only: no engine, no staging copy, no model, no GPU, no server started. Their pre-registered
rules, the smallest calibration search, the measured steps per candidate, the selector's parts and the lean arm's
pairing with the full one.
"""

from __future__ import annotations

import json

import yaml

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials")
import trial_calibration as cal  # noqa: E402
import trial_engine_selector as sel  # noqa: E402
import trial_lean as lean  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_reliability as rel  # noqa: E402


# --------------------------------------------------------------------------- #
# llamacpp.self_calibration
# --------------------------------------------------------------------------- #

def test_the_calibration_copy_searches_the_threads_only_on_the_cpu(tmp_path):
    settings = cal.copy_settings(tmp_path / "q.gguf", 20, "qwen3.5:4b")
    parsed = {item.split("=", 1)[0]: yaml.safe_load(item.split("=", 1)[1]) for item in settings}
    assert parsed["llamacpp.local_models"][cal.ALIAS] == {"gguf": str(tmp_path / "q.gguf"), "n_gpu_layers": 0}
    assert parsed["llamacpp.extra_args"] == ["-tb", "20", "-ub", "512"]        # fixed: never searched
    assert parsed["llamacpp.self_calibration"] is True and "backends" not in parsed["features.disabled"]
    assert parsed["ollama.default_model"] == "qwen3.5:4b"                       # side calls off the measured server


def test_the_search_runs_natural_starts_until_it_settles(tmp_path):
    states = iter([{"settled": False, "samples": {"x": [1]}, "history": []},
                   {"settled": False, "samples": {"x": [1]}, "history": [{"event": "rejected", "config": "t14"}]},
                   {"settled": True, "samples": {"x": [1]}, "incumbent": {"threads": 10},
                    "history": [{"event": "adopted", "config": "t10-tb0-ub0", "why": "decode +8.0%"},
                                {"event": "settled", "config": "t10-tb0-ub0", "why": "search finished"}]}])
    sent, slept = [], []
    found = cal.calibrate(lambda message: sent.append(message) or "", lambda: next(states), sleep=slept.append,
                          log=lambda line: None)
    assert found["starts"] == 3 and len(sent) == 3 * cal.REQUESTS_PER_START and len(set(sent)) == len(sent)
    assert slept == [cal.STOP_WAIT_S] * 3 and cal.STOP_WAIT_S > cal.IDLE_TIMEOUT_S + 5    # an idle stop each time
    row = cal.verdict(found, "e")
    assert row["verdict"] == "adopt" and "t10-tb0-ub0" in row["reason"]


def test_the_calibration_verdicts_follow_the_searchs_own_outcome():
    settled = {"settled": True, "samples": {"a": [1]}, "incumbent": {},
               "history": [{"event": "rejected", "config": "t14-tb0-ub0", "why": "decode -3%"},
                           {"event": "settled", "config": "t0-tb0-ub0", "why": "search finished"}]}
    assert cal.verdict({"state": settled, "starts": 5}, "e")["verdict"] == "keep_off"
    assert cal.verdict({"state": {**settled, "settled": False}, "starts": 6}, "e")["verdict"] == "not_measured"
    assert cal.verdict({"state": None, "starts": 2, "errors": ["x"]}, "e")["verdict"] == "not_measured"
    assert cal.MAX_STARTS >= 5                         # 1 baseline + 3 thread candidates + the settling start


def test_the_calibration_state_is_read_from_the_engines_own_file(tmp_path):
    (tmp_path / cal.FILE).write_text(json.dumps({"entries": {"m-abc|other": {"settled": False},
                                                             f"m-abc|{cal.ALIAS}": {"settled": True}}}))
    assert cal.read_state(tmp_path) == {"settled": True} and cal.read_state(None) is None
    assert cal.label({"threads": 7, "ubatch": 512}) == "t7-tb0-ub512"


# --------------------------------------------------------------------------- #
# agent.run_model_by_reliability
# --------------------------------------------------------------------------- #

def test_every_candidate_gets_its_ten_measured_steps(tmp_path):
    (tmp_path / rel.STATS).write_text(json.dumps({"entries": {
        "a|m1": {"model": "qwen3.5:4b", "window": [[1, 0]] * 12}, "b|m1": {"model": "qwen3.5:9b", "window": [[1, 0]] * 3}}}))
    assert rel.measured_steps(tmp_path, "qwen3.5:4b") == 12 and rel.measured_steps(tmp_path, "x") == 0
    counts = {"qwen3.5:4b": 0, "qwen3.5:9b": 0}
    turns = []

    def turn(model, message):
        turns.append(model)
        counts[model] += 3                                 # a tool turn: a few steps that offered tools

    found = rel.measure(turn, counts.get, ["qwen3.5:4b", "qwen3.5:9b"], log=lambda line: None)
    assert found == {"qwen3.5:4b": 12, "qwen3.5:9b": 12} and turns.count("qwen3.5:9b") == 4
    stuck = rel.measure(lambda model, message: None, lambda model: 2, ["m"], log=lambda line: None)
    assert stuck == {"m": 2}


def test_the_reliability_verdicts():
    steps = {"qwen3.5:4b": 10, "qwen3.5:9b": 11}
    log = "INFO Agent coder runs on qwen3.5:4b instead of qwen3.5:9b: measured tool-call reliability 0.90 vs 0.70\n"
    changed = rel.changes(log)
    assert changed == [{"agent": "coder", "chosen": "qwen3.5:4b", "replaced": "qwen3.5:9b"}]
    assert rel.verdict({"m": 4}, None, None, "e")["verdict"] == "not_measured"
    same = rel.verdict(steps, {"changed": [], "seconds": 30, "right": True}, None, "e")
    assert same["verdict"] == "keep_off" and "no effect" in same["reason"]
    on = {"changed": changed, "seconds": 40.0, "right": True}
    assert rel.verdict(steps, on, {"seconds": 38.0, "right": True}, "e")["verdict"] == "adopt"
    assert rel.verdict(steps, on, {"seconds": 30.0, "right": True}, "e")["verdict"] == "keep_off"   # 10 % slower
    assert rel.verdict(steps, {**on, "right": False}, {"seconds": 60.0}, "e")["verdict"] == "keep_off"
    assert rel.verdict(steps, on, None, "e")["verdict"] == "not_measured"


# --------------------------------------------------------------------------- #
# engines.selector
# --------------------------------------------------------------------------- #

def test_the_selector_copy_uses_its_own_ports_and_the_engines_here():
    settings = sel.on_settings("/m/Inkling-2-Mini-UD-IQ2_XXS.gguf", "/m/Qwen3-1.7B")
    joined = " ".join(settings)
    assert "engines.selector=true" in settings and f":{sel.COLIBRI_PORT}/v1" in joined and f":{sel.VLLM_PORT}/v1" in joined
    assert not any(f":{port}" in joined for port in range(8770, 8790))         # never the live or reserved ports
    assert f"remote_models.vllm.model_id={sel.VLLM_ID}" in settings and "backends" not in settings[0]


def test_auto_must_match_off_and_every_part_must_pass():
    off = {"served": ["ollama"], "start_s": 20.0, "rss_mb": 900.0}
    assert sel.auto_part(off, {"served": ["ollama"], "start_s": 22.0, "rss_mb": 930.0})[0] is True
    assert sel.auto_part(off, {"served": ["llama-server"], "start_s": 20.0, "rss_mb": 900.0})[0] is False
    assert sel.auto_part(off, {"served": ["ollama"], "start_s": 30.0, "rss_mb": 900.0})[0] is False
    assert sel.auto_part(off, {"served": [], "start_s": 20.0, "rss_mb": None})[0] is None
    passed = {part: (True, "ok") for part in sel.PARTS}
    assert sel.verdict(passed, "e")["verdict"] == "adopt"
    assert sel.verdict({**passed, "vllm": (False, "no answer")}, "e")["verdict"] == "keep_off"
    absent = sel.verdict({**passed, "colibri": (None, "colibrì is absent")}, "e")
    assert absent["verdict"] == "not_measured" and "colibrì is absent" in absent["reason"]
    assert sel.verdict({"auto": (True, "ok")}, "e")["verdict"] == "not_measured"            # a part never ran


def test_the_served_engines_come_from_the_live_metrics():
    snapshot = {"inference": {"records": [{"engine": "ollama", "model": "qwen3.5:4b"},
                                          {"engine": "colibri", "model": "inkling-iq2@colibri"}]}}
    assert sel.served(snapshot, "qwen3.5:4b") == ["ollama"] and sel.served(None, "x") == []
    assert sel.served(snapshot, "inkling-iq2@colibri") == ["colibri"]
    assert sel.rss_mb(None) is None and not sel.alive(None)


def test_the_colibri_part_is_attributed_through_the_stable_mapping_not_an_exact_name():
    """The 2026-12-12 trial: colibrì answered as its import's full name and the exact-name check found nothing."""
    full = "Inkling-2-Mini-UD-IQ2_XXS@colibri"
    record = {"engine": "colibri", "model": full, "requested_model": "inkling-iq2", "requested_engine": "colibri",
              "fallback": False, "weights": "gguf:0123456789abcdef"}
    snapshot = {"inference": {"records": [record]}}
    assert sel.served(snapshot, "inkling-iq2") == ["colibri"]                         # by the requested model
    assert sel.served({"inference": {"records": [{**record, "requested_model": None}]}}, "inkling-iq2", (full,)) == \
        ["colibri"]                                                                  # by the mapped runtime id
    assert sel.attributed(snapshot, "inkling-iq2", "colibri", full, "gguf:0123456789abcdef")
    assert not sel.attributed(snapshot, "inkling-iq2", "colibri", full, "gguf:ffffffffffffffff")   # other weights
    fell = {"inference": {"records": [{**record, "engine": "ollama", "fallback": True, "model": "inkling-iq2"}]}}
    assert not sel.attributed(fell, "inkling-iq2", "colibri", full, "")

    class Client:
        def get(self, path):
            assert path == "/api/models/inkling-iq2/engine"
            return {"options": [{"engine": "colibri", "available": True, "target": full, "weights": "gguf:01"},
                                {"engine": "vllm", "available": False, "target": "", "weights": ""}]}
    assert sel.mapping(Client(), "inkling-iq2") == {"colibri": (full, "gguf:01")}


def test_the_if_time_trials_name_their_switches_and_wrappers():
    later = {t.id: t for t in plan.PLAN if t.if_time}
    assert later["llamacpp-calibration"].switches == (cal.SWITCH,) and "yarn_gguf" in later["llamacpp-calibration"].needs
    assert later["agent-reliability"].switches == (rel.SWITCH,) and later["engine-selector"].switches == (sel.SWITCH, *sel.LATER)
    assert all(t.quiet and t.own_staging for t in later.values() if t.switches)
    assert later["lean-mode"].switches == (lean.SWITCH,) and lean.TRIAL in later
    assert plan.IF_TIME.index(later["lean-mode"]) < plan.IF_TIME.index(later["pc8-review-seeded"])
    assert cal.TRIAL in later and rel.TRIAL in later and sel.TRIAL in later


# --------------------------------------------------------------------------- #
# agent.coding_lean_mode
# --------------------------------------------------------------------------- #

def _facts(resolved: dict, median: float) -> dict:
    return {"numbers": {"descriptive": {"carlegid": {"tasks": len(resolved), "resolved": sum(resolved.values()),
                                                     "seconds_median": median}},
                        "per_task": {task: {"carlegid": passed, "openhands": False}
                                     for task, passed in resolved.items()}}}


def _lean(resolved: dict, seconds: float, **extra) -> dict:
    return lean.lean_numbers([{"id": task, "passed": passed, "seconds": seconds, **extra}
                              for task, passed in resolved.items()])


def test_the_lean_arm_is_paired_with_the_full_arm_task_by_task():
    from engine.maintenance.evaluation import plans

    assert lean.TASKS == tuple(plans.load("ca0-trials4")["stopping"]["task_order"])     # the full arm's 4 tasks
    assert lean.BUDGET_S == plans.load("ca0-trials4")["frozen"]["budget_s"]
    full, full_tasks = lean.full_arm(_facts({"a": True, "b": False, "c": True, "d": False}, 300.0))
    assert full["resolved"] == 2 and full_tasks == {"a": True, "b": False, "c": True, "d": False}
    # OFF-Q: the lab's rule (LAB-2c). Four paired tasks cannot show the lean arm non-inferior (the Newcombe bound of
    # the pass-rate loss stays above 0.05), so neither "same, faster" nor "one more, slower" switches it on any more
    same_faster = lean.verdict(_lean({"a": True, "b": False, "c": True, "d": False}, 150), full, full_tasks, "e")
    assert same_faster["verdict"] == "keep_off" and "(non_inferiority)" in same_faster["reason"]
    assert same_faster["reason"].startswith("LAB-2c rule") and "pass 2/4 vs 2/4" in same_faster["reason"]
    assert lean.verdict(_lean({"a": True, "b": True, "c": True, "d": False}, 400), full, full_tasks, "e")["verdict"] \
        == "keep_off"                                                                   # one more, slower: not shown
    lost = lean.verdict(_lean({"a": True, "b": True, "c": False, "d": True}, 100), full, full_tasks, "e")
    assert lost["verdict"] == "keep_off" and "lost c" in lost["reason"]              # more resolved, but one lost
    no_gain = lean.verdict(_lean({"a": True, "b": False, "c": True, "d": False}, 300), full, full_tasks, "e")
    assert no_gain["verdict"] == "keep_off"
    many = {f"t{index}": True for index in range(64)}                               # enough paired tasks: adopt
    full64, tasks64 = lean.full_arm(_facts(many, 300.0))
    adopted = lean.verdict(_lean(many, 100), full64, tasks64, "e")
    assert adopted["verdict"] == "adopt" and adopted["value"] == "auto" and "per hour p" in adopted["reason"]
    false_done = lean.verdict(_lean({"a": True, "b": False, "c": True, "d": False}, 100, false_done=True), full,
                              full_tasks, "e")
    assert false_done["verdict"] == "keep_off" and "false done 4" in false_done["reason"]
    assert lean.verdict(_lean({}, 1), full, full_tasks, "e")["verdict"] == "not_measured"
    assert lean.verdict(_lean({"a": True}, 1), *lean.full_arm({}), "e")["verdict"] == "not_measured"
