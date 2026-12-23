"""
PC-1 runners (docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md point 1), without GPU, Docker or models: the plans' sequential stopping
rule, Open WebUI's citation numbering, the OpenAI proxy over Ollama, the OpenHands arm's polling and the coding
campaign's blocks and analysis.
"""

from __future__ import annotations

import importlib
import json

import httpx

from engine.maintenance.evaluation import plans
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
proxy = importlib.import_module("ollama_openai_proxy")
oh = importlib.import_module("openhands_runs")
campaign = importlib.import_module("coding_vs_openhands")
owui = importlib.import_module("openwebui_answers")


def _plan(looks, confidence_per_look, n=28):
    return {"sample": {"n": n}, "analysis": {"confidence": 0.95},
            "stopping": {"rule": "interval_excludes_zero", "looks": looks, "confidence_per_look": confidence_per_look}}


# --------------------------------------------------------------------------- #
# The stopping rule of the plans
# --------------------------------------------------------------------------- #

def test_a_stopping_rule_needs_increasing_looks_ending_at_the_sample_and_a_bonferroni_confidence():
    assert plans.stopping_problems(_plan([10, 19, 28], 0.9834)) == []
    assert abs(plans.look_confidence(_plan([10, 19, 28], 0.9834)) - (1 - 0.05 / 3)) < 1e-12
    assert plans.stopping_problems(_plan([19, 10, 28], 0.9834))          # not increasing
    assert plans.stopping_problems(_plan([10, 19], 0.9834))              # the last look is not the whole sample
    assert plans.stopping_problems(_plan([10, 19, 28], 0.95))            # the per-look confidence is too low
    assert plans.look_confidence({"analysis": {"confidence": 0.95}}) == 0.95


def test_the_rule_stops_only_when_the_interval_lies_on_one_side_of_zero():
    assert plans.excludes_zero([0.01, 0.4]) and plans.excludes_zero([-0.3, -0.02])
    assert not plans.excludes_zero([-0.1, 0.3]) and not plans.excludes_zero([0.0, 0.2])


def test_the_committed_pc1_plans_are_valid():
    for plan_id in ("t55-finetune-200", "l7-documents-v2", "ca0-reduced"):
        plan = plans.load(plan_id)
        assert plans.problems(plan) == [], plan_id
    coding = plans.load("ca0-reduced")
    assert sorted(coding["stopping"]["task_order"]) == sorted(set(coding["stopping"]["task_order"]))
    assert len(coding["stopping"]["task_order"]) == coding["sample"]["n"]


# --------------------------------------------------------------------------- #
# Open WebUI's citations
# --------------------------------------------------------------------------- #

def test_open_webui_numbers_one_citation_per_distinct_document_and_the_answer_maps_back_to_files():
    sources = [{"source": {"id": "k1"}, "metadata": [{"source": "u/lease.md", "name": "lease.md"},
                                                     {"source": "u/lease.md", "name": "lease.md"},
                                                     {"source": "u/invoice.txt", "name": "invoice.txt"}]}]
    assert owui.citation_names(sources) == {1: "lease.md", 2: "invoice.txt"}
    answer = "The lease ends in March [1] and the invoice is due [2#1]; see also [7]."
    assert owui.cited_files(answer, sources, ["home/lease.md", "work/invoice.txt", "work/other.pdf"]) == \
        ["home/lease.md", "work/invoice.txt"]


# --------------------------------------------------------------------------- #
# The OpenAI proxy over Ollama
# --------------------------------------------------------------------------- #

def test_the_proxy_turns_tool_calls_both_ways_and_fits_the_context_without_shrinking_it():
    body = {"model": "qwen3.5:9b", "temperature": 0, "max_tokens": 50, "tools": [{"type": "function"}],
            "messages": [{"role": "user", "content": [{"type": "text", "text": "fix it"}]},
                         {"role": "assistant", "content": "", "tool_calls": [
                             {"id": "c1", "function": {"name": "terminal", "arguments": '{"command": "ls"}'}}]},
                         {"role": "tool", "tool_call_id": "c1", "content": "a.py"}]}
    request = proxy.to_ollama(body, 32768)
    assert request["options"] == {"temperature": 0, "num_predict": 50, "num_ctx": 32768}
    assert request["messages"][1]["tool_calls"] == [{"function": {"name": "terminal", "arguments": {"command": "ls"}}}]
    assert request["messages"][2]["tool_name"] == "terminal" and "think" not in request
    assert proxy.to_ollama(body, 32768, pinned=65536)["options"]["num_ctx"] == 65536
    big = {"model": "m", "messages": [{"role": "user", "content": "x" * 120_000}]}
    assert proxy.to_ollama(big, 32768)["options"]["num_ctx"] == 65536
    assert proxy.to_ollama({**body, "reasoning_effort": "none"}, 32768)["think"] is False
    reply = {"message": {"content": "", "thinking": "hm", "tool_calls": [{"function": {"name": "terminal",
                                                                                      "arguments": {"command": "ls"}}}]},
             "prompt_eval_count": 10, "eval_count": 3, "done_reason": "stop"}
    answer = proxy.to_openai(reply, "qwen3.5:9b")
    choice = answer["choices"][0]
    assert choice["finish_reason"] == "tool_calls" and choice["message"]["reasoning_content"] == "hm"
    assert json.loads(choice["message"]["tool_calls"][0]["function"]["arguments"]) == {"command": "ls"}
    assert answer["usage"] == {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}
    chunk = proxy.stream_chunks(answer).decode()
    assert chunk.endswith("data: [DONE]\n\n") and '"index": 0' in chunk


# --------------------------------------------------------------------------- #
# The OpenHands arm
# --------------------------------------------------------------------------- #

def _api(statuses: list[str], seen: list[str]) -> "oh.Api":
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/pause"):
            statuses[:] = ["paused"]
            return httpx.Response(200, json={})
        status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
        return httpx.Response(200, json={"execution_status": status,
                                         "metrics": {"accumulated_token_usage": {"prompt_tokens": 7}}})
    return oh.Api("http://oh", "k", httpx.Client(transport=httpx.MockTransport(handler)))


def test_a_conversation_that_finishes_inside_the_budget_is_not_paused():
    seen: list[str] = []
    clock = iter(range(0, 1000, 5))
    reason, info = oh.wait_conversation(_api(["idle", "running", "running", "finished"], seen), "c1", 600, 0,
                                        sleep=lambda _: None, clock=lambda: next(clock))
    assert reason == "finished" and oh.token_usage(info) == {"prompt_tokens": 7}
    assert not any(call.endswith("/pause") for call in seen)


def test_a_conversation_still_running_at_the_budget_is_paused_and_graded_as_it_is():
    seen: list[str] = []
    clock = iter(range(0, 10_000, 100))
    reason, info = oh.wait_conversation(_api(["running"], seen), "c1", 600, 0, sleep=lambda _: None,
                                        clock=lambda: next(clock))
    assert reason == "budget" and info["execution_status"] == "paused"
    assert "POST /api/conversations/c1/pause" in seen


def test_the_start_request_keeps_openhands_defaults_and_names_the_task_for_the_proxy():
    task = campaign.load_tasks("v2", ["11_failing_test_slug"])[0]
    body = oh.start_body(task, "qwen3.5:9b", "http://172.17.0.1:11435/v1")
    llm = body["agent_settings"]["llm"]
    assert llm["model"] == "openai/qwen3.5:9b" and llm["extra_headers"] == {"X-Bench-Task": task.key}
    assert set(llm) == {"usage_id", "model", "base_url", "api_key", "extra_headers"}       # the rest: its defaults
    assert body["workspace"]["working_dir"] == "/projects/11_failing_test_slug" and body["autotitle"] is False
    assert body["initial_message"]["content"][0]["text"] == task.spec["prompt"].strip()


# --------------------------------------------------------------------------- #
# The coding campaign
# --------------------------------------------------------------------------- #

def test_the_campaign_runs_the_plan_order_in_blocks_up_to_each_look_and_alternates_the_first_arm():
    plan = plans.load("ca0-reduced")
    found = campaign.blocks(plan)
    assert [len(block) for block in found] == [10, 9, 9]
    assert sum(found, []) == plan["stopping"]["task_order"]
    assert campaign.arm_order(0) == ("carlegid", "openhands") and campaign.arm_order(1) == ("openhands", "carlegid")


def test_the_campaign_reads_each_arms_rows_and_stops_only_on_a_clear_difference(tmp_path):
    results = tmp_path / "results.jsonl"
    tasks = [f"t{n:02d}" for n in range(10)]
    rows = [{"label": "r-carlegid", "id": task, "passed": True, "seconds": 100} for task in tasks]
    rows += [{"label": "r-openhands", "id": task, "passed": n < 1, "seconds": 0} for n, task in enumerate(tasks)]
    rows += [{"label": "r-openhands", "id": "skipped", "skipped": True}]
    results.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    meta = tmp_path / "meta"
    meta.mkdir()
    for task in tasks:
        (meta / f"{task}.json").write_text(json.dumps({"seconds": 300, "stop_reason": "finished"}), encoding="utf-8")
    merged = campaign.merged_rows(results, "r", meta)
    assert set(merged["openhands"]) == set(tasks) and merged["openhands"]["t03"]["seconds"] == 300
    analysis = campaign.compare(merged, tasks, 0.9834)
    assert analysis["resolved"]["difference"] == 0.9 and analysis["resolved"]["stopped"] is True
    assert analysis["seconds_median"]["difference"] == -200.0
    described = campaign.descriptive(merged, tasks)
    assert described["openhands"]["stop_reasons"] == {"finished": 10} and described["carlegid"]["false_done"] == 0
    met = campaign.thresholds_met(plans.load("ca0-reduced"), analysis, described)
    assert met == {"min_resolved_gain_ci_low": True, "max_false_done": True}
    even = {arm: {task: {"passed": n % 2 == 0, "seconds": 1} for n, task in enumerate(tasks)} for arm in campaign.ARMS}
    assert campaign.compare(even, tasks, 0.9834)["resolved"]["stopped"] is False


def test_the_lean_plan_runs_three_arms_and_compares_lean_with_full_first(tmp_path):
    """G2.1 (eval/plans/ca0-lean3.yaml): the arms come from the plan's conditions; both CarlEgid arms name their lean
    mode (on / off) and keep their own working copies; the primary interval is lean - full, the other pairs are
    described; the ca0 plans' commands and analysis are unchanged."""
    lean, trials4 = plans.load("ca0-lean3"), plans.load("ca0-trials4")
    assert plans.problems(lean, "ca0-lean3") == []
    arms = campaign.plan_arms(lean)
    assert arms == ("carlegid_lean", "carlegid", "openhands") and set(arms) <= set(campaign.KNOWN_ARMS)
    assert campaign.primary_pair(lean) == ("carlegid_lean", "carlegid")
    assert campaign.plan_arms(trials4) == campaign.ARMS and campaign.primary_pair(trials4) == campaign.ARMS
    assert campaign.arm_order(1, arms) == ("openhands", "carlegid", "carlegid_lean")
    command = campaign.bench_command(["19"], "carlegid_lean", "r-carlegid_lean", "http://e", tmp_path, tmp_path, arms)
    full = campaign.bench_command(["19"], "carlegid", "r-carlegid", "http://e", tmp_path, tmp_path, arms)
    assert command[command.index("--coding-lean-mode") + 1] == "on"
    assert full[full.index("--coding-lean-mode") + 1] == "off"
    assert command[command.index("--work-root") + 1] != full[full.index("--work-root") + 1]
    before = campaign.bench_command(["19"], "carlegid", "r-carlegid", "http://e", tmp_path, tmp_path)
    assert "--coding-lean-mode" not in before and before[before.index("--work-root") + 1] == str(tmp_path / "work")
    tasks = ["a", "b", "c", "d"]
    results = tmp_path / "results.jsonl"
    rows = [{"label": f"r-{arm}", "id": task, "passed": arm != "carlegid" or n < 2, "seconds": 10,
             "false_done": arm == "carlegid" and n == 3} for arm in arms[:2] for n, task in enumerate(tasks)]
    results.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    merged = campaign.merged_rows(results, "r", tmp_path / "meta", arms)
    assert list(merged) == list(arms) and merged["openhands"] == {}
    analysis = campaign.compare(merged, tasks, 0.95, campaign.primary_pair(lean))
    assert analysis["resolved"]["carlegid_lean"] == 1.0 and analysis["resolved"]["only_carlegid_lean"] == 2
    assert set(campaign.other_pairs(merged, tasks, 0.95, ("carlegid_lean", "carlegid"))) == {
        "carlegid_lean_vs_openhands", "carlegid_vs_openhands"}
    described = campaign.descriptive(merged, tasks)
    assert described["carlegid_lean"]["false_done"] == 0 and described["carlegid"]["false_done"] == 1
    assert campaign.thresholds_met(lean, analysis, described)["max_false_done"] is False


def test_the_dry_run_of_a_three_arm_plan_counts_every_arm():
    """The longest run of ca0-lean3 counts its three arms (two CarlEgid stream graces, one OpenHands pause per task),
    not two; a two-arm plan's estimate is unchanged."""
    found = campaign.estimate(plans.load("ca0-lean3"))
    grace = 2 * campaign.CARLEGID_GRACE_S + oh.PAUSE_WAIT_S
    assert found["arms"] == ["carlegid_lean", "carlegid", "openhands"]
    assert found["caps_only_s"] == 4 * 3 * 240
    assert found["longest_s"] == round(campaign.START_S + 4 * (3 * 240 + grace))
    text = campaign.format_estimate(found)
    assert "3 arms (carlegid_lean, carlegid, openhands)" in text and "both arms" not in text
    two = campaign.estimate(plans.load("ca0-trials4"))
    assert two["caps_only_s"] == 4 * 2 * 240
    assert two["longest_s"] == round(campaign.START_S + 4 * (2 * 240 + campaign.CARLEGID_GRACE_S + oh.PAUSE_WAIT_S))


def test_the_bench_waits_for_a_quiet_ollama_and_gives_up_after_its_limit():
    """Live 2026-12-13: another program's requests made CarlEgid's arm wait out every task with no token."""
    import coding_vs_openhands as bench
    from engine.llm.residency.ollama_clients import Client
    lines = []
    busy = iter([[Client(7, "gui")], [Client(7, "gui")], []])                     # still there 2 s later: counts
    assert bench.ollama_quiet(60, lines.append, poll_s=0, probe=lambda url: next(busy))
    assert lines == ["waiting: gui (pid 7) is asking Ollama something"]
    assert not bench.ollama_quiet(0, lines.append, poll_s=0, probe=lambda url: [Client(7, "gui")])
    assert bench.ollama_quiet(0, lines.append, poll_s=0, probe=lambda url: None)     # cannot be told: goes on


def test_keep_measures_reaches_carlegids_arms_only_and_the_context_breakdown_is_summed(tmp_path):
    # lean3-3 ran in temporary chats: no trace, no context breakdown, no calibration was kept ("calls 0"): kept by
    # default since BENCH-HONEST, a plan opts out with frozen.keep_measures: false
    kept = campaign.bench_command(["19"], "carlegid", "r", "http://e", tmp_path, tmp_path, keep_measures=True)
    assert "--keep-measures" in kept
    assert "--keep-measures" in campaign.bench_command(["19"], "carlegid", "r", "http://e", tmp_path, tmp_path)
    assert "--keep-measures" not in campaign.bench_command(["19"], "carlegid", "r", "http://e", tmp_path, tmp_path,
                                                           keep_measures=False)
    assert "--keep-measures" not in campaign.bench_command(["19"], "openhands", "r", "", tmp_path, tmp_path,
                                                           keep_measures=True)
    turns = importlib.import_module("coding_bench_turns")
    breakdown = {"available": True, "parts": [{"id": "system", "tokens": 2400}, {"id": "tools", "tokens": 3100},
                                              {"id": "conversation", "tokens": "x"}, "junk"]}
    assert turns.context_parts(breakdown) == {"system": 2400, "tools": 3100}
    assert turns.context_parts({}) == {}
