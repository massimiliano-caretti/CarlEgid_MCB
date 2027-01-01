"""
Context safety of the calls to the models (code review 2026-10-06: C3, H15, H16, M41, M43 and two low items).

  - C3: side/background calls that set no num_ctx get one that holds prompt + reply (the loaded context when it
    does, no reload); summaries and batch jobs clip their input to the context they will really have;
  - H15: the token estimate counts CJK / other non-ASCII scripts and learns a per-model factor from the real
    prompt sizes (prompt_eval_count);
  - H16: the context is planned for the WHOLE expected reply; when it cannot hold it, num_predict is capped;
  - M43: a context grown while the model is loaded is pinned until Ollama reports it (no reload ping-pong);
  - M41: a cancelled llama-server start-up leaves no orphan server;
  - gpu_coordinator: a cancelled queued generation wakes the requests it was holding back;
  - warm-up: the Ollama tuning is checked before the warm-up plans its context.
No real model is loaded: Ollama is an httpx MockTransport or a fake.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import httpx
import pytest

from engine.agents.loop import agent_loop as al
from engine.llm.backends.ollama_call_options import LIMIT_ONLY
from engine.llm.context import call_context
from engine.llm.context import context_builder as cb
from engine.llm.residency import memory_planner as mp
from engine.llm.context.context_builder import (
    clip_to_tokens, estimate_text_tokens, full_reply_reserve, observe_prompt_tokens, reply_limit, reply_reserve,
    reset_token_calibration, token_factor,
)
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.backends.ollama_client import OllamaClient


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def clean_calibration():
    reset_token_calibration()
    yield
    reset_token_calibration()


class FakeOllamaHttp:
    """/api/ps with the given loaded models; /api/chat records the payload and reports prompt_eval_count."""

    def __init__(self, running=(), prompt_eval_count=0):
        self.running, self.prompt_eval_count, self.chats = list(running), prompt_eval_count, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": self.running})
        payload = json.loads(request.content)
        self.chats.append(payload)
        done = {"model": payload["model"], "done": True, "message": {"role": "assistant", "content": "ok"},
                "prompt_eval_count": self.prompt_eval_count, "eval_count": 2}
        if payload.get("stream"):
            return httpx.Response(200, content=(json.dumps(done) + "\n").encode())
        return httpx.Response(200, json=done)

    def client(self) -> OllamaClient:
        client = OllamaClient("http://ollama.test")
        transport = httpx.MockTransport(self.handler)
        http = httpx.AsyncClient(transport=transport)
        client._client = lambda: http
        return client


def long_prompt(tokens: int) -> list[dict]:
    return [{"role": "user", "content": "Summarise this. " + "word " * int(tokens * cb.CHARS_PER_TOKEN / 5)}]


# --------------------------------------------------------------------------- #
# C3: side calls get a context that holds them
# --------------------------------------------------------------------------- #

def test_side_call_to_a_model_not_loaded_gets_a_context_that_holds_prompt_and_reply():
    fake = FakeOllamaHttp()
    messages = long_prompt(6000)                     # the live bug: 4.7k-6.9k-token summaries at Ollama's 4096
    run(fake.client().chat("summary:4b", messages, think=False))
    num_ctx = fake.chats[0]["options"]["num_ctx"]
    needed = call_context.estimated_prompt_tokens(messages) + call_context.SIDE_REPLY_TOKENS
    assert num_ctx >= needed and num_ctx % 4096 == 0
    small = FakeOllamaHttp()
    run(small.client().chat("title:1b", [{"role": "user", "content": "Title for: hello"}], think=False))
    assert small.chats[0]["options"]["num_ctx"] == call_context.MIN_SIDE_CONTEXT


def test_side_call_keeps_the_loaded_context_when_it_holds_the_prompt():
    fake = FakeOllamaHttp(running=[{"name": "main:8b", "model": "main:8b", "context_length": 16384}])
    client = fake.client()
    run(client.chat("main:8b", long_prompt(3000), options={"temperature": 0}))
    assert fake.chats[0]["options"] == {"temperature": 0, "num_ctx": 16384}       # no reload
    assert run(client.context_for("main:8b")) == 16384
    assert run(client.context_for("main:8b", {"num_ctx": 8192})) == 8192
    assert run(client.context_for("other")) is None


def test_side_call_grows_a_loaded_context_that_would_truncate_it():
    fake = FakeOllamaHttp(running=[{"name": "m", "model": "m", "context_length": 4096}])
    messages = long_prompt(5000)
    run(fake.client().chat("m", messages, options={"num_predict": 200}))
    num_ctx = fake.chats[0]["options"]["num_ctx"]
    assert num_ctx >= call_context.estimated_prompt_tokens(messages) + 200 and num_ctx > 4096


def test_explicit_context_is_kept_when_it_fits_and_streaming_is_covered_too():
    fake = FakeOllamaHttp()
    client = fake.client()

    async def stream():
        return [c async for c in client.chat_stream("m", long_prompt(2000), options={"num_ctx": 32768})]
    run(stream())
    assert fake.chats[0]["options"]["num_ctx"] == 32768


@pytest.mark.parametrize("think", [False, True])
def test_a_limit_far_above_the_answer_never_enlarges_the_context(think):
    """agent.step_output_ceiling on a 28k context: the model stays as it is loaded, and Ollama still gets the limit."""
    fake, options = FakeOllamaHttp(), {"num_ctx": 28672, "num_predict": 20_480}
    client, messages = fake.client(), long_prompt(9000)
    run(client.chat("m", messages, think=think, options={**options, LIMIT_ONLY: True}))
    assert fake.chats[-1]["options"] == options
    run(client.chat("m", messages, think=think, options=options))                         # a length really expected
    assert fake.chats[-1]["options"]["num_ctx"] > 28672


def test_fitted_context_rules():
    assert call_context.fitted_context(1000, 1024, loaded=16384) == 16384
    assert call_context.fitted_context(15500, 1024, loaded=16384) == 24576       # 16524 * 1.25, rounded up
    assert call_context.fitted_context(15500, 1024, explicit=16384) == 24576
    assert call_context.fitted_context(500, 100) == call_context.MIN_SIDE_CONTEXT
    assert call_context.fitted_context(16384 - 1024, 1024 + 20, loaded=16384) == 16384   # rounding slack: no reload


def test_summary_input_is_clipped_to_the_loaded_context():
    from engine.memory.short_term_memory import SUMMARY_PROMPT, ShortTermMemory

    class Client:
        def __init__(self):
            self.prompts = []

        async def context_for(self, model, options=None):
            return 4096

        async def chat(self, model, messages, think=None, options=None, **kwargs):
            self.prompts.append(messages[0]["content"])
            return {"content": "summary"}

    client = Client()
    memory = ShortTermMemory(None, client, "summary:4b")
    pending = [{"seq": i, "role": "user", "content": "x " * 1990} for i in range(1, 9)]   # ~9k tokens in all
    steps = run(memory._extend("", pending, None))
    assert steps and steps[-1][1] == 8                                   # every message summarised
    assert len(client.prompts) > 1                                       # in chunks the context holds
    for prompt in client.prompts:
        assert estimate_text_tokens(prompt) + 8 + 1024 <= 4096
    assert SUMMARY_PROMPT.split("\n")[0] in client.prompts[0]


def test_batch_document_is_clipped_to_the_loaded_context(tmp_path):
    from types import SimpleNamespace

    from engine.assistant.scheduler import batch_jobs

    class Ollama:
        async def context_for(self, model, options=None):
            return 8192

    runner = batch_jobs.BatchJobRunner.__new__(batch_jobs.BatchJobRunner)
    runner._services = SimpleNamespace(ollama=Ollama())
    text = "data " * 20000
    fixed = batch_jobs.SYSTEM_PROMPT + "instruction"
    clipped = run(runner._fit_document("m", {}, text, fixed))
    tokens = estimate_text_tokens(clipped)
    assert len(clipped) < len(text)
    assert tokens + batch_jobs.reply_budget(tokens) + estimate_text_tokens(batch_jobs.SYSTEM_PROMPT) <= 8192
    short = "short document"
    assert run(runner._fit_document("m", {}, short, "instruction")) == short

    class NotLoaded:
        async def context_for(self, model, options=None):
            return None
    runner._services = SimpleNamespace(ollama=NotLoaded())
    assert run(runner._fit_document("m", {}, text, "instruction")) == text   # the call gets a context that holds it
    for available in (3000, 6000, 12000, 40000):
        room = batch_jobs.document_room(available)
        assert room + batch_jobs.reply_budget(room) <= available


# --------------------------------------------------------------------------- #
# H15: token estimate
# --------------------------------------------------------------------------- #

def test_cjk_and_cyrillic_text_are_not_underestimated():
    assert estimate_text_tokens("你好世界" * 250) == 1000                 # ~1 token per CJK character
    assert estimate_text_tokens("こんにちは" * 200) == 1000
    assert estimate_text_tokens("Привет" * 200) >= 600                   # ~2 characters per token
    assert estimate_text_tokens("hello " * 700) == 1200                   # ASCII unchanged (3.5 chars/token)
    assert cb.estimate_tokens({"content": "你好" * 100}) >= 200
    clipped = clip_to_tokens("你好世界" * 1000, 100)
    assert estimate_text_tokens(clipped) <= 100 and len(clipped) >= 95


def test_learned_factor_is_conservative_and_reaches_the_budget_and_the_planner():
    assert token_factor("m") == 1.0
    observe_prompt_tokens("m", 1000, 800)                 # a cached prefix: smaller, never lowers the estimate
    assert token_factor("m") == 1.0
    observe_prompt_tokens("m", 100, 300)                  # too small to be a tokenizer ratio
    observe_prompt_tokens("m", 1000, 9000)                # implausible (another prompt)
    assert token_factor("m") == 1.0
    observe_prompt_tokens("m", 1000, 1400)
    observe_prompt_tokens("m", 1000, 1200)
    assert token_factor("m") == pytest.approx(1.4) and token_factor("other") == 1.0
    model = ModelInfo(name="m", context_length=32768)
    builder = cb.ContextBuilder(16384)
    plain = cb.ContextBuilder(16384).history_budget(ModelInfo(name="other", context_length=32768), "", 16384)
    assert builder.history_budget(model, "", 16384) == int((16384 - reply_reserve(16384)) / 1.4)
    assert plain == 16384 - reply_reserve(16384)


def test_the_client_learns_the_ratio_from_prompt_eval_count():
    messages = long_prompt(2000)
    estimate = call_context.estimated_prompt_tokens(messages)
    fake = FakeOllamaHttp(prompt_eval_count=int(estimate * 1.5))
    client = fake.client()
    run(client.chat("ru:7b", messages))
    assert token_factor("ru:7b") == pytest.approx(1.5, rel=0.01)
    first = fake.chats[0]["options"]["num_ctx"]
    run(client.chat("ru:7b", long_prompt(7000)))
    assert fake.chats[1]["options"]["num_ctx"] >= int(call_context.estimated_prompt_tokens(long_prompt(7000)) * 1.5)
    assert first >= estimate


class PlannerClient:
    def __init__(self, running=None):
        self.running = running or []

    async def list_running(self):
        return list(self.running)

    async def show_model(self, name):
        return {}

    async def list_models(self):
        return []


def test_planner_raises_the_needed_context_by_the_learned_factor():
    planner = MemoryPlanner(PlannerClient(), 8192, policy=ContextPolicy(adaptive=False))
    planner._gpu_cache = (1e18, GpuMemory())
    model = ModelInfo(name="m", context_length=131072)
    base = run(planner.options_for(model, 8192, min_ctx=16384))["num_ctx"]
    for _ in range(3):
        observe_prompt_tokens("m", 1000, 1500)
    planner._decisions.clear()
    assert run(planner.options_for(model, 8192, min_ctx=16384))["num_ctx"] >= 16384 * 1.5 > base - 1


# --------------------------------------------------------------------------- #
# H16: the reply reserve
# --------------------------------------------------------------------------- #

def test_required_context_holds_the_whole_expected_reply():
    reply = cb.expected_reply_tokens(coding=True, thinking=True, tool_names=("write_file",))     # 6144
    assert reply == 6144
    for fixed in (1000, 3000, 9000, 14000):
        window = al.required_context(fixed, reply_tokens=reply)
        assert window - full_reply_reserve(reply) - fixed >= al.WORKING_ROOM_TOKENS
        # The history window keeps the capped reserve; the answer is then capped to it (never beyond num_ctx)
        limit = reply_limit(window, reply)
        assert (limit or full_reply_reserve(reply)) == reply_reserve(window, reply)


def test_a_context_that_cannot_hold_the_reply_caps_num_predict():
    assert reply_limit(8192, 6144) == 2048 and reply_reserve(8192, 6144) == 2048     # history keeps 75%
    assert reply_limit(8192, 2560) == 2048
    assert reply_limit(65536, 6144) is None
    for num_ctx in (2048, 4096, 8192, 16384):
        for reply in (1024, 2560, 6144, 12000):
            limit = reply_limit(num_ctx, reply)
            answer = limit if limit is not None else full_reply_reserve(reply)
            assert answer <= reply_reserve(num_ctx, reply)                 # prompt + answer <= num_ctx


def test_agent_step_caps_num_predict_when_the_model_maximum_binds(monkeypatch):
    """Through AgentLoop._step_messages: a 8k-native model on a coding + thinking turn gets num_predict = reserve."""
    from types import SimpleNamespace

    model = ModelInfo(name="small:3b", capabilities=["tools", "thinking"], context_length=8192)

    class Planner:
        async def options_for(self, model, requested, min_ctx=0):
            return {"num_ctx": min(min_ctx, model.context_length)}

    loop = al.AgentLoop.__new__(al.AgentLoop)
    loop._config = SimpleNamespace(model=model, options={}, coding=True)
    loop._turn_reply_tokens = 6144
    loop._recall_tool_decided = True
    loop._recall_due = False
    loop._window_started = True
    loop._tools = {}
    loop._schema_cache = None
    loop._services = SimpleNamespace(memory_planner=Planner(),
                                     context_builder=cb.ContextBuilder(8192))

    class Transcript:
        def set_turn_note(self, note):
            pass

        async def build_messages(self, *args, **kwargs):
            return [{"role": "system", "content": "s"}]
    loop._transcript = Transcript()
    loop._flush_notes = lambda: None
    loop._window_state = lambda: None
    options, _ = run(loop._step_messages(SimpleNamespace(stable="system prompt"), ""))
    assert options["num_ctx"] == 8192 and options["num_predict"] == 2048


# --------------------------------------------------------------------------- #
# M43: a grown context is pinned
# --------------------------------------------------------------------------- #

def test_grown_context_is_pinned_until_ollama_reports_it():
    client = PlannerClient([{"name": "m", "model": "m", "context_length": 8192, "size": 1, "size_vram": 1}])
    planner = MemoryPlanner(client, 8192, policy=ContextPolicy(adaptive=False))
    planner._gpu_cache = (1e18, GpuMemory())
    model = ModelInfo(name="m", context_length=131072)
    grown = run(planner.options_for(model, 8192, min_ctx=12000))["num_ctx"]
    assert grown > 8192
    planner._running_cache = None                        # /api/ps still reports the old load (or a cached answer)
    assert run(planner.options_for(model, 8192, min_ctx=3000))["num_ctx"] == grown     # no reload back to 8192
    client.running[0]["context_length"] = grown          # Ollama reloaded it
    planner._running_cache = None
    assert run(planner.options_for(model, 8192, min_ctx=3000))["num_ctx"] == grown
    assert "m" not in planner._reload_to


# --------------------------------------------------------------------------- #
# M41: no orphan llama-server
# --------------------------------------------------------------------------- #

def test_cancelled_llamacpp_start_stops_the_server(tmp_path, monkeypatch):
    from engine.llm.backends import llamacpp as lb

    started = []

    class Process(lb.LlamaServerProcess):
        def start(self):
            self._process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            started.append(self)

        async def wait_ready(self, timeout_s):
            await asyncio.sleep(3600)                    # llama-server still loading the model

    monkeypatch.setattr(lb.process, "LlamaServerProcess", Process)
    backend = lb.LlamaCppBackend.__new__(lb.LlamaCppBackend)

    async def main():
        backend._settings = SimpleSettings()
        backend._data_dir = tmp_path
        backend._yarn = {}
        backend.binary = lambda: "llama-server"

        async def profile(model):
            return lb.ModelProfile(name=model, gguf_path=str(tmp_path / "m.gguf"), file_bytes=1, block_count=4,
                                   expert_count=8)
        backend.profile = profile
        (tmp_path / "m.gguf").write_bytes(b"GGUF")
        backend._context_for = lambda profile, requested: 4096

        async def features(binary):
            return lb.parse_help("--n-cpu-moe")
        backend.features = features

        async def no_vram(model=None):
            return 0
        backend._ollama_vram_mb = no_vram

        async def gpu():
            return GpuMemory(8192, 0, 8192, True)
        backend._gpu = gpu
        backend._manual_cpu_moe = lambda profile: 2
        backend._cache_type = lambda model="": "f16"
        backend._crashes, backend._cooldown_until = [], {}
        backend._aliases = {}                            # no llamacpp.local_models
        task = asyncio.create_task(backend._start_server("moe", 4096))
        while not started and not task.done():           # a start that fails must fail the test, never hang it
            await asyncio.sleep(0.01)
        assert started, task.exception()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    run(main())
    assert started and not started[0].alive


class SimpleSettings:
    port = 0
    flash_attn = True
    parallel = 1
    threads = 0
    extra_args = []
    startup_timeout_s = 300


# --------------------------------------------------------------------------- #
# LOW: GPU coordinator, warm-up order
# --------------------------------------------------------------------------- #

def test_cancelled_queued_generation_wakes_the_waiting_requests():
    async def main():
        gpu = GpuCoordinator()
        holder_entered, release = asyncio.Event(), asyncio.Event()

        async def holder():
            async with gpu.shared():
                holder_entered.set()
                await release.wait()

        async def generation():
            async with gpu.exclusive():
                pass

        async def request():
            async with gpu.shared():
                return "served"

        first = asyncio.create_task(holder())
        await holder_entered.wait()
        queued = asyncio.create_task(generation())       # waits for the holder
        await asyncio.sleep(0.01)
        waiting = asyncio.create_task(request())         # waits behind the queued generation
        await asyncio.sleep(0.01)
        queued.cancel()                                  # the user cancels the generation
        result = await asyncio.wait_for(waiting, 2)      # before the fix: blocked until the holder finished
        release.set()
        await first
        return result, gpu.generation_busy
    assert run(main()) == ("served", False)


def test_warm_up_runs_the_tuning_check_before_planning(monkeypatch):
    from types import SimpleNamespace

    from engine.llm.residency import ollama_tuning
    from engine.app import warm_up

    order = []

    async def check(ollama, base_url, force=False):
        order.append(("check", force))
        return {}

    async def warm(services):
        order.append(("warm_up", None))
        return True

    async def refresh():
        return []

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(ollama_tuning, "check", check)
    monkeypatch.setattr(warm_up, "warm_up_default_model", warm)
    services = SimpleNamespace(
        models=SimpleNamespace(refresh=refresh), ollama=None,
        settings=SimpleNamespace(residency=SimpleNamespace(warm_up_default_model=True),
                                 ollama=SimpleNamespace(base_url="http://x")),
        mcp=SimpleNamespace(start=nothing), tools=None, permissions=None,
        tool_selector=SimpleNamespace(warm_up=nothing), location=SimpleNamespace(refresh_in_background=lambda: None))
    run(warm_up.background_startup(services))
    assert order == [("check", False), ("warm_up", None), ("check", True)]
