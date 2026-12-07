"""
TM-7's harness (scripts/eval/tool_choice_live_eval.py) with a stub model: the case file, the tool list a turn
starts with, the payload Ollama receives, the scoring of hits / alternatives / find_tools / false calls / argument
validity, and the shared-GPU stops. No model, no network.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import tempfile
import time
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("eval")
harness = importlib.import_module("tool_choice_live_eval")


@pytest.fixture(scope="module")
def built():
    with tempfile.TemporaryDirectory() as folder:
        yield asyncio.run(harness.build_toolset(False, Path(folder) / "none.npz", Path(folder)))


def case(case_id: str, kind: str, request: str, accept: list[str], **extra) -> dict:
    return {"id": case_id, "kind": kind, "lang": "en", "request": request, "accept": accept, **extra}


def answer(name: str | None = None, arguments=None, **counts) -> dict:
    message = {"role": "assistant", "content": "" if name else "Paris."}
    if name:
        message["tool_calls"] = [{"function": {"name": name, "arguments": arguments if arguments is not None else {}}}]
    return {"message": message, "prompt_eval_count": counts.get("prompt", 1000), "eval_count": counts.get("eval", 20)}


def stub(answers: dict[str, dict], seen: list | None = None):
    def chat(payload: dict) -> dict:
        if seen is not None:
            seen.append(payload)
        return answers[payload["messages"][-1]["content"]]
    return chat


def test_the_case_file_is_valid_and_fixed(built):
    toolset, _index, _settings = built
    cases = harness.load_cases()
    assert harness.validate(cases, toolset.known()) == []
    assert harness.counts(cases) == {"natural": 40, "ambiguous": 15, "no_tool": 15, "flat": 5, "catalogue": 5}
    flat = {name for item in cases if item["kind"] == "flat" for name in item["accept"]}
    assert flat == set(harness.FLAT_TOOLS)
    assert harness.main(["--validate", "--no-dense"]) == 0


def test_validation_names_bad_cases(built):
    toolset, _index, _settings = built
    problems = harness.validate([case("x", "natural", "do it", ["no_such_tool"]),
                                 case("x", "ambiguous", "do it", ["read_file"]),
                                 case("y", "no_tool", "", ["read_file"]),
                                 case("z", "flat", "calc", ["business_calc"]),
                                 {"_error": "line 5: bad json"}], toolset.known())
    assert "x: unknown tool 'no_such_tool'" in problems and "x: missing or duplicate id" in problems
    assert "x: a ambiguous case accepts 2 tool(s), not 1" in problems
    assert "y: no request" in problems and "y: a no_tool case accepts 0 tool(s), not 1" in problems
    assert "z: a flat case offers its tool in extra_tools" in problems and "line 5: bad json" in problems


def test_the_payload_carries_the_turns_real_tool_list(built):
    toolset, _index, _settings = built
    flat = case("f", "flat", "Break-even: fixed costs 30000, price 25, variable cost 10", ["business_calc"],
                extra_tools=list(harness.FLAT_TOOLS))
    offered = asyncio.run(toolset.offered(flat))
    names = [tool.name for tool in offered]
    assert "find_tools" in names and set(harness.FLAT_TOOLS) <= set(names)
    payload = harness.chat_payload("m", flat["request"], harness.wire_tools(offered), think=False)
    assert payload["options"]["temperature"] == 0 and payload["think"] is False and payload["stream"] is False
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]
    wired = {tool["function"]["name"]: tool for tool in payload["tools"]}
    assert set(wired) == set(names)
    assert wired["business_calc"]["function"]["parameters"]["properties"]["kind"]["enum"][0] == "break_even"
    find_tools = toolset.get("find_tools").definition().description
    assert "'<tool> <operation>'" in find_tools               # agent.tool_operation_help: the variant is applied


def test_scoring_of_every_kind(built):
    toolset, index, _settings = built
    cases = [
        case("hit", "natural", "Read the file notes/todo.txt", ["read_file"]),
        case("bad", "natural", "Read the file notes/old.txt please", ["read_file"]),
        case("none", "natural", "Read the file notes/new.txt now", ["read_file"]),
        case("made", "natural", "Open the pod bay doors", ["read_file"]),
        case("alt", "ambiguous", "Where is the class UserStore used?", ["search_code", "code_navigation"]),
        case("quiet", "no_tool", "What is the capital of France?", []),
        case("noisy", "no_tool", "What is the capital of Italy?", []),
        case("detail", "catalogue", "Use the math tool to solve x^3 - 2x - 5 = 0", ["math"]),
        case("search", "natural", "Pause the song that is playing", ["media_control"]),
        case("calc", "flat", "Break-even: fixed costs 30000, price 25, variable cost 10", ["business_calc"],
             extra_tools=list(harness.FLAT_TOOLS)),
    ]
    answers = {
        cases[0]["request"]: answer("read_file", {"path": "notes/todo.txt"}),
        cases[1]["request"]: answer("read_file", {"file": 3}),
        cases[2]["request"]: answer(),
        cases[3]["request"]: answer("open_pod_bay_doors", {}),
        cases[4]["request"]: answer("code_navigation", json.dumps({"action": "references", "symbol": "UserStore"})),
        cases[5]["request"]: answer(),
        cases[6]["request"]: answer("web_search", {"query": "capital of Italy"}),
        cases[7]["request"]: answer("find_tools", {"query": "math solve"}),
        cases[8]["request"]: answer("find_tools", {"query": "pause the music player"}),
        cases[9]["request"]: answer("business_calc", {"kind": "break_even", "fixed_costs": 30000, "price": 25,
                                                      "variable_cost": 10}),
    }
    seen: list = []
    result = asyncio.run(harness.run(cases, toolset, stub(answers, seen), "m", index=index, log=lambda line: None))
    rows = {row["id"]: row for row in result["rows"]}
    assert result["complete"] and len(seen) == len(cases)
    assert rows["hit"]["hit"] and rows["hit"]["args_valid"] is True and rows["hit"]["offered"]
    assert rows["bad"]["hit"] and rows["bad"]["args_valid"] is False and rows["bad"]["violations"]
    assert rows["none"]["no_call"] and not rows["none"]["reached"]
    assert rows["made"]["unknown"] and not rows["made"]["hit"]
    assert rows["alt"]["hit"] and rows["alt"]["alternative"]
    assert not rows["quiet"]["false_call"] and rows["noisy"]["false_call"]
    assert rows["detail"]["found"] and rows["detail"]["reached"] and not rows["detail"]["hit"]
    assert rows["search"]["found"]                                  # find_tools' own search reaches it
    assert rows["calc"]["hit"] and rows["calc"]["args_valid"] is True
    summary = result["summary"]
    assert summary["no_tool"] == {"cases": 2, "false_call": 0.5, "called": ["web_search"]}
    assert summary["natural"]["cases"] == 5 and summary["natural"]["hit"] == 0.4
    assert summary["natural"]["misses"] == ["none", "made"]
    assert summary["ambiguous"]["alternative"] == 1.0 and summary["catalogue"]["found"] == 1.0
    assert summary["prompt_tokens_mean"] == 1000 and "ms_median" in summary


def test_the_run_stops_for_time_and_for_a_chat(built):
    toolset, index, _settings = built
    cases = [case(f"q{n}", "no_tool", f"Question number {n}?", []) for n in range(8)]
    answers = {item["request"]: answer() for item in cases}
    late = asyncio.run(harness.run(cases, toolset, stub(answers), "m", index=index, deadline=time.monotonic() - 1,
                                   log=lambda line: None))
    assert late["rows"] == [] and late["stopped"] == "time limit after 0 cases" and not late["complete"]
    busy = asyncio.run(harness.run(cases, toolset, stub(answers), "m", index=index, busy=lambda: ["chat"],
                                   log=lambda line: None))
    assert len(busy["rows"]) == harness.CHECK_CHATS_EVERY and "a chat started" in busy["stopped"]


def test_a_failed_request_is_a_row(built):
    toolset, index, _settings = built

    def broken(payload):
        raise OSError("connection refused")

    result = asyncio.run(harness.run([case("x", "natural", "Read the file a.txt", ["read_file"])], toolset, broken,
                                     "m", index=index, log=lambda line: None))
    assert result["rows"][0]["error"] == "connection refused" and result["rows"][0]["no_call"]


def test_no_live_run_while_a_chat_is_in_progress(monkeypatch, capsys):
    monkeypatch.setattr(harness, "chats_in_progress", lambda: ["c1"])
    monkeypatch.setattr(harness, "_get", lambda *a, **k: pytest.fail("Ollama must not be asked"))
    assert harness.main(["--model", "m", "--no-dense", "--limit", "1"]) == 3
    assert "not started: 1 chat(s) in progress" in capsys.readouterr().out


def test_tool_calls_parse_text_arguments():
    calls = harness.tool_calls({"message": {"tool_calls": [{"function": {"name": "a", "arguments": '{"x": 1}'}},
                                                           {"function": {"name": "b", "arguments": "not json"}}]}})
    assert calls == [("a", {"x": 1}), ("b", "not json")]


def test_the_core_arm_offers_the_base_set_and_the_cases_own_tools(built):
    from engine.agents.tool_choice.tool_selector import core_tools

    toolset, _index, settings = built
    flat = case("f", "flat", "Break-even: fixed costs 30000, price 25, variable cost 10", ["business_calc"],
                extra_tools=list(harness.FLAT_TOOLS))
    mail = case("m", "natural", "Send an email to the team about tomorrow's meeting", ["send_email"])
    core = harness.Toolset(settings, toolset.selector, toolset.registry, "core")
    full_names = [tool.name for tool in asyncio.run(toolset.offered(mail))]
    core_names = [tool.name for tool in asyncio.run(core.offered(mail))]
    assert set(core_names) == {t.name for t in toolset.registry.select(list(core_tools()), computer_access=True)}
    assert len(core_names) < len(full_names) and "find_tools" in core_names
    assert set(harness.FLAT_TOOLS) <= {tool.name for tool in asyncio.run(core.offered(flat))}
    assert toolset.extras == "full"
