"""
RSN-10, the small CPU model's client (engine/agents/reasoning/assistant.py, switch reasoning.assistant_model), offline
with a fake model answering in llama-server's shape (tests/fixtures/reasoning/assistant_recorded.json): the compact
sub-problem (no file, no chat), the schema-constrained request without tools, a hint into the free slot as the
lowest source, an abstain or any wrong answer left out, the 3 s timeout and a refused connection falling back to
today, the server never asked while the slot is held (recorded as suppressed), loopback only, the capped CPU threads
of the experiment's command, the switch, and the cost on the turn path.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx

from engine.agents.intent import IntentContract
from engine.agents.reasoning import assistant, slot
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import Exposure

RECORDED = json.loads((Path(__file__).resolve().parents[3] / "fixtures" / "reasoning" /
                       "assistant_recorded.json").read_text(encoding="utf-8"))
ROUTE = {"entities": ["depots", "roads"], "objective": {"sense": "min", "of": "travel time from depot A to B"},
         "relations": [{"kind": "connects", "between": ["depots", "roads"]}],
         "variables": [{"name": "path", "domain": "order"}], "properties": ["nonnegative_costs"],
         "quantities": {"depots": 40}, "essential": ["roads are one-way", "weights are minutes"],
         "conventions": ["the depot names"]}


def structure(objective: str = "min") -> rep.ProblemStructure:
    parsed, errors = rep.parse_object({**ROUTE, "objective": {"sense": objective, "of": ROUTE["objective"]["of"]}})
    assert parsed is not None and not errors, errors
    return parsed


def fake_model(seen: list, delay_s: float = 0.0) -> httpx.MockTransport:
    async def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((str(request.url), body))
        if delay_s:
            await asyncio.sleep(delay_s)
        objective = json.loads(body["messages"][1]["content"])["objective"]
        return httpx.Response(200, json=RECORDED[objective])

    return httpx.MockTransport(answer)


def settings(**values) -> SimpleNamespace:
    reasoning = {"assistant_model": True, "assistant_url": "http://127.0.0.1:8799", "assistant_timeout_s": 3.0,
                 "assistant_threads": 2, "assistant_name": "", **values}
    return SimpleNamespace(reasoning=SimpleNamespace(**reasoning))


def loop_with(config: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(_services=SimpleNamespace(settings=config), intent=IntentContract(goal="route"),
                           _trace=None)


def test_the_request_is_the_compact_sub_problem_schema_constrained_and_without_tools():
    body = assistant.request_body(structure())
    user = json.loads(body["messages"][1]["content"])
    assert user == {"objective": "min", "relations": ["connects"], "constraints": [], "domains": ["order"],
                    "properties": ["nonnegative_costs"], "quantities": 1,
                    "essential": ["roads are one-way", "weights are minutes"]}
    assert "the depot names" not in json.dumps(body) and "travel time" not in json.dumps(body)
    assert "tools" not in body and body["temperature"] == 0
    assert body["response_format"]["json_schema"]["schema"] == assistant.ANSWER_SCHEMA


def test_a_hint_takes_the_free_slot_as_the_lowest_source():
    seen: list = []
    loop, exposure = loop_with(settings()), Exposure()
    found = asyncio.run(assistant.apply_turn(loop, loop.intent, structure(), exposure, fake_model(seen)))
    assert found.outcome == assistant.HINT and seen[0][0] == "http://127.0.0.1:8799/v1/chat/completions"
    assert exposure.hint_source == slot.ASSISTANT and exposure.chosen.startswith("assistant@1:")
    assert loop.intent.hint == slot.PREFIX + ("(from a small helper model) Shortest paths with non-negative weights: "
                                              "Dijkstra from the source, stopping at the target.")
    assert exposure.assistant["outcome"] == "hint" and exposure.item_ms["assistant"] >= 0
    # any higher source displaces it, recorded
    assert slot.place(loop.intent, exposure, slot.EXPERIENCE, "exp@1", "an experience")
    assert exposure.suppressed[slot.ASSISTANT].startswith("assistant@1:") and exposure.hint_source == slot.EXPERIENCE


def test_an_abstain_or_a_wrong_answer_leaves_the_slot_as_it_was():
    for objective, outcome, reason in (("count", "abstain", "the model abstained"),
                                       ("decide", "fallback", "unreadable answer"),
                                       ("find", "fallback", "hint not one short line of text"),
                                       ("estimate", "fallback", "answer outside the schema")):
        loop, exposure = loop_with(settings()), Exposure()
        found = asyncio.run(assistant.apply_turn(loop, loop.intent, structure(objective), exposure, fake_model([])))
        assert (found.outcome, found.reason) == (outcome, reason)
        assert loop.intent.hint == "" and not exposure.hint_sent and exposure.assistant["outcome"] == outcome


def test_the_timeout_and_a_refused_connection_fall_back_to_today():
    loop, exposure = loop_with(settings(assistant_timeout_s=0.2)), Exposure()
    started = time.perf_counter()
    found = asyncio.run(assistant.apply_turn(loop, loop.intent, structure(), exposure, fake_model([], delay_s=2.0)))
    assert found.outcome == "fallback" and found.reason == "timeout after 0.2 s"
    assert time.perf_counter() - started < 1.5 and loop.intent.hint == ""

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    found = asyncio.run(assistant.ask(settings(), structure(), httpx.MockTransport(refuse)))
    assert (found.outcome, found.reason) == ("fallback", "ConnectError")


def test_only_a_loopback_server_is_asked():
    for url in ("", "http://192.168.1.4:8799", "https://example.com", "http://localhost.example.com:8799"):
        seen: list = []
        found = asyncio.run(assistant.ask(settings(assistant_url=url), structure(), fake_model(seen)))
        assert found.outcome == "fallback" and found.reason.startswith("no local server") and not seen
    assert assistant.local_url("http://localhost:8799") and assistant.local_url("http://[::1]:8799")


def test_with_the_slot_held_the_server_is_not_asked_and_it_is_suppressed():
    seen: list = []
    loop, exposure = loop_with(settings()), Exposure()
    slot.place(loop.intent, exposure, slot.METHOD, "dijkstra@1", "Dijkstra")
    found = asyncio.run(assistant.apply_turn(loop, loop.intent, structure(), exposure, fake_model(seen)))
    assert found.outcome == "not_asked" and not seen
    assert exposure.suppressed == {slot.ASSISTANT: "not asked: slot held by method"}
    assert exposure.hint_source == slot.METHOD


def test_the_experiments_server_is_cpu_only_with_capped_threads():
    command = assistant.server_command("", "/models/small.gguf", 8799, threads=16, cores=8)
    assert command == ["llama-server", "-m", "/models/small.gguf", "--host", "127.0.0.1", "--port", "8799", "-ngl",
                       "0", "--threads", "4", "--threads-batch", "4", "-c", "2048", "--parallel", "1"]
    assert assistant.threads_for(2, cores=8) == 2 and assistant.threads_for(0, cores=1) == 1


def test_the_switch_decides_through_the_turn(monkeypatch):
    calls: list = []

    async def fake_ask(config, found, transport=None):
        calls.append(found.objective)
        return assistant.Answer(assistant.HINT, hint="Try Dijkstra.", ms=1.0)

    monkeypatch.setattr(assistant, "ask", fake_ask)
    line = json.dumps(ROUTE)
    off = loop_with(SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True)))
    asyncio.run(reasoning_turn.after_contract_async(off, {"structure": line}))
    assert not calls and off.intent.hint == "" and off.reasoning_exposure.assistant == {}
    on = loop_with(settings(problem_structure=True))
    asyncio.run(reasoning_turn.after_contract_async(on, {"structure": line}))
    assert calls == ["min"] and on.reasoning_exposure.hint_source == slot.ASSISTANT
    assert assistant.enabled(settings()) and not assistant.enabled(SimpleNamespace(reasoning=SimpleNamespace()))


def test_the_cost_on_the_turn_path_with_the_fake_model():
    times = []
    for _ in range(20):
        loop, exposure = loop_with(settings()), Exposure()
        asyncio.run(assistant.apply_turn(loop, loop.intent, structure(), exposure, fake_model([])))
        times.append(exposure.item_ms["assistant"])
    times.sort()
    print(f"\nassistant client round trip (fake model, no inference): median {times[10]:.2f} ms, max {times[-1]:.2f} ms")
    assert times[10] < 200
