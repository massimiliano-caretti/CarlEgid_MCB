"""
A slow read is not a stall, and the fallback gets the memory of the model that failed (model_stall.py,
LlamaCppBackend.unload / prefill_progress). Measured 2026-12-19: a model reading its 55k prompt at ~48 tokens/s was
aborted at 600 s while still reading; then its own llama-server (an alias name: "inkling-2-mini-base" served as
"inkling-2-mini") was never stopped, kept 6.1 GB of VRAM, and the fallback ran 77% on the CPU at 3.3 tokens/s.

  1. the first-token limit is at least STALL_MARGIN x the estimated time to first token;
  2. a backend that tells its progress and keeps reading is not aborted; one that stopped reading is;
  3. the retry frees CarlEgid's own copy of the failed model before the fallback is planned (the planner forgets its
     cached memory reading); the backend stops its server under an alias too, and only its own server;
  4. GET /slots: the busy slot's prompt tokens read.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

from engine.agents.loop import model_stall
from engine.llm.backends.llamacpp import backend as backend_module
from engine.llm.backends.llamacpp.backend import LlamaCppBackend, read_tokens
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.agents.loop.test_agent_robustness import harness, run_turn, statuses  # noqa: F401
from tests.unit.agents.loop.test_model_failure import arm

FAST = ModelInfo(name="fast:4b", capabilities=["tools"], context_length=8192)


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# 1. The limit
# --------------------------------------------------------------------------- #

def test_the_limit_waits_for_the_estimated_read():
    loop = SimpleNamespace(prefill_estimate_s=0.0, _config=SimpleNamespace(model=FAST))
    assert model_stall.first_token_limit(loop, 600) == 600              # no estimate: as before
    loop.prefill_estimate_s = 300
    assert model_stall.first_token_limit(loop, 600) == 600              # within the limit: as before
    loop.prefill_estimate_s = 1140                                      # 55k tokens at 48 tokens/s
    assert model_stall.first_token_limit(loop, 600) == 1140 * model_stall.STALL_MARGIN
    assert model_stall.first_token_limit(loop, 0) == 0                  # off stays off


# --------------------------------------------------------------------------- #
# 2. Progressing vs stalled
# --------------------------------------------------------------------------- #

class Progress:
    """A backend's GET /slots: the prompt tokens read so far, growing by `step` at every look."""

    def __init__(self, step: int):
        self.read, self.step, self.asked = 0, step, []

    async def prefill_progress(self, model):
        self.asked.append(model)
        self.read += self.step
        return self.read


def fallback_ready(h, monkeypatch):
    async def get(name):
        return FAST if name == FAST.name else None

    monkeypatch.setattr(h.services.models, "get", get)
    h.services.settings.router.fast_model = FAST.name
    h.services.router = SimpleNamespace(fast_model=FAST.name)


def test_a_slow_but_progressing_prefill_is_not_killed(harness, monkeypatch, caplog):
    fake = arm(harness, monkeypatch, [], stall=0, limit=0.05)
    fallback_ready(harness, monkeypatch)
    fake.dispatch = Progress(step=1200)
    fake.first_chunk_delay = 0.3                                        # well past the limit, reading all along
    with caplog.at_level(logging.INFO):
        loop, final = run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and fake.models == ["coder:30b"] and not loop._model_retried
    assert not fake.unloaded and "still reading its prompt" in caplog.text and fake.dispatch.asked


def test_a_prefill_that_stopped_reading_is_a_stall(harness, monkeypatch, caplog):
    fake = arm(harness, monkeypatch, ["hang"], stall=0, limit=0.05)
    fallback_ready(harness, monkeypatch)
    fake.dispatch = Progress(step=0)                                    # the same count at every look
    loop, final = run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and fake.models == ["coder:30b", FAST.name] and loop._model_retried
    assert "no first token" in caplog.text


def test_a_backend_without_progress_keeps_the_rule_of_before(harness, monkeypatch):
    fake = arm(harness, monkeypatch, ["hang"], stall=0, limit=0.05)
    fallback_ready(harness, monkeypatch)
    _, final = run(run_turn(harness, "Ciao", tool_steps=0))
    assert fake.models == ["coder:30b", FAST.name] and final.startswith("Done")


# --------------------------------------------------------------------------- #
# 3. The fallback gets the failed model's memory
# --------------------------------------------------------------------------- #

def test_the_failed_model_is_freed_before_the_fallback_is_planned(harness, monkeypatch):
    fake = arm(harness, monkeypatch, ["hang"], stall=0, limit=0.05)
    fallback_ready(harness, monkeypatch)
    order = []
    planner = harness.services.memory_planner
    monkeypatch.setattr(planner, "memory_freed", lambda: order.append(("freed", list(fake.unloaded))))
    real = planner.options_for

    async def options_for(model, *args, **kwargs):
        order.append(("planned", model.name))
        return await real(model, *args, **kwargs)

    monkeypatch.setattr(planner, "options_for", options_for)
    run(run_turn(harness, "Ciao", tool_steps=0))
    freed = order.index(("freed", ["coder:30b"]))
    assert ("planned", FAST.name) in order[freed:] and ("planned", FAST.name) not in order[:freed]


class Server:
    def __init__(self, model):
        self.model, self.alive, self.base_url = model, True, "http://127.0.0.1:1"


def backend_with(server, active=0):
    backend = LlamaCppBackend.__new__(LlamaCppBackend)
    backend._server, backend._active, backend._lock = server, active, asyncio.Lock()
    backend.served_name = lambda model: {"inkling-2-mini-base": "inkling-2-mini"}.get(model, model)
    stopped = []

    async def stop():
        stopped.append(backend._server.model)
        backend._server = None

    backend._stop_server = stop
    return backend, stopped


def test_the_own_server_is_stopped_under_an_alias_and_only_its_own():
    backend, stopped = backend_with(Server("inkling-2-mini"))
    assert run(backend.unload("other:9b")) is False and not stopped     # not the model it serves: left alone
    assert run(backend.unload("inkling-2-mini-base")) is True and stopped == ["inkling-2-mini"]
    assert run(backend.unload("inkling-2-mini-base")) is False          # nothing running any more


def test_an_aborted_request_is_given_time_to_release_the_server(monkeypatch):
    monkeypatch.setattr(backend_module, "UNLOAD_POLL_S", 0.01)
    backend, stopped = backend_with(Server("inkling-2-mini"), active=1)

    async def released_then_unloaded():
        async def release():
            await asyncio.sleep(0.03)
            backend._active = 0
        asyncio.get_running_loop().create_task(release())
        return await backend.unload("inkling-2-mini-base")

    assert run(released_then_unloaded()) is True and stopped == ["inkling-2-mini"]
    monkeypatch.setattr(backend_module, "UNLOAD_WAIT_S", 0.05)
    busy, kept = backend_with(Server("inkling-2-mini"), active=1)
    assert run(busy.unload("inkling-2-mini")) is False and not kept     # never under a running request


def test_free_own_memory_unloads_and_makes_the_planner_read_again():
    calls = []

    async def unload_model(model):
        calls.append(model)

    planner = SimpleNamespace(memory_freed=lambda: calls.append("freed"))
    run(model_stall.free_own_memory(SimpleNamespace(ollama=SimpleNamespace(unload_model=unload_model),
                                                    memory_planner=planner), "slow:moe"))
    assert calls == ["slow:moe", "freed"]


# --------------------------------------------------------------------------- #
# 4. GET /slots
# --------------------------------------------------------------------------- #

def test_the_busy_slot_tells_the_prompt_tokens_read():
    assert read_tokens([{"id": 0, "is_processing": False, "n_past": 9},
                        {"id": 1, "is_processing": True, "n_prompt_tokens_processed": 12421, "n_past": 3}]) == 12421
    assert read_tokens([{"is_processing": True, "n_past": 4096}]) == 4096
    assert read_tokens([{"is_processing": False, "n_past": 4096}]) is None
    assert read_tokens({"error": "slots endpoint disabled"}) is None and read_tokens(None) is None


def test_no_progress_without_a_server_of_that_model():
    backend, _ = backend_with(None)
    assert run(backend.prefill_progress("inkling-2-mini-base")) is None
    backend._server = Server("qwen3.5:9b")
    assert run(backend.prefill_progress("inkling-2-mini-base")) is None
