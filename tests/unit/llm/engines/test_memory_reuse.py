"""
RT-7, memory and context reuse (engine/llm/engines/keep_alive.py, chat_growth.py, memory_reuse.py), each behind its
own switch, OFF by default:

  1. engines.adaptive_keep_alive: the rule on measured facts only (fewer than 5 gaps, no measured load, a configured
     0 or forever: the configured value), shorter under memory pressure, longer only when a reload is long; Ollama's
     keep_alive per request through OllamaClient.keep_alive_for (None: the configured string, byte-identical), the
     keep_alive sent is what tells CarlEgid's own models from another program's (external_turns._ours), the
     llama-server's idle stop and the chat bar's countdown follow the same rule;
  2. engines.predict_context_growth: a chat's growth per turn measured from its turns' largest needs, and through the
     real backend with the fake llama-server a chat that grows turn after turn restarts the server less often with
     the switch than without; a prediction that does not fit falls back to the plan without it;
  3. the wiring: memory_reuse.attach sets exactly the hooks of the switches that are on; the defaults are off.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.core.settings.agent_coding import CodingReviewSettings
from engine.core.settings.models import EnginesSettings
from engine.llm.backends.llamacpp import LlamaCppBackend
from engine.llm.engines import chat_growth, keep_alive
from engine.llm.engines.chat_growth import ChatGrowth
from engine.llm.engines.keep_alive import KeepAlivePolicy, decide
from engine.llm.residency import external_turns, warm_state
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.speeds import inference_metrics
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    collect, fake_binary, fake_ollama_url, gguf, no_conventional_binaries,
)
from tests.unit.llm.backends.test_perf_llamacpp_speed_context import run_backend

GAPS = [100.0, 200.0, 300.0, 400.0, 2000.0]


@pytest.fixture(autouse=True)
def fresh_state():
    keep_alive.reset()
    inference_metrics.reset()
    yield
    keep_alive.reset()
    inference_metrics.reset()


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# 1. Adaptive keep_alive
# --------------------------------------------------------------------------- #

def test_the_configured_value_whenever_a_fact_is_missing():
    assert decide(1800, GAPS[:4], 30.0, 5000, 64000, 0.0).seconds == 1800          # 4 gaps: too few
    assert decide(1800, GAPS, None, 5000, 64000, 0.0).reason == "configured"        # no measured load
    assert decide(None, GAPS, 30.0, 5000, 64000, 0.0).seconds is None               # forever stays forever
    assert decide(0, GAPS, 30.0, 5000, 64000, 0.0).seconds == 0                     # 0 stays 0


def test_pressure_frees_sooner_and_never_keeps_longer():
    shorter = decide(3600, GAPS, 30.0, 5000, 3000, 0.0)                 # MemAvailable under the model's size
    assert shorter.reason == "pressure" and shorter.seconds == pytest.approx(2000 * keep_alive.MARGIN)
    stalled = decide(600, GAPS, 30.0, 5000, 64000, 12.0)                # PSI over the threshold
    assert stalled.reason == "pressure" and stalled.seconds == 600      # returns later than configured: not longer
    quick = decide(1800, [5.0] * 6, 30.0, 5000, 3000, 0.0)
    assert quick.seconds == keep_alive.FLOOR_S                          # never under the floor


def test_without_pressure_a_long_reload_keeps_the_model_for_its_returns():
    longer = decide(600, GAPS, 30.0, 5000, 64000, 0.0)
    assert longer.reason == "returns" and longer.seconds == pytest.approx(2000 * keep_alive.MARGIN)
    capped = decide(300, [5000.0] * 6, 30.0, 5000, 64000, 0.0)
    assert capped.seconds == 300 * keep_alive.CEILING
    assert decide(600, GAPS, 2.0, 5000, 64000, 0.0).seconds == 600     # a cheap reload: as configured
    assert decide(3600, GAPS, 30.0, 5000, 64000, 0.0).seconds == 3600  # returns within the configured: as configured


def policy_with(gaps: list[float], load_s: float | None = 30.0, memory: dict | None = None) -> KeepAlivePolicy:
    clock = SimpleNamespace(now=1000.0)
    found = KeepAlivePolicy(clock=lambda: clock.now, memory=lambda: memory or {"available_mb": 64000.0},
                            load_s=lambda engine, model: load_s)
    for gap in [0.0, *gaps]:
        clock.now += gap
        found.note_use(keep_alive.OLLAMA, "m")
    return found


def test_the_ollama_request_carries_the_measured_keep_and_it_is_remembered():
    policy = policy_with(GAPS)
    assert policy.gaps(keep_alive.OLLAMA, "m") == GAPS
    assert policy.ollama_keep_alive("m", "10m") == "2200s"            # one more use noted at the same time
    assert keep_alive.sent_s("m") is None                                # sent_s reads the process's own policy
    keep_alive._POLICY.append(policy)
    assert keep_alive.sent_s("m") == 2200.0
    assert policy_with(GAPS[:3]).ollama_keep_alive("m", "30m") == "30m"  # too few gaps: the configured string


def test_the_ollama_payload_asks_the_hook_and_is_byte_identical_without_it():
    from engine.llm.backends.ollama_client import OllamaClient

    client = OllamaClient("http://127.0.0.1:9", keep_alive="30m")
    assert client._chat_payload("m", [], None, None, {}, stream=False)["keep_alive"] == "30m"
    seen = []
    client.keep_alive_for = lambda model, configured, ps: seen.append((model, configured)) or "77s"
    assert client._chat_payload("m", [], None, None, {}, stream=False)["keep_alive"] == "77s"
    assert seen == [("m", "30m")]


def test_own_models_are_told_with_the_keep_alive_sent_for_them():
    """external_turns._ours reads Ollama's expires_at back with the keep_alive CarlEgid sent for that model."""
    from datetime import datetime, timezone

    now = time.time()
    own = SimpleNamespace(model="m", at=now - 10)
    expires = datetime.fromtimestamp(now - 5 + 3630, tz=timezone.utc).isoformat()
    assert not external_turns._ours(expires, own, 1800.0)                # read with the configured: another's
    keep_alive._POLICY.append(policy_with([100.0, 200.0, 300.0, 400.0, 3300.0]))
    keep_alive.policy().ollama_keep_alive("m", "30m")
    assert external_turns._ours(expires, own, 1800.0)                    # read with the sent one: CarlEgid's own


def test_the_load_cost_is_the_live_metrics_median():
    store = inference_metrics.metrics()
    assert keep_alive.measured_load_s("ollama", "m") is None
    for load_ms in (8000, 12000, 50):                                    # the last one was loaded already
        call = store.begin("m")
        call.final = {"load_duration": load_ms * 1_000_000, "eval_count": 1}
        call.end("ollama")
    assert 8.0 <= keep_alive.measured_load_s("ollama", "m") <= 12.0


def test_the_llama_server_idle_stop_and_its_countdown_follow_the_rule(tmp_path):
    ollama = SimpleNamespace(gpu=GpuCoordinator(), dispatch=None)
    backend = LlamaCppBackend(replace(LlamaCppSettings(), idle_timeout_s=600), ollama, tmp_path / "data")
    backend._server = SimpleNamespace(model="moe", alive=True, context=8192, vram_mb=5000)
    assert backend.idle_limit() == 600                                   # off: as configured
    policy = policy_with([])
    clock = SimpleNamespace(now=0.0)
    policy._clock = lambda: clock.now
    for gap in [0.0, *GAPS]:
        clock.now += gap
        policy.note_use(keep_alive.LLAMA_SERVER, "moe")
    backend.keep_alive_policy = policy
    assert backend.idle_limit() == pytest.approx(2200.0)
    backend._last_used = time.time()
    ollama.dispatch = backend
    entry = warm_state.own_server_entry(ollama, "moe", time.time())
    assert entry["seconds_left"] == pytest.approx(2200.0, abs=2)        # the chat bar shows the measured keep


def test_the_acquire_path_notes_each_use_only_when_on(tmp_path):
    ollama = SimpleNamespace(gpu=GpuCoordinator(), dispatch=None)
    backend = LlamaCppBackend(LlamaCppSettings(), ollama, tmp_path / "data")
    assert backend.keep_alive_policy is None and backend.growth_predictor is None and backend.slot_keeper is None
    assert backend.small_models_give_way is None


# --------------------------------------------------------------------------- #
# 2. A chat's growth
# --------------------------------------------------------------------------- #

def test_growth_is_the_median_turn_to_turn_difference_of_the_largest_needs():
    assert chat_growth.predicted([1000, 2000, 3000], 3) == 0               # 2 differences: too few
    assert chat_growth.predicted([1000, 2000, 3000, 4500], 3) == 3000      # median 1000 x 3 turns
    assert chat_growth.predicted([5000, 4000, 3000, 2000], 3) == 0         # shrinking (compactions): nothing
    growth = ChatGrowth(turns=2)
    turns = [object() for _ in range(4)]
    for index, turn in enumerate(turns):
        growth.note("chat", turn, "moe", 1000 + index * 2000)
        growth.note("chat", turn, "moe", 500)                              # a smaller request of the same turn
    assert growth.maxima("chat", "moe") == [1000, 3000, 5000, 7000] and growth.growth("chat", "moe") == 4000
    assert growth.growth("other", "moe") == 0 and growth.growth(None, "moe") == 0
    growth.note(None, turns[0], "moe", 9000)                               # no chat: nothing noted
    assert growth.maxima("chat", "moe")[-1] == 7000
    assert ChatGrowth(turns=99).turns == chat_growth.MAX_TURNS


def growing_chat(turns: int, predictor):
    """A chat whose prompt grows by ~2,500 tokens a turn; the server's (context, port) after each turn."""
    async def scenario(client, backend):
        backend.growth_predictor = predictor
        warm_state.bind_conversation("chat-1")
        seen, text = [], ""
        for index in range(turns):
            turn = f"turn-{index}"
            backend.turn_opened(turn)
            text += "word " * 2000
            await collect(client.chat_stream("moe", [{"role": "user", "content": text}],
                                             options={"num_ctx": 65536, "num_predict": 512}))
            seen.append((backend._server.context, backend._server.base_url))
            backend.turn_closed(turn)
        return seen
    return scenario


def test_a_growing_chat_restarts_the_server_less_often_with_the_prediction(tmp_path, gguf, fake_binary,
                                                                          fake_ollama_url):
    before = run_backend(tmp_path / "off", gguf, fake_binary, fake_ollama_url, growing_chat(9, None),
                         pin_turn_context=True)
    after = run_backend(tmp_path / "on", gguf, fake_binary, fake_ollama_url, growing_chat(9, ChatGrowth(3)),
                        pin_turn_context=True)
    starts_before, starts_after = len({port for _, port in before}), len({port for _, port in after})
    assert before[:4] != [] and starts_after < starts_before, (before, after)
    assert [context for context, _ in after[:4]] == [context for context, _ in before[:4]]   # nothing known yet


def test_a_prediction_that_does_not_fit_falls_back_to_the_plan_without_it(tmp_path, gguf, fake_binary,
                                                                          fake_ollama_url, monkeypatch):
    from engine.llm.backends.llamacpp import server_lifecycle

    real, asked = server_lifecycle.speed_context, []

    def tight(*args, growth=0, **kwargs):              # attention and KV do not fit with the predicted growth
        asked.append(growth)
        return (65536, None) if growth >= 50_000 else real(*args, growth=growth, **kwargs)
    monkeypatch.setattr(server_lifecycle, "speed_context", tight)
    huge = SimpleNamespace(turns=3, note=lambda *args: None, growth=lambda chat, model: 60_000)

    def started(predictor):
        async def scenario(client, backend):
            backend.growth_predictor = predictor
            warm_state.bind_conversation("chat-2")
            backend.turn_opened("t")
            await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}],
                                             options={"num_ctx": 65536, "num_predict": 512}))
            backend.turn_closed("t")
            return backend._server.context
        return scenario

    with_prediction = run_backend(tmp_path / "on", gguf, fake_binary, fake_ollama_url, started(huge))
    assert 60_000 in asked and asked[-1] == 0                   # tried first, then the plan without it
    asked.clear()
    assert with_prediction == run_backend(tmp_path / "off", gguf, fake_binary, fake_ollama_url, started(None))
    assert asked == [0]                                         # off: one plan, as before


# --------------------------------------------------------------------------- #
# 3. Wiring
# --------------------------------------------------------------------------- #

def test_the_switches_are_off_by_default_and_attach_sets_only_those_on(tmp_path):
    engines = EnginesSettings()
    assert not engines.memory_reuse
    assert not CodingReviewSettings().stable_agent_prefix
    from engine.llm.engines import memory_reuse

    ollama = SimpleNamespace(keep_alive_for=None, small_model_beside=None)
    backend = SimpleNamespace(keep_alive_policy=None, growth_predictor=None, slot_keeper=None,
                              small_models_give_way=None, _data_dir=tmp_path)
    settings = SimpleNamespace(engines=replace(engines, adaptive_keep_alive=True, predict_growth_turns=5))
    memory_reuse.attach(SimpleNamespace(settings=settings, llamacpp=backend, ollama=ollama))
    assert ollama.keep_alive_for is not None and backend.keep_alive_policy is keep_alive.policy()
    assert backend.growth_predictor is None and backend.slot_keeper is None and ollama.small_model_beside is None
    settings.engines = replace(engines, predict_context_growth=True, predict_growth_turns=5, slot_across_swaps=True,
                               small_model_coexistence=True)
    memory_reuse.attach(SimpleNamespace(settings=settings, llamacpp=backend, ollama=ollama))
    assert backend.growth_predictor.turns == 5 and backend.slot_keeper is not None
    assert ollama.small_model_beside is not None and backend.small_models_give_way is not None
    bare = SimpleNamespace(keep_alive_for=None)                            # a profile without the llama.cpp backend
    memory_reuse.attach(SimpleNamespace(settings=SimpleNamespace(engines=replace(engines, adaptive_keep_alive=True)),
                                        llamacpp=None, ollama=bare))
    assert bare.keep_alive_for is not None
