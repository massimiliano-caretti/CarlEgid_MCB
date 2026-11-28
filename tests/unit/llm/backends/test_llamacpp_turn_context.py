"""
The llama-server across a turn (engine/llm/backends/llamacpp/turn_context.py, slot_state.py). Found live: a coding
turn on qwen3-coder:30b through llama-server restarted the server mid-turn when the turn outgrew need x 1.25 (a 17-35k
cold re-read), and between two steps the idle server could be stopped by its idle timeout or by a 4B side call loading
on Ollama.

  1. hold (llamacpp.hold_during_turn): from the first request a running turn sends to the server until the last turn
     ends, no VRAM yield (reclaimable 0, yield_vram / yield_to_chat None, before_ollama_load None) and no idle stop;
     the idle timer starts when the hold ends; a turn that never used the server does not hold it; off = as before;
  2. pin (llamacpp.pin_turn_context): speed_context covers the learned growth and never shrinks below the context the
     server had in the turn; with the fake server a turn's second request that grows within the learned growth keeps
     the server (no restart), while without the pin (off = today) the same request restarts it;
  3. slot (llamacpp.save_slot_on_restart): a restart of the same model saves slot 0 on the old server and restores it
     on the new one, then removes the file; off, a build without --slot-save-path, or a refusal: no slot requests and
     the restart proceeds; a start that fails after the save leaves no file behind.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import LlamaCppBackend, ServerFeatures, speed_context
from engine.llm.backends.llamacpp.common import BackendUnavailable
from engine.llm.backends.llamacpp.slot_state import SLOT_DIR
from engine.llm.context.context_plan import CONTEXT_STEP, round_context
from engine.llm.residency import backend_yield
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    collect, fake_binary, fake_ollama_url, gguf, no_conventional_binaries,
)
from tests.unit.llm.backends.test_perf_llamacpp_speed_context import coder_30b_like, run_backend
from tests.support.network_guard import refused_url

MB = 1024 * 1024
CODER = "qwen3-coder:30b"
CHAT = "qwen3.5:4b"
SERVER_MB = 5700


def run(coroutine):
    return asyncio.run(coroutine)


class FakeServer:
    def __init__(self, model, vram_mb=SERVER_MB, context=24576):
        self.model, self.vram_mb, self.context = model, vram_mb, context
        self.stopped, self.alive = False, True
        self.base_url = refused_url()              # nothing listens: a slot request fails at once

    async def stop(self):
        self.stopped, self.alive = True, False


def backend_with_server(tmp_path, **overrides) -> LlamaCppBackend:
    """A real backend whose (fake) server of CODER holds SERVER_MB of VRAM and was last used an hour ago."""
    ollama = SimpleNamespace(gpu=GpuCoordinator(), dispatch=None)
    backend = LlamaCppBackend(replace(LlamaCppSettings(), **overrides), ollama, tmp_path / "data")
    backend._server = FakeServer(CODER)
    backend._last_used = time.time() - 3600
    return backend


# --------------------------------------------------------------------------- #
# 1. Hold
# --------------------------------------------------------------------------- #

def test_a_turn_that_used_the_server_holds_it_until_it_ends(tmp_path):
    backend = backend_with_server(tmp_path)
    assert backend.reclaimable_vram_mb(CHAT) == SERVER_MB and not backend.held and backend.idle_expired(600)
    backend.turn_opened()
    assert not backend.held and backend.reclaimable_vram_mb(CHAT) == SERVER_MB   # a turn that never used it
    backend._turn_request(CODER)                                                 # its first request (_acquire)
    assert backend.held
    assert backend.reclaimable_vram_mb(CHAT) == 0
    assert run(backend.yield_vram(CHAT, "a 4B side call")) is None
    assert run(backend.yield_to_chat(CHAT, 60)) is None
    assert run(backend_yield.before_ollama_load(SimpleNamespace(llamacpp=backend), CHAT, {"num_ctx": 32768})) is None
    assert not backend.idle_expired(600) and not backend._server.stopped       # a long tool run: no idle stop
    backend.turn_closed()
    assert not backend.held and backend.reclaimable_vram_mb(CHAT) == SERVER_MB
    assert not backend.idle_expired(600)                        # the idle timer started when the hold ended
    backend._last_used = time.time() - 3600
    assert backend.idle_expired(600)
    assert run(backend.yield_to_chat(CHAT, 60)) == CODER        # released: as today


def test_concurrent_turns_hold_until_the_last_one_ends(tmp_path):
    backend = backend_with_server(tmp_path)
    backend.turn_opened()
    backend.turn_opened()
    backend._turn_request(CODER)
    backend.turn_closed()
    assert backend.held and backend.reclaimable_vram_mb(CHAT) == 0
    backend.turn_closed()
    assert not backend.held and backend._turn_contexts == {}


def test_the_hold_is_counted_per_turn_when_the_turns_have_an_identity(tmp_path):
    """Review 2026-10-29: a turn that never used the server (another model on Ollama) kept it held after the turn
    that used it ended; each turn runs in its own task, i.e. its own context (copy_context stands for it here)."""
    import contextvars
    from engine.llm.context.turn_context_pin import TurnPinMixin

    backend = backend_with_server(tmp_path)
    first, second = contextvars.copy_context(), contextvars.copy_context()
    first.run(backend.turn_opened, "a")
    second.run(backend.turn_opened, "b")
    first.run(backend._turn_request, CODER)
    second.run(backend.turn_closed, "b")                         # the turn that never used it ends first: still held
    assert backend.held
    first.run(backend.turn_opened, "c")                          # a later turn of the same task, then "a" ends
    first.run(backend.turn_closed, "a")
    assert not backend.held and not backend.idle_expired(600)    # "c" never used it: released, the idle timer runs
    first.run(backend._turn_request, CODER)
    assert backend.held
    first.run(backend.turn_closed, "c")
    assert not backend.held and backend._turns_active == 0 and backend._turn_contexts == {}
    # The planner's turn pin forwards the identity (ChatRunner's prepare / cleanup pass id(turn))
    seen = []
    planner = TurnPinMixin()
    planner._init_turn_pin(None)
    planner.yarn_backend = SimpleNamespace(turn_opened=lambda turn: seen.append(("open", turn)),
                                           turn_closed=lambda turn: seen.append(("close", turn)))
    planner.turn_opened(7)
    planner.turn_closed(7)
    assert seen == [("open", 7), ("close", 7)]


def test_off_yields_and_stops_as_before(tmp_path):
    backend = backend_with_server(tmp_path, hold_during_turn=False)
    backend.turn_opened()
    backend._turn_request(CODER)
    assert not backend.held and backend.reclaimable_vram_mb(CHAT) == SERVER_MB and backend.idle_expired(600)
    assert run(backend.yield_vram(CHAT)) == CODER


def test_a_backend_without_its_init_is_never_held():
    backend = LlamaCppBackend.__new__(LlamaCppBackend)         # as tests build it without __init__
    assert backend.held is False


# --------------------------------------------------------------------------- #
# 2. Pin
# --------------------------------------------------------------------------- #

def test_speed_context_covers_the_learned_growth_and_never_shrinks_in_the_turn():
    profile = coder_30b_like()
    plain, layers = speed_context(profile, 7500, need=9000, upper=57344, cache_type="q8_0", reserve_mb=1024)
    grown, grown_layers = speed_context(profile, 7500, need=9000, upper=57344, cache_type="q8_0", reserve_mb=1024,
                                        growth=12000)
    assert grown >= round_context(9000 + 12000) and grown > plain and grown % CONTEXT_STEP == 0
    assert grown_layers > layers                                 # the price: expert layers, bounded by the growth
    # A growth inside the margin changes nothing; a floor (the context the server had) is never undercut
    assert speed_context(profile, 7500, need=9000, upper=57344, cache_type="q8_0", reserve_mb=1024, growth=1000)[0] == plain
    assert speed_context(profile, 7500, need=9000, upper=57344, cache_type="q8_0", reserve_mb=1024, floor=40960)[0] >= 40960
    # Still capped by the planner's context
    assert speed_context(profile, 7500, need=9000, upper=57344, cache_type="q8_0", reserve_mb=1024, growth=900000)[0] == 57344


def test_growth_and_floor_apply_only_inside_a_turn_with_the_pin_on(tmp_path):
    backend = backend_with_server(tmp_path)
    backend.learned_growth = lambda model: 20000
    assert backend._turn_growth(CODER, 5000) == 0 and backend._turn_floor(CODER) == 0      # outside a turn
    backend.turn_opened()
    backend._turn_request(CODER)
    assert backend._turn_growth(CODER, 5000) == 20000 and backend._turn_floor(CODER) == 24576
    backend.learned_growth = lambda model: None                                            # not learned yet
    assert backend._turn_growth(CODER, 5000) == 0
    off = backend_with_server(tmp_path, pin_turn_context=False)
    off.learned_growth = lambda model: 20000
    off.turn_opened()
    off._turn_request(CODER)
    assert off._turn_growth(CODER, 5000) == 0 and off._turn_floor(CODER) == 0


SHORT = [{"role": "user", "content": "hi"}]
MEDIUM = [{"role": "user", "content": "word " * 10000}]           # about 12k tokens: the turn grew


def pinned_turn(client, backend, growth):
    async def scenario():
        backend.learned_growth = lambda model: growth
        backend.turn_opened()
        await collect(client.chat_stream("moe", SHORT, options={"num_ctx": 65536, "num_predict": 512}))
        first = (backend._server.context, backend._server.base_url)
        await collect(client.chat_stream("moe", MEDIUM, options={"num_ctx": 65536, "num_predict": 512}))
        second = (backend._server.context, backend._server.base_url)
        backend.turn_closed()
        return first, second
    return scenario()


def test_a_server_started_in_a_turn_is_planned_for_the_turns_growth(tmp_path, gguf, fake_binary, fake_ollama_url):
    first, second = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url,
                                lambda client, backend: pinned_turn(client, backend, 20000))
    assert first[0] >= round_context(20000)                      # the first prompt plus the learned growth
    assert second == first                                       # the turn grew within it: no restart


def test_without_the_pin_the_same_turn_restarts_the_server(tmp_path, gguf, fake_binary, fake_ollama_url):
    first, second = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url,
                                lambda client, backend: pinned_turn(client, backend, 20000), pin_turn_context=False)
    assert first[0] < round_context(20000)                       # today's need x 1.25
    assert second[0] > first[0] and second[1] != first[1]        # restarted larger (a new port)


# --------------------------------------------------------------------------- #
# 3. Slot save / restore across a restart
# --------------------------------------------------------------------------- #

def slot_log(fake_binary) -> list[dict]:
    lines = fake_binary[1].read_text().splitlines() if fake_binary[1].exists() else []
    return [entry for entry in map(json.loads, lines) if "slot" in entry]


def test_a_restart_of_the_same_model_saves_and_restores_the_slot(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        await collect(client.chat_stream("moe", SHORT, options={"num_ctx": 65536, "num_predict": 512}))
        old = backend._server.base_url
        await collect(client.chat_stream("moe", MEDIUM, options={"num_ctx": 65536, "num_predict": 512}))
        return old, backend._server.base_url

    old, new = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario, pin_turn_context=False)
    assert old != new
    actions = slot_log(fake_binary)
    assert [entry["slot"] for entry in actions] == ["save", "restore"]
    assert f":{actions[0]['port']}" in old and f":{actions[1]['port']}" in new    # saved there, restored here
    assert actions[0]["filename"] == actions[1]["filename"] and actions[0]["filename"].startswith("turn-moe-")
    assert list((tmp_path / "data" / SLOT_DIR).glob("*.bin")) == []               # the file is removed after the restore


def test_off_restarts_without_touching_the_slot(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        await collect(client.chat_stream("moe", SHORT, options={"num_ctx": 65536, "num_predict": 512}))
        await collect(client.chat_stream("moe", MEDIUM, options={"num_ctx": 65536, "num_predict": 512}))
        return backend._server.context

    assert run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario, pin_turn_context=False,
                       save_slot_on_restart=False) > 0
    assert slot_log(fake_binary) == []


def test_a_build_without_slot_endpoints_or_a_refusal_falls_back_silently(tmp_path):
    backend = backend_with_server(tmp_path)
    backend.binary = lambda: "/usr/bin/llama-server"

    async def no_slots(binary):
        return ServerFeatures()
    backend.features = no_slots
    assert run(backend.save_slot(backend._server)) is None       # not even asked

    async def with_slots(binary):
        return ServerFeatures({"--slot-save-path"})
    backend.features = with_slots
    assert run(backend.save_slot(backend._server)) is None       # asked: nothing listens there, no error raised
    assert run(backend.restore_slot(backend._server, None)) is False


def test_a_start_that_fails_after_the_save_leaves_no_file_behind(tmp_path):
    backend = backend_with_server(tmp_path)
    folder = tmp_path / "data" / SLOT_DIR
    folder.mkdir(parents=True)
    (folder / "turn-x.bin").write_bytes(b"KV")

    async def saved(server):
        return "turn-x.bin"
    backend.save_slot = saved

    async def scenario():
        try:
            await backend._restart_with_slot(CODER, 0, 1000)        # no binary: the start fails
        except BackendUnavailable:
            return True
        return False

    assert run(scenario()) is True
    assert not (folder / "turn-x.bin").exists() and backend._server is None
