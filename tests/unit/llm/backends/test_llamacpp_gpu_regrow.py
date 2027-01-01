"""
A llama-server left split between GPU and CPU goes back whole once there is room (engine/llm/backends/llamacpp/
gpu_regrow.py), measured 2026-12-28: the embedding model held the GPU for two seconds while --fit measured it, and
31 of 34 layers stayed for whole tasks at half the speed. The fake llama-server offloads FAKE_FIT_LAYERS of 9 layers.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.core import temporary_scope
from engine.llm.backends.llamacpp import gpu_regrow
from engine.llm.backends.llamacpp.common import BackendUnavailable
from engine.llm.backends.llamacpp.server_log import parse
from engine.llm.residency import chat_priority
from tests.unit.llm.backends.test_llamacpp_local_models import entry, files, make_backend  # noqa: F401

NAME = "m:27b"


@pytest.fixture()
def split(tmp_path, files, monkeypatch):  # noqa: F811
    """(backend, starts()): its first start gets 6 of 9 layers, every later one 9; the GPU has 7,000 MB free."""
    binary, log, _, _ = files
    monkeypatch.setenv("FAKE_FIT", "1")
    monkeypatch.setenv("FAKE_FIT_LAYERS", "6")
    backend = make_backend(tmp_path, binary, {NAME: entry(tmp_path)})
    return backend, lambda: len((log.parent / "requests.jsonl.args").read_text().splitlines())


def run(backend, scenario):
    async def whole():
        try:
            return await scenario()
        finally:
            await backend.shutdown()
    return asyncio.run(whole())


async def say(backend) -> None:
    await backend.chat(NAME, [{"role": "user", "content": "hi"}])


def spy_slots(backend, monkeypatch) -> list[str]:
    done: list[str] = []

    async def save(server):
        done.append("save")
        return None
    monkeypatch.setattr(backend, "save_slot", save)
    return done


def test_the_log_tells_of_how_many_layers():
    found = parse("load_tensors: offloaded 31/34 layers to GPU\nload_tensors: offloaded 2/2 layers to GPU\n")
    assert (found.layers, found.total_layers) == (31, 34)
    assert parse("nothing").total_layers is None


def test_a_split_server_restarts_whole_at_the_next_turn_and_keeps_its_cache(split, monkeypatch):
    backend, starts = split
    saved = spy_slots(backend, monkeypatch)

    async def scenario():
        await say(backend)
        assert backend._server.gpu_layers == 6 and backend._server.model_layers == 9
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        services = SimpleNamespace(settings=None, llamacpp=backend, ollama=None)
        assert await chat_priority.make_room(services, NAME) == [f"restarted {NAME}"]
        assert backend._server.gpu_layers == 9 and saved == ["save"] and not backend._starting
        await say(backend)
        assert await chat_priority.make_room(services, NAME) == [] and starts() == 2      # whole: left alone
    run(backend, scenario)


def test_the_switch_off_and_a_full_gpu_leave_it_alone(split, monkeypatch):
    backend, starts = split

    async def scenario():
        await say(backend)
        off = SimpleNamespace(settings=SimpleNamespace(performance=SimpleNamespace(chat_gpu_priority=False)),
                              llamacpp=backend, ollama=None)
        assert await chat_priority.make_room(off, NAME) == []
        needs = backend._regrow_needs(backend._server)
        assert needs[0] == 3
        for free, available in ((needs[1] - 1, True), (8000, False)):
            async def probe(free=free, available=available):
                return SimpleNamespace(available=available, free_mb=free, total_mb=8192)
            monkeypatch.setattr(backend, "_gpu", probe)
            assert await backend.regrow(NAME) is None
        assert starts() == 1
    run(backend, scenario)


def test_a_server_in_use_or_of_another_model_is_never_restarted(split, monkeypatch):
    backend, starts = split

    async def scenario():
        await say(backend)
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        backend._active = 1
        assert await backend.regrow(NAME) is None
        backend._active = 0
        backend._turns_active, used = 1, backend._turns_used
        backend._turns_used = {"another turn"}
        assert backend.held and await backend.regrow(NAME) is None
        backend._turns_active, backend._turns_used = 0, used
        backend._server.asleep = True
        assert await backend.regrow(NAME) is None
        backend._server.asleep = False
        assert await backend.regrow("other:7b") is None
        assert starts() == 1
    run(backend, scenario)


def test_only_a_plan_made_by_fit_is_touched(split):
    backend, _ = split

    async def scenario():
        await say(backend)
        server, needs = backend._server, backend._regrow_needs
        plan = server.gpu_fit.plan
        assert needs(server)
        server.gpu_fit.auto = False                       # the owner's n_gpu_layers
        assert needs(server) is None
        server.gpu_fit.auto = True
        plan.fit_target_mb = 0                            # the retry after an out-of-memory failure
        assert needs(server) is None
        plan.fit_target_mb = 1024
        server.model_layers = None                        # not printed by this build
        assert needs(server) is None
        server.model_layers, server.gpu_fit = 9, None     # a mixture of experts
        assert needs(server) is None
    run(backend, scenario)


def test_a_restart_that_does_not_help_is_not_repeated(split, monkeypatch):
    backend, starts = split

    async def scenario():
        await say(backend)
        assert await backend.regrow(NAME) is None and starts() == 2              # still 6 of 9
        assert await backend.regrow(NAME) is None and starts() == 2
        backend._regrow_after[NAME] = time.time() - 1                            # later it may be tried again
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        assert await backend.regrow(NAME) == "6 -> 9 of 9 layers"
    run(backend, scenario)


def test_a_failed_restart_never_fails_the_turn(split, monkeypatch):
    backend, _ = split

    async def scenario():
        await say(backend)
        start = backend._start_server

        async def broken(*args, **kwargs):
            raise BackendUnavailable("no")
        monkeypatch.setattr(backend, "_start_server", broken)
        assert await backend.regrow(NAME) is None and backend._server is None and not backend._starting
        monkeypatch.setattr(backend, "_start_server", start)
        await say(backend)                                                       # the next request starts it
        assert backend._server is not None
    run(backend, scenario)


def test_the_cache_of_a_temporary_chat_is_never_saved(split, monkeypatch):
    backend, _ = split
    saved = spy_slots(backend, monkeypatch)

    async def scenario():
        await say(backend)
        monkeypatch.setattr(temporary_scope, "keeps_nothing", lambda: True)
        await say(backend)
        monkeypatch.setattr(temporary_scope, "keeps_nothing", lambda: False)     # a normal chat's turn comes next
        await say(backend)
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        assert await backend.regrow(NAME) and saved == []
        assert not backend._server.served_temporary
    run(backend, scenario)


def test_the_watchdog_repairs_only_a_fresh_unused_server(split, monkeypatch):
    backend, starts = split

    async def scenario():
        await backend._ensure_server(NAME, 4096)                                 # the warm-up: nothing served
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        await backend.regrow_early(backend._server)
        assert starts() == 1                                                     # not attached: never by itself
        backend.regrow_on = lambda: True
        born = backend._server.started_at
        backend._server.started_at = born - gpu_regrow.EARLY_S - 1
        await backend.regrow_early(backend._server)
        backend._server.started_at, backend._server.fit_confirmed = born, True
        await backend.regrow_early(backend._server)
        assert starts() == 1                                                     # old, or already used
        backend._server.fit_confirmed = False
        await backend.regrow_early(backend._server)
        assert starts() == 2 and backend._server.gpu_layers == 9
    run(backend, scenario)


def test_a_turn_that_comes_during_the_start_waits_for_it_and_repairs_it(split, monkeypatch):
    backend, starts = split

    async def scenario():
        warm_up = asyncio.create_task(backend._ensure_server(NAME, 4096))
        while not (backend._starting and backend._lock.locked()):
            await asyncio.sleep(0)
        while not (backend._data_dir / "llamacpp-server.log").exists() or starts_or_zero() < 1:
            await asyncio.sleep(0.02)
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        assert await backend.regrow(NAME) == "6 -> 9 of 9 layers"
        await warm_up

    def starts_or_zero() -> int:
        try:
            return starts()
        except OSError:
            return 0
    run(backend, scenario)


def test_the_embedding_model_stays_off_the_gpu_during_the_restart(split, monkeypatch):
    backend, _ = split
    seen: list[bool] = []

    async def scenario():
        await say(backend)
        stop = backend._stop_server

        async def watched(keep=False):
            await stop(keep)
            seen.append(backend.holds_gpu())
        monkeypatch.setattr(backend, "_stop_server", watched)
        monkeypatch.setenv("FAKE_FIT_LAYERS", "9")
        assert await backend.regrow(NAME)
        monkeypatch.setattr(backend, "_stop_server", stop)
    run(backend, scenario)
    assert seen == [True]
