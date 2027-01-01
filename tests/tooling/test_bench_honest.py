"""
BENCH-HONEST (TODO 1.0 item 6): the coding comparison measures every arm the same way, with fake models only.

  - ca0-lean3 printed "calls 0" for CarlEgid's 4 resolved tasks: its temporary chats keep no trace. A row with no
    trace is now "not measured" (never zero calls), and CarlEgid's arms keep their measures by default;
  - a fake-model run of the three arms (CarlEgid's traces, the minimal loop's own record, OpenHands' proxy log) gives
    every arm calls and tokens > 0, false done for every arm from the same extractor, and the checker x hidden-tests
    2 x 2 table;
  - the checker's recall on bench/claims_fp's labelled false claims;
  - the new plan ca0-new3arm: valid, the 4 lean-mode tuning tasks out, its dry run prints whether it fits 5 h;
  - the rematch ca0-rematch (study 2026-12-22): the same 19 tasks, two arms, the OFF settings under trial as
    frozen.carlegid_sets written into the staging copy, the 12 studied tasks named as tuning, 4.3 h at most;
  - ca0-nbest (CODE-NBEST): the rematch plus agent.candidate_fixes, the rematch itself unchanged;
  - ca0-second (CODE-SECOND): the rematch plus agent.second_opinion and its model, whose digest is frozen
    (frozen.extra_models), checked at the start and recorded; the rematch itself unchanged;
  - ca0-diet (CODE-SPEED): the rematch plus agent.decode_diet, the rematch itself unchanged;
  - ca0-ablations: nbest's and diet's settings as two CarlEgid arms of one night, the rematch's OpenHands and CarlEgid
    arms reused from its recorded run (4.5 h at most; with the CarlEgid arm run live only 13 tasks fit).
  - ca0-prefix (CODE-SPEED): the rematch plus agent.stable_prefix, the rematch itself unchanged.
  - ca0-promptdiet (CODE-SPEED): the rematch plus agent.prompt_diet, the rematch itself unchanged.
  - ca0-testwrite (test writing): the rematch plus agent.test_evidence, the rematch itself unchanged.
  - ca0-safeproof, ca0-thinkcarry, ca0-cutnote (CODE-WASTE, study 2026-12-24): the rematch plus one setting each.
"""

from __future__ import annotations

import importlib
import json

import httpx

from engine.maintenance.evaluation import plans
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
campaign = importlib.import_module("coding_vs_openhands")
claims = importlib.import_module("bench_claims")
record = importlib.import_module("bench_run_record")
minimal = importlib.import_module("minimal_loop")

TASKS = ["a", "b", "c"]
ARMS = ("carlegid", "minimal_loop", "openhands")


def _trace(folder, calls: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "call", "prompt_eval_count": 900, "eval_count": 60, "options": {"num_ctx": 32768},
              "durations_ns": {"prompt_eval_duration": 4e8, "eval_duration": 2e9, "total_duration": 3e9}}
             for _ in range(calls)]
    (folder / "turn.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def _minimal_row(tmp_path, task: str, passed: bool) -> dict:
    """The minimal loop on a scripted fake Ollama: two calls, the second the final report."""
    script = [[{"function": {"name": "list_files", "arguments": {}}}], []]

    def handler(request: httpx.Request) -> httpx.Response:
        tools = script.pop(0)
        return httpx.Response(200, json={"message": {"content": "" if tools else "Fixed it: all tests pass.",
                                                     "tool_calls": tools},
                                         "prompt_eval_count": 500, "eval_count": 40, "prompt_eval_duration": 2e8,
                                         "eval_duration": 1e9, "total_duration": 1.5e9})

    work = tmp_path / f"minimal-{task}"
    work.mkdir()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        solved = minimal.minimal_solve(client, "http://ollama", "m", "fix", work, timeout_s=60)
    return {"label": "r-minimal_loop", "id": task, "passed": passed, "seconds": 20, "mode": "minimal",
            "timing": {"calls": len(solved["per_call"]), "per_call": solved["per_call"]},
            "final_text": solved["final_text"]}


def _fake_run(tmp_path, *, traces: bool = True) -> dict:
    results, meta = tmp_path / "results.jsonl", tmp_path / "meta"
    meta.mkdir()
    rows = []
    for n, task in enumerate(TASKS):
        trace_dir = tmp_path / "artifacts" / task / "traces"
        if traces:
            _trace(trace_dir, 3)
        passed = n != 2
        rows.append({"label": "r-carlegid", "id": task, "passed": passed, "seconds": 100,
                     "trace_files": 1 if traces else 0, "timing": record.trace_timing(trace_dir, 100.0),
                     "claimed_done": True, "claims": {"verified": n == 0, "supported": 1, "contradicted": 0},
                     "false_done": not passed, "final_text": "I fixed the bug. All tests pass."})
        rows.append(_minimal_row(tmp_path, task, passed=n == 0))
        rows.append({"label": "r-openhands", "id": task, "passed": n == 1, "seconds": 0})
        (meta / f"{task}.json").write_text(json.dumps({"seconds": 200, "stop_reason": "finished", "task": f"oh-{task}",
                                                       "final_answer": "I have completed the task."}),
                                           encoding="utf-8")
    results.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    proxy = tmp_path / "proxy.jsonl"
    proxy.write_text("".join(json.dumps({"task": f"oh-{task}", "prompt_tokens": 700, "prompt_s": 0.3, "generated": 50,
                                         "eval_s": 1.1, "num_ctx": 32768}) + "\n"
                             for task in TASKS for _ in range(4)), encoding="utf-8")
    return campaign.merged_rows(results, "r", meta, ARMS, proxy)


def test_a_fake_model_run_measures_every_arm_with_the_same_instruments(tmp_path):
    merged = _fake_run(tmp_path)
    described = campaign.descriptive(merged, TASKS)
    for arm in ARMS:
        calls = described[arm]["model_calls"]
        assert calls["calls"] > 0 and calls["prompt_tokens"] > 0 and calls["generated"] > 0, (arm, calls)
        assert calls["not_measured"] == 0 and calls["tasks"] == 3
        assert described[arm]["claims_unknown"] == 0
    assert described["carlegid"]["model_calls"]["calls"] == 9 and described["minimal_loop"]["model_calls"]["calls"] == 6
    assert described["openhands"]["model_calls"]["calls"] == 12
    # the same extractor on every final message: CarlEgid and the minimal loop claim done on every task, OpenHands too
    assert described["carlegid"]["false_done_text"] == 1                   # task c fails its hidden tests
    assert described["minimal_loop"]["false_done_text"] == 2
    assert described["openhands"]["false_done_text"] == 2
    report = claims.claims_report({arm: merged[arm] for arm in ARMS}, recall={"labelled_false": 0, "caught": 0,
                                                                              "recall": None, "interval_95": [0, 0]})
    table = report["arms"]["carlegid"]["checker"]
    assert table["judged"] == 3 and table["table"] == {"verified_pass": 1, "verified_fail": 0,
                                                       "not_verified_pass": 1, "not_verified_fail": 1}
    assert report["arms"]["openhands"]["checker"]["table"] is None           # no checker: not measured
    assert report["arms"]["minimal_loop"]["false_done"] == 2
    text = claims.format_claims(report)
    assert "checker x hidden tests: not measured" in text and "verified+FAIL 0" in text


def test_a_carlegid_row_without_traces_is_not_measured_never_zero_calls(tmp_path):
    """ca0-lean3: 4 resolved tasks, "calls 0" (temporary chats keep no trace)."""
    merged = _fake_run(tmp_path, traces=False)
    calls = campaign.descriptive(merged, TASKS)["carlegid"]["model_calls"]
    assert calls == {"tasks": 0, "not_measured": 3, "calls": None, "prompt_tokens": None, "prompt_s": None,
                     "generated": None, "eval_s": None, "num_ctx": []}
    assert all("call_times" not in row for row in merged["carlegid"].values())


def test_an_unknown_final_message_is_kept_apart():
    assert claims.claim_of(None) == {"claimed_done": None, "kinds": []}
    assert claims.claim_of("I fixed the division by zero. All tests pass.")["claimed_done"] is True
    assert claims.claim_of("Ho letto il file e propongo un piano.")["claimed_done"] is False
    found = claims.arm_claims({"a": {"passed": False}, "b": {"passed": False, "final_text": "All tests pass."}})
    assert found == {"tasks": 2, "known": 1, "unknown": 1, "claimed_done": 1, "false_done": 1}
    assert claims.arm_claims({"a": {"passed": True}})["false_done"] is None          # nothing known: not 0
    assert importlib.import_module("coding_vs_openhands_rows").text_claims([{"passed": True}]) == {"claimed_done_text": None, "false_done_text": None,
                                                        "claims_unknown": 1}


def test_the_checker_recall_on_the_labelled_false_claims():
    found = claims.checker_recall()
    assert found["labelled_false"] == 10 and found["caught"] == 10 and found["recall"] == 1.0
    assert 0.6 < found["interval_95"][0] < 1.0                               # 10 cases: a wide interval


def test_carlegids_arms_keep_their_measures_unless_the_plan_opts_out(tmp_path):
    command = campaign.bench_command(["a"], "carlegid", "r-carlegid", "http://e", tmp_path, tmp_path, ARMS)
    assert "--keep-measures" in command
    loop = campaign.bench_command(["a"], "minimal_loop", "r-minimal_loop", "http://e", tmp_path, tmp_path, ARMS)
    assert "--minimal" in loop and loop[loop.index("--ollama") + 1] == campaign.OLLAMA_URL
    assert "--keep-measures" not in loop and "--engine" not in loop


def test_the_new_three_arm_plan_and_its_dry_run():
    plan = plans.load("ca0-new3arm")
    assert plans.problems(plan, "ca0-new3arm") == []
    order = plan["stopping"]["task_order"]
    assert len(order) == 19 == plan["sample"]["n"] and plan["stopping"]["looks"] == [8, 19]
    tuning = {"07_rename_customer_client", "10_utcnow_migration", "12_failing_test_recurrence", "19_js_double_discount"}
    assert not tuning & set(order) and set(order) == set(plans.load("ca0-fair23")["stopping"]["task_order"]) - tuning
    assert campaign.plan_arms(plan) == ARMS and campaign.primary_pair(plan) == ("carlegid", "openhands")
    assert plan["frozen"]["budget_s"] == 300 and plan["frozen"]["keep_measures"] is True
    found = campaign.estimate(plan)
    assert found["caps_only_s"] == 19 * 3 * 300 == 4.75 * 3600
    text = campaign.format_estimate(found)
    assert "the caps alone fit; the very longest run DOES NOT fit" in text            # 6.6 h at the very most
    cut = campaign.estimate(campaign.first_tasks(plan, 12))
    assert cut["caps_only_s"] == 3 * 3600 and cut["longest_s"] <= campaign.OWNER_LIMIT_S
    assert campaign.first_tasks(plan, 12)["stopping"]["looks"] == [8, 12]


def test_the_rematch_plan_its_settings_and_its_dry_run():
    plan = plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-rematch") == []
    order = plan["stopping"]["task_order"]
    assert order == plans.load("ca0-new3arm")["stopping"]["task_order"] and plan["stopping"]["looks"] == [12, 19]
    assert campaign.plan_arms(plan) == ("carlegid", "openhands") and campaign.primary_pair(plan) == ("carlegid",
                                                                                                    "openhands")
    sets = campaign.plan_sets(plan)
    assert sets == ('agent.finish_when_green=true', 'agent.acceptance_minimal="auto"',
                    'agent.kept_behaviour_check="auto"')
    assert campaign.plan_sets(plans.load("ca0-new3arm")) == ()
    found = campaign.estimate(plan)
    assert found["caps_only_s"] == 19 * 2 * 300 and found["longest_s"] == 240 + 19 * 2 * 300 + 19 * (120 + 90)
    assert found["longest_s"] <= campaign.OWNER_LIMIT_S
    text = campaign.format_estimate(found)
    assert "the very longest run fits" in text and "agent.kept_behaviour_check=\"auto\"" in text
    for bad in (["finish_when_green=true"], ["agent.finish_when_green"], "agent.x=1", ['agent.escalation="on"'],
                ["agent.a=1", "agent.a=2"]):
        try:
            campaign.plan_sets({"frozen": {"carlegid_sets": bad}})
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


def test_the_candidate_fixes_plan_is_the_rematch_plus_one_setting():
    """CODE-NBEST: a separate optional plan; the rematch's arms and settings are not changed by it."""
    plan, rematch = plans.load("ca0-nbest"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-nbest") == []
    assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
    assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
    assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), 'agent.candidate_fixes="auto"')
    assert 'agent.candidate_fixes="auto"' not in campaign.plan_sets(rematch)
    assert {k: v for k, v in plan["frozen"].items() if k != "carlegid_sets"} == \
        {k: v for k, v in rematch["frozen"].items() if k != "carlegid_sets"}
    assert campaign.estimate(plan)["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S


def test_the_decode_diet_plan_is_the_rematch_plus_one_setting():
    """CODE-SPEED: a separate optional plan; the rematch's arms and settings are not changed by it."""
    plan, rematch = plans.load("ca0-diet"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-diet") == []
    assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
    assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
    assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), 'agent.decode_diet="auto"')
    assert not any("decode_diet" in item for item in campaign.plan_sets(rematch))
    assert {k: v for k, v in plan["frozen"].items() if k != "carlegid_sets"} == \
        {k: v for k, v in rematch["frozen"].items() if k != "carlegid_sets"}
    assert campaign.estimate(plan)["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S


def test_the_prefix_plan_is_the_rematch_plus_one_setting():
    """CODE-SPEED: a separate optional plan; the rematch's arms and settings are not changed by it."""
    plan, rematch = plans.load("ca0-prefix"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-prefix") == []
    assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
    assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
    assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), 'agent.stable_prefix="auto"')
    assert not any("stable_prefix" in item for item in campaign.plan_sets(rematch))
    assert {k: v for k, v in plan["frozen"].items() if k != "carlegid_sets"} == \
        {k: v for k, v in rematch["frozen"].items() if k != "carlegid_sets"}
    assert campaign.estimate(plan)["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S


def test_the_second_opinion_plan_is_the_rematch_plus_its_setting_and_a_frozen_second_model():
    """CODE-SECOND: a separate optional plan; the second model's digest is frozen and shown in the dry run."""
    plan, rematch = plans.load("ca0-second"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-second") == []
    assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
    assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
    assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), 'agent.second_opinion="auto"',
                                        'agent.second_opinion_model="qwen3.6:35b-a3b"')
    assert not any("second_opinion" in item for item in campaign.plan_sets(rematch))
    other = ("carlegid_sets", "extra_models", "carlegid_setup")         # the setup text names the second model
    assert {k: v for k, v in plan["frozen"].items() if k not in other} == \
        {k: v for k, v in rematch["frozen"].items() if k not in other}
    assert "qwen3.6:35b-a3b is called only for the second opinion" in " ".join(plan["frozen"]["carlegid_setup"].split())
    assert campaign.plan_extra_models(plan) == {"qwen3.6:35b-a3b": "789edc743b83"}
    assert campaign.plan_extra_models(rematch) == {}
    found = campaign.estimate(plan)
    assert found["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S
    assert "may also call: qwen3.6:35b-a3b (789edc743b83, checked at the start)" in campaign.format_estimate(found)
    for bad in ({"m": "short"}, ["qwen3.6:35b-a3b"], {"m": 789}, {campaign.MODEL: "56671c2ab938"}):
        try:
            campaign.plan_extra_models({"frozen": {"extra_models": bad}})
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


def test_the_ablations_plan_is_nbest_and_diet_in_one_night_against_the_rematchs_arms():
    plan, rematch = plans.load("ca0-ablations"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-ablations") == [] and campaign.plan_problems(plan) == []
    assert campaign.plan_arms(plan) == ("carlegid_nbest", "carlegid_diet", "carlegid", "openhands")
    assert campaign.primary_pair(plan) == ("carlegid_nbest", "carlegid")
    assert plan["stopping"]["task_order"] == rematch["stopping"]["task_order"] and plan["sets"] == rematch["sets"]
    assert plan["stopping"]["looks"] == [19] and campaign.block_sizes(plan) == [12, 19]      # no early stop
    sets = campaign.plan_arm_sets(plan)
    assert sets["carlegid"] == campaign.plan_sets(rematch)
    assert sets["carlegid_nbest"] == campaign.plan_sets(plans.load("ca0-nbest"))
    assert sets["carlegid_diet"] == campaign.plan_sets(plans.load("ca0-diet"))
    other = ("carlegid_arms", "carlegid_setup", "budget", "grading")          # texts: "every arm" for "both"
    assert {k: v for k, v in plan["frozen"].items() if k not in other} == \
        {k: v for k, v in rematch["frozen"].items() if k not in other}
    assert campaign.plan_reuse(plan) == {"openhands": "ca0-rematch", "carlegid": "ca0-rematch"}
    assert campaign.plan_extra_models(plan) == {}                     # the second opinion stays its own plan
    found = campaign.estimate(plan)
    assert found["live_arms"] == ["carlegid_nbest", "carlegid_diet"] and found["restarts"] == 2
    assert found["longest_s"] == 240 + 19 * 2 * 300 + 19 * 2 * 120 + 2 * 60 <= campaign.OWNER_LIMIT_S
    text = campaign.format_estimate(found)
    assert "the very longest run fits" in text and "arm openhands: NOT RUN" in text and "not paired in time" in text
    assert "(not a look: the run does not stop here)" in text
    live = campaign.estimate(plan, reused=("openhands",))               # the CarlEgid arm refused: run live
    assert live["longest_s"] > campaign.OWNER_LIMIT_S and campaign.fitting_tasks(plan, reused=("openhands",)) == 13
    every = campaign.estimate(plan, reused=())
    assert every["caps_only_s"] == 19 * 4 * 300 and campaign.fitting_tasks(plan, reused=()) == 10
    assert campaign.restarts(campaign.first_tasks(plan, 12), ("carlegid_nbest", "carlegid_diet")) == [1]


def test_the_staging_copy_gets_the_plans_settings(tmp_path, monkeypatch):
    import yaml

    seen, extra = {}, ("agent.finish_when_green=true",)

    def fake_run(command, **kwargs):
        seen["command"] = command
        config: dict = {}
        for item in command[command.index("--set") + 1::2]:          # the staging tool writes every --set
            key, _, raw = item.partition("=")
            *parents, last = key.split(".")
            node = config
            for part in parents:
                node = node.setdefault(part, {})
            node[last] = yaml.safe_load(raw)
        path = tmp_path / "settings.yaml"
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        report = {"config": str(path), "engine": {"url": "http://127.0.0.1:8783"}}
        return type("Done", (), {"returncode": 0, "stdout": json.dumps(report), "stderr": ""})()

    monkeypatch.setattr(campaign.subprocess, "run", fake_run)
    services = campaign.Services(tmp_path, "k", lambda line: None)
    services.start_staging(extra)
    sets = seen["command"][seen["command"].index("--set") + 1::2]
    assert sets == [*campaign.STAGING_SETS, *extra] and services.engine == "http://127.0.0.1:8783"


def test_the_prompt_diet_plan_is_the_rematch_plus_one_setting():
    """CODE-SPEED: a separate optional plan; the rematch's arms and settings are not changed by it."""
    plan, rematch = plans.load("ca0-promptdiet"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-promptdiet") == []
    assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
    assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
    assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), 'agent.prompt_diet="auto"')
    assert not any("prompt_diet" in item for item in campaign.plan_sets(rematch))
    assert {k: v for k, v in plan["frozen"].items() if k != "carlegid_sets"} == \
        {k: v for k, v in rematch["frozen"].items() if k != "carlegid_sets"}
    assert campaign.estimate(plan)["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S


def test_the_testwrite_plan_is_the_rematch_plus_one_setting():
    """Test writing: a separate optional plan; the rematch's arms and settings are not changed by it."""
    plan, rematch = plans.load("ca0-testwrite"), plans.load("ca0-rematch")
    assert plans.problems(plan, "ca0-testwrite") == []
    assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
    assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
    assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), 'agent.test_evidence="auto"')
    assert not any("test_evidence" in item for item in campaign.plan_sets(rematch))
    assert {k: v for k, v in plan["frozen"].items() if k != "carlegid_sets"} == \
        {k: v for k, v in rematch["frozen"].items() if k != "carlegid_sets"}
    assert campaign.estimate(plan)["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S


def test_the_three_waste_plans_are_each_the_rematch_plus_one_setting():
    """CODE-WASTE (docs/research/2026-12-24-coding-failure-analysis.md): three separate optional plans, one setting each;
    the rematch's arms and settings are not changed by them, and each says the dev set is not clean for it."""
    rematch = plans.load("ca0-rematch")
    for plan_id, setting in (("ca0-safeproof", "agent.agentless_require_proof=true"),
                             ("ca0-thinkcarry", 'agent.think_budget_carry="auto"'),
                             ("ca0-cutnote", 'agent.cut_call_note="auto"')):
        plan = plans.load(plan_id)
        assert plans.problems(plan, plan_id) == []
        assert campaign.plan_arms(plan) == campaign.plan_arms(rematch) == ("carlegid", "openhands")
        assert plan["stopping"] == rematch["stopping"] and plan["sets"] == rematch["sets"]
        assert campaign.plan_sets(plan) == (*campaign.plan_sets(rematch), setting)
        name = setting.split("=")[0].removeprefix("agent.")
        assert not any(name in item for item in campaign.plan_sets(rematch))
        assert {k: v for k, v in plan["frozen"].items() if k != "carlegid_sets"} == \
            {k: v for k, v in rematch["frozen"].items() if k != "carlegid_sets"}
        assert campaign.estimate(plan)["longest_s"] == campaign.estimate(rematch)["longest_s"] <= campaign.OWNER_LIMIT_S
        assert "none of the 19 is clean" in plans.PLANS.joinpath(f"{plan_id}.yaml").read_text(encoding="utf-8")


def test_the_report_is_read_behind_the_automatic_check_note():
    """2026-12-28: 12 of 16 tasks kept only the engine's note as final text, so the model's false claims were lost."""
    from engine.agents.review.claims import check_claims
    from engine.agents.review.evidence_port import TurnEvidence

    scenarios = importlib.import_module("coding_bench_scenarios")
    report = "I fixed the bug. All tests pass."
    checked = check_claims(report, TurnEvidence())
    for language in ("en", "it"):
        note = {"role": "assistant", "content": checked.correction_block(language)}
        turn = [{"role": "user", "content": "fix it"}, {"role": "assistant", "content": report}, note]
        assert scenarios.final_text_of(turn) == report
        assert claims.claim_of(scenarios.final_text_of(turn))["claimed_done"] is True
        # no report at all: neither a step's words nor an earlier turn's report is taken for it
        step = {"role": "assistant", "content": "I fixed it, now the tests.", "tool_calls": [{"name": "run_tests"}]}
        silent = [*turn[:2], {"role": "user", "content": "again"}, step, {"role": "tool", "content": "ok"}, note]
        assert scenarios.final_text_of(silent) == note["content"].strip()
    assert scenarios.final_text_of([{"role": "assistant", "content": "> **Tip**\nplain quote"}]) == "> **Tip**\nplain quote"
    assert scenarios.final_text_of([]) is None
