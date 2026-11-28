"""
Context calibration (engine/llm/context/context_calibration.py + MemoryPlanner): observation is the source of truth.

A fake Ollama + llama.cpp runtime reproduces what was measured on a real 8 GB GPU with qwen3.5:4b (f16 cache):
size = 2915 MB + 34 KB per token when the whole model is on the GPU (3187 MB at 8k, 4275 MB at 40k), 909 MB used
beyond `size`, ~850 MB kept free by the runtime; 6134 MB free before the load. Above ~40k tokens the load is
partly on the CPU (size inflated by the CPU-side buffers, 4375 MB on the GPU).

  1. pure line fitting and the persisted store;
  2. partial load detected -> smaller context at the NEXT turn, the cost persisted and reused after a restart;
  3. a load that fits -> nothing changes; a big GPU -> nothing changes;
  4. a manual choice that does not fit -> kept, with a warning for the model menu;
  5. multi-turn chat through the real ChatRunner: the re-decision happens between turns, never within one, and
     every request of a turn extends the previous one.
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
from types import SimpleNamespace

import pytest

from engine.llm.context import context_calibration as cc
from engine.llm.residency import memory_planner as mp
from engine.llm.context.context_calibration import CalibrationStore, calibration_key, fit_line, learned_overhead
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo

MB = 1024 * 1024
QWEN35_INFO = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
               "qwen35.attention.head_count_kv": None, "qwen35.attention.key_length": 256,
               "qwen35.attention.value_length": 256, "qwen35.embedding_length": 2560,
               "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128, "qwen35.context_length": 262144}
QWEN35_TENSORS = [{"name": f"blk.{i}.attn_{kind}.weight", "shape": [2560, 1024]}
                  for i in range(3, 32, 4) for kind in ("k", "v")]
QWEN35 = ModelInfo(name="qwen3.5:4b", capabilities=["tools", "vision"], context_length=262144, size_bytes=3232 * MB,
                   parameter_size="4.7B", family="qwen35", quantization="Q4_K_M")


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


class FakeRuntime:
    """Ollama on one GPU: loads a model at a context, reports /api/ps and the free VRAM like the real one."""

    def __init__(self, free_mb=6134, total_mb=8192, intercept_mb=2915.0, bytes_per_token=34816, extra_mb=909,
                 margin_mb=850, cpu_buffers_mb=700):
        self.free_mb, self.total_mb = free_mb, total_mb
        self.intercept, self.bpt, self.extra, self.margin, self.cpu = intercept_mb, bytes_per_token, extra_mb, \
            margin_mb, cpu_buffers_mb
        self.running: list[dict] = []
        self.loads: list[int] = []
        self.shows = 0

    def full_size(self, ctx: int) -> float:
        return self.intercept + self.bpt * ctx / MB

    def fits(self, ctx: int) -> bool:
        return self.full_size(ctx) + self.extra + self.margin <= self.free_mb

    def load(self, name: str, ctx: int) -> None:
        if self.running and self.running[0]["context_length"] == ctx:
            return
        self.loads.append(ctx)
        size = self.full_size(ctx)
        if self.fits(ctx):
            vram = size
        else:
            size, vram = size + self.cpu, self.free_mb - self.extra - self.margin
        self.running = [{"name": name, "model": name, "context_length": ctx, "size": int(size * MB),
                         "size_vram": int(vram * MB)}]

    def free_now(self) -> int:
        used = sum(e["size_vram"] / MB + self.extra for e in self.running)
        return int(self.free_mb - used)

    async def gpu(self) -> GpuMemory:
        free = self.free_now()
        return GpuMemory(self.total_mb, self.total_mb - free, free, True)

    # the Ollama client surface the planner uses
    async def list_running(self):
        return [dict(e) for e in self.running]

    async def show_model(self, name):
        self.shows += 1
        return {"model_info": QWEN35_INFO, "tensors": QWEN35_TENSORS}

    async def list_models(self):
        return []


def planner_on(runtime: FakeRuntime, tmp_path, monkeypatch) -> MemoryPlanner:
    monkeypatch.setattr(mp.planner, "query_gpu_memory", runtime.gpu)
    planner = MemoryPlanner(runtime, 16384, policy=ContextPolicy(), overrides_file=tmp_path / "ctx.json")
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 45000}
    return planner


def call(planner: MemoryPlanner, runtime: FakeRuntime, min_ctx: int = 12000) -> int:
    """One request of a turn: the planner's options, then Ollama loads the model with them (if different)."""
    planner._running_cache = None
    options = run(planner.options_for(QWEN35, 16384, min_ctx=min_ctx))
    runtime.load(QWEN35.name, options["num_ctx"])
    planner._running_cache = None
    return options["num_ctx"]


def turn(planner: MemoryPlanner, runtime: FakeRuntime, steps: int = 3, min_ctx: int = 12000) -> list[int]:
    run(planner.begin_turn(QWEN35))
    return [call(planner, runtime, min_ctx) for _ in range(steps)]


# --------------------------------------------------------------------------- #
# 1. The line and the store
# --------------------------------------------------------------------------- #

def test_line_from_whole_loads_is_exact_and_partial_loads_err_on_the_safe_side():
    points = [{"ctx": 8192, "size_mb": 3187, "vram_mb": 3187}, {"ctx": 32768, "size_mb": 4003, "vram_mb": 4003}]
    intercept, bpt = fit_line(points, analytic_bytes_per_token=40960, analytic_size_min_mb=3808, min_ctx=8192)
    assert bpt == pytest.approx(34816, rel=0.01) and intercept == pytest.approx(2915, abs=2)
    # One whole load: the line through it with the analytic slope
    intercept, bpt = fit_line(points[1:], analytic_bytes_per_token=40960, analytic_size_min_mb=3808, min_ctx=8192)
    assert bpt == 40960 and intercept + bpt * 32768 / MB == pytest.approx(4003)
    # Only a partial load: (size_at_ctx - size_at_min) / (ctx - min), the size at min from the model file
    partial = [{"ctx": 65536, "size_mb": 5810, "vram_mb": 4481}]
    intercept, bpt = fit_line(partial, analytic_bytes_per_token=40960, analytic_size_min_mb=3808, min_ctx=8192)
    assert bpt == pytest.approx((5810 - 3808) * MB / (65536 - 8192))
    assert intercept + bpt * 65536 / MB == pytest.approx(5810)        # passes through the (overstated) measurement
    assert fit_line([], analytic_bytes_per_token=1, analytic_size_min_mb=1, min_ctx=8192) is None


def test_store_persists_and_forgets_another_file(tmp_path):
    store = CalibrationStore(tmp_path / "cal.json")
    key = calibration_key("m", "Q4_K_M", "f16")
    store.record(key, ctx=8192, size_mb=3187, vram_mb=3187, file_mb=3232, extra_mb=909)
    store.record(key, ctx=8192, size_mb=3190, vram_mb=3190, file_mb=3232)          # same context: replaced
    again = CalibrationStore(tmp_path / "cal.json")
    entry = again.entry(key, 3232, 1)
    assert len(entry["points"]) == 1 and entry["points"][0]["size_mb"] == 3190 and entry["extra_mb"] == 909
    assert again.entry(key, 4000, 1) is None                                      # re-pulled model: start again
    assert again.entry(key, 3232, 2) is None                                      # other OLLAMA_NUM_PARALLEL
    assert learned_overhead(entry, 922) == 909 + 922
    assert learned_overhead({"overhead_mb": 2000, "extra_mb": 909}, 922) == 2000
    assert learned_overhead(None, 922) is None


# --------------------------------------------------------------------------- #
# 2. Partial load -> smaller context at the next turn, persisted and reused
# --------------------------------------------------------------------------- #

def test_live_bug_adopted_64k_partial_load_is_corrected_at_the_next_turn(tmp_path, monkeypatch):
    runtime = FakeRuntime()
    runtime.load(QWEN35.name, 65536)                       # loaded at 64k by someone: 4375 / 5791 MB on the GPU
    planner = planner_on(runtime, tmp_path, monkeypatch)
    # The turn that finds it: measured at its start, but nothing can be planned better without a measurement...
    first = turn(planner, runtime)
    assert first[0] < 65536 and runtime.fits(first[0])     # ... the measurement at the start already corrects it
    assert len(set(first)) == 1                            # one context for the whole turn
    decision = planner.context_decisions()[QWEN35.name]
    assert decision["cost_source"] == "calibrated"
    # Then stable (whole on the GPU: nothing to correct)
    assert set(turn(planner, runtime)) == {first[0]}
    assert runtime.loads == [65536, first[0]]
    saved = json.loads((tmp_path / "context_calibration.json").read_text())
    entry = saved[calibration_key(QWEN35.name, "Q4_K_M", "f16")]
    assert {p["ctx"] for p in entry["points"]} == {65536, first[0]}


def test_partial_load_mid_turn_waits_for_the_next_turn_then_the_cost_is_reused(tmp_path, monkeypatch):
    runtime = FakeRuntime()
    planner = planner_on(runtime, tmp_path, monkeypatch)
    # The analytic plan is too optimistic here (as with a misdetected 8-bit cache): 64k is planned
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "q4_0")
    first = turn(planner, runtime)
    assert first == [first[0]] * 3 and not runtime.fits(first[0])     # partial, but never changed within the turn
    assert planner._pending.get(QWEN35.name)                            # decided again at the next safe point
    # Next turn: decided again at its start with the measured cost; Ollama reloads once
    second = turn(planner, runtime)
    assert len(set(second)) == 1 and second[0] < first[0] and runtime.fits(second[0])
    assert runtime.loads == [first[0], second[0]]
    third = turn(planner, runtime)
    assert set(third) == {second[0]} and len(runtime.loads) == 2       # stable
    # After a restart (model not loaded, more VRAM free than the default reserve assumes) the calibration decides:
    # the first load already fits whole, close to the largest context that does
    restarted_runtime = FakeRuntime()
    restarted = planner_on(restarted_runtime, tmp_path, monkeypatch)
    ctx = turn(restarted, restarted_runtime)[0]
    assert restarted_runtime.fits(ctx) and ctx >= 32768
    decision = restarted.context_decisions()[QWEN35.name]
    assert decision["cost_source"] == "calibrated" and decision["cost_kb_per_token"] > 0
    assert decision["limit"] == "measured"


def test_warm_up_corrects_at_once(tmp_path, monkeypatch):
    runtime = FakeRuntime()
    planner = planner_on(runtime, tmp_path, monkeypatch)
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "q4_0")
    planned = call(planner, runtime)
    corrected = run(planner.after_load(QWEN35, 16384, min_ctx=12000))
    assert corrected is not None and corrected["num_ctx"] < planned
    runtime.load(QWEN35.name, corrected["num_ctx"])
    assert runtime.fits(corrected["num_ctx"])
    assert run(planner.after_load(QWEN35, 16384, min_ctx=12000)) is None      # measured again: fine


def test_never_below_what_the_prompt_needs(tmp_path, monkeypatch):
    runtime = FakeRuntime()
    runtime.load(QWEN35.name, 65536)
    planner = planner_on(runtime, tmp_path, monkeypatch)
    assert set(turn(planner, runtime, min_ctx=60000)) == {65536}             # lowering would truncate the prompt


def test_a_model_that_cannot_fit_whole_is_not_reloaded(tmp_path, monkeypatch):
    runtime = FakeRuntime(free_mb=3000)                    # like a 30B on 8 GB: partly on the CPU at any context
    runtime.load(QWEN35.name, 32768)
    planner = planner_on(runtime, tmp_path, monkeypatch)
    for _ in range(2):
        assert set(turn(planner, runtime)) == {32768}
    assert runtime.loads == [32768] and not planner._pending and not planner._recalibrations
    entry = planner.calibration.entry(calibration_key(QWEN35.name, "Q4_K_M", "f16"), 3232, 1)
    assert entry["points"][0]["vram_mb"] < entry["points"][0]["size_mb"]        # measured all the same


# --------------------------------------------------------------------------- #
# 3. Fits -> no change; big GPU -> no change
# --------------------------------------------------------------------------- #

def test_a_load_that_fits_changes_nothing(tmp_path, monkeypatch):
    runtime = FakeRuntime()
    runtime.load(QWEN35.name, 32768)
    planner = planner_on(runtime, tmp_path, monkeypatch)
    for _ in range(3):
        assert set(turn(planner, runtime)) == {32768}
    assert runtime.loads == [32768] and not planner._pending


def test_big_gpu_keeps_the_quality_cap(tmp_path, monkeypatch):
    runtime = FakeRuntime(free_mb=23000, total_mb=24576)
    planner = planner_on(runtime, tmp_path, monkeypatch)
    assert set(turn(planner, runtime)) == {65536}                             # quality cap of a 4.7B model
    assert set(turn(planner, runtime)) == {65536} and runtime.loads == [65536]
    restarted = planner_on(FakeRuntime(free_mb=23000, total_mb=24576), tmp_path, monkeypatch)
    assert run(restarted.options_for(QWEN35, 16384, min_ctx=12000))["num_ctx"] == 65536   # calibrated: same


# --------------------------------------------------------------------------- #
# 4. Manual choice
# --------------------------------------------------------------------------- #

def test_a_manual_choice_that_does_not_fit_is_kept_with_a_warning(tmp_path, monkeypatch):
    runtime = FakeRuntime()
    planner = planner_on(runtime, tmp_path, monkeypatch)
    planner.set_context_override(QWEN35.name, 65536)
    assert set(turn(planner, runtime)) == {65536}
    assert set(turn(planner, runtime)) == {65536} and runtime.loads == [65536]     # never lowered
    decision = planner.context_decisions()[QWEN35.name]
    assert decision["limit"] == "manual"
    assert decision["note_key"].startswith("With this context only {percent}% of the model fits in GPU memory")
    assert decision["note_params"]["percent"] < 100 and decision["note_params"]["auto"] < 64
    # The menu's fit check uses the measured cost too
    fit = run(planner.fit_estimate(QWEN35, 65536))
    assert fit["fits"] is False and fit["cost_source"] == "calibrated"


# --------------------------------------------------------------------------- #
# 5. Multi-turn chat through the ChatRunner: re-decided between turns, never within one
# --------------------------------------------------------------------------- #

class ChatModel:
    """Fake Ollama chat: the runtime loads the model with the requested context; one tool call per turn."""

    def __init__(self, runtime: FakeRuntime):
        self.runtime = runtime
        self.requests: list[dict] = []
        self.turn = 0
        self.step = 0

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"turn": self.turn, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                              "options": dict(options or {})})
        self.runtime.load(model, (options or {}).get("num_ctx"))
        self.step += 1
        if self.step == 1:
            message = {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                   "arguments": {"path": "notes.txt"}}}]}
        else:
            message = {"content": f"Answer {self.turn}.{self.step}: " + "fine " * 40}

        async def stream():
            yield {"message": message, "done": True, "done_reason": "stop", "prompt_eval_count": 3000,
                   "prompt_eval_duration": int(2e9), "eval_count": 50}
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None):
        return {"content": '{"ok": true, "problems": []}'}


def test_multi_turn_chat_redecides_between_turns_only(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    runtime = FakeRuntime()
    planner = planner_on(runtime, tmp_path, monkeypatch)
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "q4_0")     # too optimistic a plan for turn 1
    monkeypatch.setattr(mp.policy, "RUNNING_CACHE_S", 0)
    services.memory_planner = planner
    model = ModelInfo(name=QWEN35.name, capabilities=["tools"], context_length=262144, size_bytes=3232 * MB,
                      parameter_size="4.7B", family="qwen35", quantization="Q4_K_M")
    fake = ChatModel(runtime)

    async def get_model(name):
        return model if name == model.name else None

    async def nothing(*args, **kwargs):
        return []

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    tools = [services.tools.get("read_file")]

    async def select(*args, **kwargs):
        return list(tools)

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    (services.settings.paths.workspace_dir / "notes.txt").parent.mkdir(parents=True, exist_ok=True)
    (services.settings.paths.workspace_dir / "notes.txt").write_text("some notes", encoding="utf-8")
    cid = services.conversations.create_conversation()["id"]

    async def drain(stream):
        return [json.loads(sse[6:]) async for sse in stream]

    for number, text in enumerate(("Read notes.txt please.", "Read notes.txt again.", "And once more?"), 1):
        fake.turn, fake.step = number, 0
        request = ChatTurnRequest(conversation_id=cid, message=text, model=model.name, language="en")
        events = asyncio.run(drain(ChatRunner(services).stream_turn(request)))
        assert events[-1]["type"] == "done", events[-3:]
        assert not [e for e in events if e["type"] == "error"]
    steps = [r for r in fake.requests if str(r["messages"][0].get("content") or "").startswith("You are MainProfile")]
    by_turn = {n: [r for r in steps if r["turn"] == n] for n in (1, 2, 3)}
    assert all(len(requests) >= 2 for requests in by_turn.values())
    contexts = {n: {r["options"]["num_ctx"] for r in requests} for n, requests in by_turn.items()}
    # One context per turn; the partial load of turn 1 is corrected at the start of turn 2, then stable
    assert all(len(c) == 1 for c in contexts.values()), contexts
    first, second, third = (next(iter(contexts[n])) for n in (1, 2, 3))
    assert not runtime.fits(first) and second < first and runtime.fits(second) and third == second
    assert runtime.loads == [first, second]
    # Within each turn every request extends the previous one (prompt-cache contract)
    for requests in by_turn.values():
        for previous, current in zip(requests, requests[1:]):
            assert current["messages"][:len(previous["messages"])] == previous["messages"]
            assert current["tools"] == previous["tools"]
    entry = planner.calibration.entry(calibration_key(model.name, "Q4_K_M", "q4_0"), 3232, 1)
    assert entry and entry.get("overhead_mb") and len(entry["points"]) == 2


def test_documented_fallback_numbers():
    assert cc.UNCALIBRATED_HYBRID_FACTOR == 0.6 and cc.FULL_SHARE == 0.99
    assert cc.safety_mb(8192) == pytest.approx(163.84) and cc.safety_mb(2048) == 128


def test_an_embedding_model_does_not_look_like_a_compressed_cache():
    """Root cause of the live bug: bge-m3 (ps size 633 MB < its 1104 MB file) read as 'compressed' -> q8_0 planned."""
    from engine.llm.residency import ollama_tuning

    class Client:
        async def list_running(self):
            return [{"name": "bge-m3:latest", "context_length": 4096, "size": 633 * MB}]

        async def list_models(self):
            return [{"name": "bge-m3:latest", "size": 1104 * MB}]

        async def show_model(self, name):
            return {"model_info": {"general.architecture": "bert", "bert.block_count": 24,
                                   "bert.attention.head_count": 16, "bert.embedding_length": 1024,
                                   "bert.pooling_type": 2}}

    observed, details = run(ollama_tuning.observed_cache_type(Client()))
    assert observed is None and details.get("reason")
