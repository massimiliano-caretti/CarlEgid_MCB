"""
Cold vs cached prompt-reading speed (engine/llm/residency/prefill_cache.py + strategy_budget.SpeedStore).

  1. the tracker: loads, extensions, another system prompt, partial sharing, failed calls, num_ctx changes;
  2. the real OllamaClient (mock transport) tracks every chat call and forgets an unloaded model;
  3. the speed store: a cache hit never enters the cold statistic; Speeds uses it only with the setting on
     (off = the whole-prompt ratio, as before); the model card shows the cold speed;
  4. the agent loop: the trace records the new tokens and the CPU-only planner learns only from the uncached part.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

from engine.agents.strategy import strategy_budget as S
from engine.llm.residency.prefill_cache import LOAD_S, PrefillTracker, new_prompt_tokens
from tests.unit.agents.loop.test_agent_robustness import harness, run_turn  # noqa: F401  (fixture: real AgentLoop)

SYSTEM = {"role": "system", "content": "You are CarlEgid."}


def run(coroutine):
    return asyncio.run(coroutine)


def call(tracker, model, messages, prompt, load_s=0.0, num_ctx=8192, tools=None):
    final = {"prompt_eval_count": prompt, "load_duration": int(load_s * 1e9)}
    return tracker.observe(model, tracker.signature(messages, tools, num_ctx), final)


# --------------------------------------------------------------------------- #
# 1. Tracker
# --------------------------------------------------------------------------- #

def test_tracker_classifies_the_calls():
    t = PrefillTracker()
    first = [SYSTEM, {"role": "user", "content": "hi"}]
    assert call(t, "m", first, 3000) is None                                  # nothing known about the slot
    assert call(t, "m", [], 0, load_s=5) is None                              # a warm-up load: no counts
    t2 = PrefillTracker()
    assert call(t2, "m", [], 1, load_s=5) == 1                                # loaded for the call
    assert call(t2, "m", first, 3000) == 3000                                 # after an empty request: all new
    second = first + [{"role": "assistant", "content": "hello"}, {"role": "user", "content": "more"}]
    assert call(t2, "m", second, 3200) == 200                                 # extension: only the new part
    assert call(t2, "m", second + [{"role": "user", "content": "x"}], 150) == 150   # runtime counting read tokens only
    other = [{"role": "system", "content": "Another prompt."}, {"role": "user", "content": "x"}]
    assert call(t2, "m", other, 900) == 900                                   # another system prompt: all
    branch = [other[0], {"role": "user", "content": "different"}]
    assert call(t2, "m", branch, 950) is None                                 # only a part shared: unknown
    assert call(t2, "m", branch + [{"role": "user", "content": "y"}], 1000, num_ctx=16384) == 1000   # reload
    assert call(t2, "m", branch, 1000, load_s=LOAD_S + 1) == 1000             # a load: all
    assert call(t2, "m", branch + [{"role": "user", "content": "z"}], 1100, tools=[{"x": 1}]) is None   # other tools


def test_a_failed_call_makes_the_slot_unknown_and_results_are_read_once():
    t = PrefillTracker()
    msgs = [SYSTEM, {"role": "user", "content": "hi"}]
    call(t, "m", msgs, 10, load_s=3)
    assert call(t, "m", msgs + [{"role": "user", "content": "a"}], 0) is None  # no counts: a failed call
    assert call(t, "m", msgs + [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}], 16000) is None
    final = {"prompt_eval_count": 50, "load_duration": int(2e9)}
    t.observe("m", t.signature(msgs, None, 1), final)
    assert t.new_tokens(final) == 50 and t.new_tokens(final) is None
    assert new_prompt_tokens(SimpleNamespace(), final) is None                # a client without a tracker


# --------------------------------------------------------------------------- #
# 2. OllamaClient
# --------------------------------------------------------------------------- #

def test_ollama_client_tracks_every_chat_call(monkeypatch):
    from engine.llm.backends import ollama_client as module
    from engine.llm.backends.ollama_client import OllamaClient

    answers = iter([{"prompt_eval_count": 3000, "load_duration": int(4e9)},
                    {"prompt_eval_count": 3300, "load_duration": int(1e6)},
                    {"prompt_eval_count": 3500, "load_duration": int(1e6)}])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/generate":                               # the unload request
            return httpx.Response(200, json={})
        body = {"message": {"role": "assistant", "content": "ok"}, "done": True, **next(answers)}
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, content=json.dumps(body).encode())
        return httpx.Response(200, json=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    client = OllamaClient("http://ollama.test")
    first = [SYSTEM, {"role": "user", "content": "hi"}]

    async def scenario():
        finals = []
        async for chunk in client.chat_stream("m", first, options={"num_ctx": 8192}):
            finals.append(chunk)
        cold = new_prompt_tokens(client, finals[-1])
        finals = []
        second = first + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "next"}]
        async for chunk in client.chat_stream("m", second, options={"num_ctx": 8192}):
            finals.append(chunk)
        warm = new_prompt_tokens(client, finals[-1])
        await client.unload_model("m")
        await client.chat("m", second + [{"role": "user", "content": "again"}], options={"num_ctx": 8192})
        return cold, warm, client.prefill._last.get("m") is not None
    cold, warm, known = run(scenario())
    assert (cold, warm, known) == (3000, 300, True)


# --------------------------------------------------------------------------- #
# 3. Speed store, Speeds, model card
# --------------------------------------------------------------------------- #

def test_cache_hits_never_enter_the_cold_statistic():
    store = S.SpeedStore(None)
    for _ in range(3):
        store.record_call("m", "x", 12000, 30.0, 300, 10.0, new_prompt_tokens=12000, load_s=40.0)   # cold: 400 tok/s
    for _ in range(10):
        store.record_call("m", "x", 12500, 1.25, 300, 10.0, new_prompt_tokens=500)    # cache hit: 10,000 "tok/s"
    store.record_call("m", "x", 12500, 1.0, 300, 10.0, new_prompt_tokens=None)         # unknown: no cold sample
    entry = store.entry("m", "x")
    assert entry["prefill_tps"] > 5000                                    # the old statistic, inflated as before
    assert 390 <= entry["cold_prefill_tps"] <= 410 and entry["cold_prefill_samples"] == 13
    assert round(entry["load_s"]) == 40
    cold, legacy = S.Speeds.from_entry(entry, cold=True), S.Speeds.from_entry(entry)
    assert round(cold.prefill_tps) == 400 and legacy.prefill_tps > 5000
    assert cold.step_prompt_tokens < 2000 < legacy.step_prompt_tokens     # new tokens per step vs whole prompts
    assert cold.cold_start_s() > 10 * legacy.cold_start_s()
    assert cold.load_s == 40.0


def test_cold_statistic_needs_its_own_samples_and_the_setting():
    store = S.SpeedStore(None)
    for _ in range(3):
        store.record_call("m", "x", 12000, 1.0, 300, 10.0)                # old callers: no new-token count
    entry = store.entry("m", "x")
    assert S.Speeds.from_entry(entry) is not None and S.Speeds.from_entry(entry, cold=True) is None
    assert S.cold_prefill_stats(SimpleNamespace()) is True
    assert S.cold_prefill_stats(SimpleNamespace(performance=SimpleNamespace(cold_prefill_stats=False))) is False


def test_model_card_shows_the_cold_reading_speed(services, monkeypatch):
    from engine.llm.catalogue import model_card

    monkeypatch.setattr("engine.llm.speeds.machine._MACHINE", ["x"])
    S.forget_stores()
    store = S.store_for(services)
    for _ in range(3):
        store.record_call("m", "x", 12000, 30.0, 300, 10.0, new_prompt_tokens=12000)
    store.record_call("m", "x", 12000, 0.5, 300, 10.0, new_prompt_tokens=200)
    assert round(model_card._speeds(services, "m", "x")["prefill_tps"]) < 1000
    services.settings.performance.cold_prefill_stats = False
    assert model_card._speeds(services, "m", "x")["prefill_tps"] > 1000           # as before
    S.forget_stores()


# --------------------------------------------------------------------------- #
# 4. Agent loop
# --------------------------------------------------------------------------- #

def _tracked(h):
    """Each call's prompt is 400 tokens longer than the last one (3000 first); calls go through a real tracker."""
    tracker = PrefillTracker()
    h.fake.prefill = tracker
    original = h.fake.chat_stream
    sizes = iter(range(3000, 10 ** 6, 400))

    async def chat_stream(model, messages, tools=None, think=None, options=None):
        signature = tracker.signature(messages, tools, options.get("num_ctx"))
        async for chunk in original(model, messages, tools=tools, think=think, options=options):
            if chunk.get("done"):
                chunk.update(prompt_eval_count=next(sizes), prompt_eval_duration=int(2e9),
                             load_duration=int(3e9) if not tracker._last else int(1e6))
                tracker.observe(model, signature, chunk)
            yield chunk
    h.fake.chat_stream = chat_stream


def test_the_loop_records_new_tokens_and_the_planner_learns_only_the_uncached_part(harness):
    h = harness
    h.services.settings.agent.turn_trace = "always"
    learned = []
    h.services.memory_planner.record_prefill = lambda model, tokens, seconds: learned.append(tokens)
    _tracked(h)
    loop, final = run(run_turn(h, "Read the files", tool_steps=2))
    assert len(learned) >= 3 and learned[0] == 3000 and set(learned[1:]) == {400}    # not 3400, 3800...
    calls = [r for r in loop._trace._records if r.get("type") == "call"]
    if calls:
        assert [c.get("prefill_new_tokens") for c in calls] == learned

    learned.clear()
    h.services.settings.performance.cold_prefill_stats = False  # off: the whole prompt, as before
    _tracked(h)
    run(run_turn(h, "Again", tool_steps=1))
    assert learned[:2] == [3000, 3400]


def test_a_full_prompt_read_impossibly_fast_is_not_all_new():
    # Trace of 2026-10: 37216 "new" tokens in 0.92 s, first token at 1.9 s, after a side call on the same model
    from engine.llm.residency.prefill_cache import PrefillTracker
    tracker = PrefillTracker()
    side = PrefillTracker.signature([{"role": "system", "content": "reviewer"}], None, 8192)
    tracker.observe("m", side, {"prompt_eval_count": 500, "prompt_eval_duration": 10**9})
    main = PrefillTracker.signature([{"role": "system", "content": "main"}], None, 8192)
    assert tracker.observe("m", main, {"prompt_eval_count": 37216, "prompt_eval_duration": 924_511_000}) is None
    slow = PrefillTracker.signature([{"role": "system", "content": "other"}], None, 8192)
    assert tracker.observe("m", slow, {"prompt_eval_count": 20828, "prompt_eval_duration": 59_452_047_000}) == 20828
