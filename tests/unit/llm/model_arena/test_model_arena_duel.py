"""
UNS-6, the Model Arena run (engine/llm/model_arena/duel.py, memory.py, turns.py) on fake backends: on a small GPU the
two models are never loaded together and the chat's resident model is unloaded to make room, then loaded again with
the context it had; on a large one nothing is unloaded between them; the deltas are throttled; the measurements come
from Ollama's final record and the GPU probe; a chat turn that starts makes the run yield (and skips the reload); the
owner's stop closes Ollama's stream; a failing model leaves the other one answering; blind mode hides names and numbers.
"""

from __future__ import annotations

import asyncio

from engine.llm.model_arena import duel
from engine.llm.model_arena.memory import ArenaMemory
from engine.llm.model_arena.request import ArenaRequest
from engine.llm.model_arena.votes import ArenaVotes
from tests.unit.llm.model_arena.fakes import GB, FakeInfo, FakeOllama, gpu_probe, services

RESIDENT = {"name": "chat:9b", "size": 6 * GB, "size_vram": 6 * GB, "context_length": 16384}
INFOS = (FakeInfo("alpha:4b"), FakeInfo("beta:8b", capabilities=["completion", "thinking"]))


def _run(svc, request=None, chat_running=lambda: False, stop=None, store=None, **options):
    events: list[dict] = []

    async def go():
        memory = ArenaMemory(svc, poll_s=0.001, wait_s=0.05)
        return await duel.run(svc, request or ArenaRequest("Why is the sky blue?", "alpha:4b", "beta:8b"), INFOS,
                              events.append, stop or asyncio.Event(), chat_running, store=store, memory=memory,
                              throttle_s=options.pop("throttle_s", 0.0), sample_s=0.001, **options)

    done = asyncio.run(go())
    return done, events


def _kinds(events):
    return [event["type"] for event in events]


def test_small_gpu_one_after_the_other_and_the_resident_model_comes_back(tmp_path):
    ollama = FakeOllama(loaded=[RESIDENT])
    svc = services(ollama, capacity=1)
    done, events = _run(svc, store=ArenaVotes(tmp_path / "votes.sqlite3"), gpu_probe=gpu_probe([1200, 5600, 5900]))
    assert ollama.together_seen == [{"alpha:4b"}, {"beta:8b"}]                  # never both, never beside the chat's
    assert ollama.names() == ["chat:9b"]                                         # as it was before the run
    assert ("chat", "chat:9b", {"num_ctx": 16384}, 0) in ollama.calls           # loaded again with its own context
    assert ollama._loaded_context == {"chat:9b": 16384}                          # the client's record put back
    assert done["votable"] and done["restored"]["reloaded"] == ["chat:9b"]
    assert set(done["restored"]["unloaded"]) == {"beta:8b"}
    assert svc.residency.turns == ["started", "finished"]
    start = events[0]
    assert start["type"] == "start" and start["together"] is False and start["models"] == {"a": "alpha:4b", "b": "beta:8b"}
    results = {event["slot"]: event["metrics"] for event in events if event["type"] == "result"}
    first = results["a"]
    assert first["output_tokens"] == 6 and first["tokens_per_s"] == 30.0 and first["prompt_tokens"] == 12
    assert first["load_ms"] == 1500 and first["ttft_ms"] is not None and first["warm"] is False
    assert first["planned_mb"] == 4004 and first["context"] == 4096 and first["model_vram_mb"] == 5 * 1024
    assert first["gpu_peak_mb"] >= 5600 and first["gpu_total_mb"] == 8192
    text = "".join(event["text"] for event in events if event["type"] == "delta" and event["slot"] == "a")
    assert text == "w0 w1 w2 w3 w4 w5 "
    assert _kinds(events)[-1] == "done"


def test_large_gpu_keeps_both_and_touches_nothing_it_did_not_load():
    ollama = FakeOllama(loaded=[RESIDENT])
    svc = services(ollama, capacity=3)
    done, events = _run(svc)
    assert ollama.together_seen == [{"chat:9b", "alpha:4b"}, {"chat:9b", "alpha:4b", "beta:8b"}]
    assert ("unload", "chat:9b") not in ollama.calls and not done["restored"]["reloaded"]
    assert ollama.names() == ["chat:9b"] and events[0]["together"] is True


def test_the_deltas_are_throttled():
    ollama = FakeOllama(pieces=40)
    svc = services(ollama, capacity=3)
    ticks = iter(range(10_000))
    _, events = _run(svc, throttle_s=10, clock=lambda: next(ticks))             # one flush every 10 clock reads
    deltas = [event for event in events if event["type"] == "delta" and event["slot"] == "a"]
    assert 1 < len(deltas) < 40
    assert "".join(event["text"] for event in deltas) == "".join(f"w{i} " for i in range(40))


def test_a_chat_turn_that_starts_makes_the_run_yield_without_reloading():
    ollama = FakeOllama(loaded=[RESIDENT])
    svc = services(ollama, capacity=1)
    asked = []

    def chat_running():                          # the chat starts after the first answer
        asked.append(1)
        return any(call[0] == "stream" for call in ollama.calls) and len(asked) > 3

    done, events = _run(svc, chat_running=chat_running, throttle_s=0)
    assert "yielded" in _kinds(events) and [c[1] for c in ollama.calls if c[0] == "stream"] == ["alpha:4b"]
    assert done["votable"] is False and done["restored"]["skipped"] == "chat"
    assert not any(call[0] == "chat" for call in ollama.calls)                  # the chat's turn loads its own model


def test_the_owners_stop_closes_ollamas_stream():
    ollama = FakeOllama(pieces=50, delay_s=0.001)
    svc = services(ollama, capacity=1)
    stop = asyncio.Event()
    events: list[dict] = []

    def emit(event):
        events.append(event)
        if event["type"] == "delta":
            stop.set()

    async def go():
        return await duel.run(svc, ArenaRequest("hi", "alpha:4b", "beta:8b"), INFOS, emit, stop, lambda: False,
                              memory=ArenaMemory(svc, poll_s=0.001, wait_s=0.05), throttle_s=0.0)

    done = asyncio.run(go())
    result = next(event for event in events if event["type"] == "result")
    assert result["metrics"]["stopped"] == "owner" and ollama.closed == ["alpha:4b"]
    assert [c[1] for c in ollama.calls if c[0] == "stream"] == ["alpha:4b"] and done["votable"] is False
    assert ollama.names() == []


def test_a_failing_model_leaves_the_other_answering(tmp_path):
    ollama = FakeOllama(loaded=[RESIDENT], fail={"alpha:4b"})
    svc = services(ollama, capacity=1)
    done, events = _run(svc, store=ArenaVotes(tmp_path / "votes.sqlite3"))
    errors = [event for event in events if event["type"] == "error"]
    assert errors and errors[0]["slot"] == "a" and "refused" in errors[0]["text"]
    assert any(event["type"] == "result" and event["slot"] == "b" for event in events)
    assert done["votable"] is False and ollama.names() == ["chat:9b"]


def test_blind_mode_hides_names_and_numbers_until_the_vote(tmp_path):
    store = ArenaVotes(tmp_path / "votes.sqlite3")
    ollama = FakeOllama()
    svc = services(ollama, capacity=1)
    request = ArenaRequest("hi", "alpha:4b", "beta:8b", blind=True)
    done, events = _run(svc, request=request, store=store)
    assert "models" not in events[0] and done["votable"]
    assert all("metrics" not in event for event in events if event["type"] == "result")
    revealed = store.vote(done["run_id"], "b")
    assert revealed["models"] == {"a": "alpha:4b", "b": "beta:8b"} and revealed["blind"] is True
    assert revealed["metrics"]["a"]["output_tokens"] == 6


def test_reasoning_only_for_models_that_have_it_and_the_system_prompt_goes_first():
    ollama = FakeOllama()
    svc = services(ollama, capacity=3)
    _run(svc, request=ArenaRequest("hi", "alpha:4b", "beta:8b", system="Be brief.", think=True, temperature=0.2,
                                   max_tokens=64))
    streams = [call for call in ollama.calls if call[0] == "stream"]
    assert [call[3] for call in streams] == [None, True]                          # alpha has no reasoning
    assert streams[0][4] == ["system", "user"]
    assert streams[0][2] == {"temperature": 0.2, "num_predict": 64, "num_ctx": 4096}


def test_the_offered_models_are_local_chat_models_only():
    svc = services(FakeOllama())
    offered = asyncio.run(svc.models.list_models())
    assert [m.name for m in duel.arena_models(offered)] == ["alpha:4b", "beta:8b"]
