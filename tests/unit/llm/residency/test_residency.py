"""
Model residency policy (engine/llm/residency/residency.py) with a fake Ollama:
  - "roomy" machine: everything fits -> auxiliary work uses its own model at once (as before);
  - "tight" machine: the main model fills the VRAM -> auxiliary work never loads another model
    (it uses the resident model, waits for idle, or is skipped).
"""

from __future__ import annotations

import asyncio

import pytest

from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency.residency import (DEFER, LOAD_OVERHEAD_MB, LOAD_OVERHEAD_RATIO, OLLAMA_HEADROOM_MB, SKIP,
                                            USE_RESIDENT, ResidencyPolicy)

GB = 1024 ** 3
MAIN, AUX = "big-coder:30b", "small:4b"


class FakeOllama:
    """Records every chat call and answers /api/ps from a fixed list."""

    def __init__(self, running: list[dict]):
        self.running = running
        self.calls: list[tuple[str, dict]] = []
        self.ps_reads = 0

    async def loaded_models(self, max_age: float = 2.0) -> list[dict]:
        self.ps_reads += 1
        return [dict(m) for m in self.running]

    async def list_running(self) -> list[dict]:
        return await self.loaded_models()

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.calls.append((model, dict(options or {})))
        text = messages[0]["content"] if messages else ""
        if "JSON" in text and "memories" in text:
            return {"content": '{"memories": []}'}
        if "Propose 3 short messages" in text:
            return {"content": '["One", "Two", "Three"]'}
        if "Classify" in text:
            return {"content": "B"}
        return {"content": "A fine title"}

    def loaded_aux(self) -> bool:
        """True if a request was ever sent to the auxiliary model."""
        return any(model == AUX for model, _ in self.calls)


class FakeRegistry:
    async def get(self, name):
        sizes = {MAIN: 18 * GB, AUX: 3 * GB}
        return ModelInfo(name=name, size_bytes=sizes.get(name))


def roomy() -> tuple[FakeOllama, ResidencyPolicy]:
    """48 GB GPU, the main model entirely in VRAM, 28 GB free."""
    client = FakeOllama([{"name": MAIN, "size": 20 * GB, "size_vram": 20 * GB, "context_length": 32768}])

    async def gpu():
        return GpuMemory(48 * 1024, 20 * 1024, 28 * 1024, True)

    return client, ResidencyPolicy(client, FakeRegistry(), gpu_probe=gpu, idle_seconds=0.05)


def tight() -> tuple[FakeOllama, ResidencyPolicy]:
    """8 GB GPU, the main model split between VRAM and RAM (the VRAM is full)."""
    client = FakeOllama([{"name": MAIN, "size": 20 * GB, "size_vram": 7 * GB, "context_length": 16384}])

    async def gpu():
        return GpuMemory(8 * 1024, 7800, 300, True)

    return client, ResidencyPolicy(client, FakeRegistry(), gpu_probe=gpu, idle_seconds=0.05)


# --------------------------------------------------------------------------- #
# The policy itself
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_roomy_machine_uses_the_auxiliary_model():
    _, policy = roomy()
    assert await policy.fits_alongside(AUX)
    for fallback in (USE_RESIDENT, DEFER, SKIP):
        choice = await policy.choose(AUX, fallback)
        assert choice.model == AUX and choice.options == {}


@pytest.mark.asyncio
async def test_a_model_that_fits_to_the_byte_does_not_fit_for_ollama():
    """Live 2026-10-30: bge-m3 (1214 MB) with 1.2 GiB free: Ollama queued it to evict the chat model, for 23 minutes."""
    client = roomy()[0]

    async def fits(free_mb):
        async def gpu():
            return GpuMemory(48 * 1024, 48 * 1024 - free_mb, free_mb, True)

        return await ResidencyPolicy(client, FakeRegistry(), gpu_probe=gpu, idle_seconds=0.05).fits_alongside(AUX)

    needed = int((3 * GB * LOAD_OVERHEAD_RATIO) / (1024 * 1024)) + LOAD_OVERHEAD_MB
    assert not await fits(needed + 16)
    assert await fits(needed + OLLAMA_HEADROOM_MB + 1)


@pytest.mark.asyncio
async def test_tight_machine_never_loads_the_auxiliary_model():
    _, policy = tight()
    assert not await policy.fits_alongside(AUX)
    resident = await policy.choose(AUX, USE_RESIDENT)
    assert resident.model == MAIN
    assert resident.options == {"num_ctx": 16384}            # the context it is loaded with: no reload
    assert not (await policy.choose(AUX, DEFER)).runnable
    assert not (await policy.choose(AUX, SKIP)).runnable


@pytest.mark.asyncio
async def test_already_resident_or_nothing_loaded_always_fits():
    client, policy = tight()
    client.running.append({"name": AUX, "size": 3 * GB, "size_vram": 0})
    assert await policy.fits_alongside(AUX)                   # already loaded (even on the CPU)
    client.running.clear()
    policy.invalidate()
    assert await policy.fits_alongside(AUX)                   # nothing to evict


@pytest.mark.asyncio
async def test_without_gpu_information_a_split_model_means_full():
    client = FakeOllama([{"name": MAIN, "size": 20 * GB, "size_vram": 5 * GB}])

    async def no_gpu():
        return GpuMemory()

    policy = ResidencyPolicy(client, FakeRegistry(), gpu_probe=no_gpu)
    assert not await policy.fits_alongside(AUX)
    client.running[0]["size_vram"] = 20 * GB                  # e.g. Apple unified memory: everything "in VRAM"
    policy.invalidate()
    assert await policy.fits_alongside(AUX)


@pytest.mark.asyncio
async def test_cpu_only_installation_uses_the_available_ram():
    client = FakeOllama([{"name": MAIN, "size": 20 * GB, "size_vram": 0}])

    async def no_gpu():
        return GpuMemory()

    policy = ResidencyPolicy(client, FakeRegistry(), gpu_probe=no_gpu, ram_probe=lambda: {"available_mb": 2048})
    assert not await policy.fits_alongside(AUX)
    policy = ResidencyPolicy(client, FakeRegistry(), gpu_probe=no_gpu, ram_probe=lambda: {"available_mb": 32768})
    assert await policy.fits_alongside(AUX)


@pytest.mark.asyncio
async def test_disabled_policy_behaves_as_before():
    _, policy = tight()
    policy.enabled = False
    assert (await policy.choose(AUX, SKIP)).model == AUX


@pytest.mark.asyncio
async def test_ps_reads_go_through_the_client_cache():
    client, policy = roomy()
    await policy.fits_alongside(AUX)
    await policy.fits_alongside(AUX)
    assert client.ps_reads == 2           # no second cache in the policy: the client's own (2 s) is used


@pytest.mark.asyncio
async def test_run_aux_waits_for_idle_on_a_tight_machine():
    _, policy = tight()
    policy.turn_started()
    ran = []

    async def job(choice):
        ran.append(choice.model)
        return choice.model

    pending = asyncio.create_task(policy.run_aux(AUX, job))
    await asyncio.sleep(0.2)
    assert ran == []                       # a turn is active: nothing runs
    policy.turn_finished()
    assert await asyncio.wait_for(pending, 2) == MAIN
    assert ran == [MAIN]


@pytest.mark.asyncio
async def test_run_aux_runs_at_once_on_a_roomy_machine_even_during_a_turn():
    _, policy = roomy()
    policy.turn_started()

    async def job(choice):
        return choice.model

    assert await asyncio.wait_for(policy.run_aux(AUX, job), 1) == AUX


@pytest.mark.asyncio
async def test_background_jobs_only_when_idle_and_fitting():
    _, policy = roomy()
    assert await policy.can_run_background(AUX)
    policy.turn_started()
    assert not await policy.can_run_background(AUX)
    policy.turn_finished()
    await asyncio.sleep(0.1)
    assert await policy.can_run_background(AUX)
    _, policy = tight()
    assert not await policy.can_run_background(AUX)


# --------------------------------------------------------------------------- #
# The auxiliary tasks
# --------------------------------------------------------------------------- #

class FakeLongTerm:
    def __init__(self):
        self.searches = []

    async def search(self, query, top_k=6, min_similarity=0.45, user_id=None):
        self.searches.append(query)
        return []

    async def save(self, **kwargs):
        return kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize("machine", ["roomy", "tight"])
async def test_title_generator(machine):
    from engine.agents.chat.title_generator import TitleGenerator

    client, policy = roomy() if machine == "roomy" else tight()
    generator = TitleGenerator(client, AUX)
    generator.residency = policy
    title = await asyncio.wait_for(generator.generate_when_possible("How do I sort a list?", "Use sorted()."), 2)
    assert title == "A fine title"
    assert client.loaded_aux() == (machine == "roomy")
    if machine == "tight":
        assert client.calls == [(MAIN, {"num_ctx": 16384, "temperature": 0.3, "num_predict": 30})]


@pytest.mark.asyncio
async def test_memory_extraction_tight_waits_and_never_evicts():
    from engine.memory.memory_extractor import MemoryExtractor

    client, policy = tight()
    extractor = MemoryExtractor(client, AUX, FakeLongTerm())
    extractor.residency = policy
    policy.turn_started()
    task = asyncio.create_task(extractor.consolidate("c1", "I work as a data scientist in Rome", "Noted."))
    await asyncio.sleep(0.2)
    assert client.calls == []                               # deferred while the turn is active
    policy.turn_finished()
    await asyncio.wait_for(task, 2)
    assert client.calls and not client.loaded_aux()


@pytest.mark.asyncio
async def test_memory_extraction_roomy_is_immediate_with_the_aux_model():
    from engine.memory.memory_extractor import MemoryExtractor

    client, policy = roomy()
    extractor = MemoryExtractor(client, AUX, FakeLongTerm())
    extractor.residency = policy
    policy.turn_started()
    await asyncio.wait_for(extractor.consolidate("c1", "I work as a data scientist in Rome", "Noted."), 1)
    assert [model for model, _ in client.calls] == [AUX]


@pytest.mark.asyncio
async def test_router_keeps_the_resident_model_instead_of_classifying():
    from engine.llm.catalogue.model_router import ModelRouter

    doubtful = "I would like to know a few things about the ways one might organise a small vegetable garden"
    client, policy = tight()
    router = ModelRouter(client, fast_model=AUX, agent_model=MAIN)
    router.residency = policy
    decision = await router.choose(doubtful, [], None, {AUX, MAIN})
    assert decision.model == MAIN and client.calls == []

    client, policy = roomy()
    router = ModelRouter(client, fast_model=AUX, agent_model=MAIN)
    router.residency = policy
    decision = await router.choose(doubtful, [], None, {AUX, MAIN})
    assert decision.model == MAIN and [m for m, _ in client.calls] == [AUX]     # classified as before ("B")


@pytest.mark.asyncio
async def test_followups_skipped_when_they_would_evict(services):
    from engine.agents.chat.followups import suggest_followups

    store = services.conversations
    conversation = store.create_conversation()
    store.add_message(conversation["id"], "user", "Tell me about the history of Rome")
    store.add_message(conversation["id"], "assistant", "Rome was founded... " * 20, model=AUX)
    services.settings.ollama.title_model = AUX
    services.settings.interface.follow_up_suggestions = True

    client, policy = tight()
    services.ollama, services.residency = client, policy
    assert await suggest_followups(services, conversation["id"]) == []
    assert client.calls == []

    client, policy = roomy()
    services.ollama, services.residency = client, policy
    assert await suggest_followups(services, conversation["id"]) == ["One", "Two", "Three"]
    assert [m for m, _ in client.calls] == [AUX]


@pytest.mark.asyncio
async def test_summary_uses_the_resident_model_on_a_tight_machine(services):
    from engine.memory.short_term_memory import ShortTermMemory

    client, policy = tight()
    memory = ShortTermMemory(services.database, client, AUX)
    memory.residency = policy
    dropped = [{"seq": 1, "role": "user", "content": "hello"}, {"seq": 2, "role": "assistant", "content": "hi"}]
    conversation = services.conversations.create_conversation()
    # Before the answer: never a model call
    assert await memory.summary_for(conversation["id"], dropped) == ""
    assert client.calls == []
    # After the answer (wait=True): the resident model writes it
    assert await memory.summary_for(conversation["id"], dropped, main_model=MAIN, wait=True) == "A fine title"
    assert [m for m, _ in client.calls] == [MAIN]


@pytest.mark.asyncio
async def test_prepared_summary_is_adopted_only_when_the_cut_moves(services):
    from engine.memory.short_term_memory import ShortTermMemory

    client, policy = roomy()
    memory = ShortTermMemory(services.database, client, AUX)
    memory.residency = policy
    conversation_id = services.conversations.create_conversation()["id"]
    first = [{"seq": 1, "role": "user", "content": "a"}, {"seq": 2, "role": "assistant", "content": "b"}]
    await memory.summary_for(conversation_id, first, wait=True)
    stored = memory.get_summary(conversation_id)
    assert stored[1] == 2
    later = first + [{"seq": 3, "role": "user", "content": "c"}, {"seq": 4, "role": "assistant", "content": "d"}]
    client_calls = len(client.calls)
    assert await memory.prepare_next(conversation_id, later)
    assert len(client.calls) == client_calls + 1
    # The cut has not moved yet: the prompt keeps the old summary (unchanged prefix)
    assert memory.current_summary(conversation_id, first) == stored[0]
    assert memory.get_summary(conversation_id)[1] == 2
    # The cut moves: the prepared summary is adopted at once, with no model call before the answer
    calls = len(client.calls)
    memory.current_summary(conversation_id, later)
    assert memory.get_summary(conversation_id)[1] == 4
    assert len(client.calls) == calls
