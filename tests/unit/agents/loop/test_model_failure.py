"""
A model failure never ends a chat turn in silence: the abort rule against the real cases of the 2026-10-31 audit, the
one retry, and the stored message. Fake model clients only.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest

from engine.agents.chat import failure_note
from engine.agents.chat.turn_phases import cleanup
from engine.agents.loop import language_check, model_stall
from engine.agents.loop.model_stall import CPU, DISCONNECTED, TIMEOUT, ModelStalled, failure_kind, wrong_placement
from engine.llm.backends.interruptions import BackendInterrupted
from engine.llm.backends.ollama_client import ContextOverflowError, ModelTimeoutError, OllamaError
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency.contention import Diagnosis
from tests.unit.agents.loop.test_agent_robustness import FakeOllama, harness, run_turn, statuses  # noqa: F401


def seen(percent, free, loaded=True, total=8192) -> Diagnosis:
    return Diagnosis(model="m", seconds=120, loaded=loaded, vram_percent=percent, gpu_free_mb=free, gpu_total_mb=total)


@pytest.mark.parametrize("case, expected", [
    (seen(0, 6701), True),               # 10-27 09:21 lfm2.5:8b, 900 s timeout (#10385)
    (seen(0, 6426), True),               # 10-27 17:13 lfm2.5:8b, disconnected after 582 s (#10402)
    (seen(0, 5426), True),               # 10-27 16:43 lfm2.5:8b, first token 741 s
    (seen(3, 5725), True),               # 10-16 16:15 qwen3.5:4b, first token 140 s (the rule's one short wait)
    (seen(3, 1285), False),              # 10-25 08:45 lfm2.5:24b: GPU full, first token 147 s
    (seen(38, 1132), False),             # 10-27 03:43 lfm2.5:24b: healthy-slow
    (seen(38, 1196), False),             # lfm2.5:24b, an 84 057 tokens prompt: first token 730 s
    (seen(14, 578), False),              # 10-11 17:42 qwen3.5:4b: GPU full, 712 s
    (seen(100, 1000), False),
    (seen(None, 6673, loaded=False), False),  # 10-24 09:22: still loading
    (seen(0, None, total=None), False),  # no nvidia-smi: nothing to compare with (10-12)
])
def test_the_rule_on_the_real_cases(case, expected):
    assert wrong_placement(case) is expected


def test_failure_kinds():
    assert failure_kind(ModelTimeoutError("no answer in 900 s")) == TIMEOUT
    assert isinstance(ModelTimeoutError("x"), OllamaError)
    assert failure_kind(httpx.ReadTimeout("x")) == TIMEOUT
    assert failure_kind(httpx.RemoteProtocolError("Server disconnected without sending a response.")) == DISCONNECTED
    assert failure_kind(httpx.ConnectError("All connection attempts failed")) == DISCONNECTED
    assert failure_kind(BackendInterrupted("m", "llama-server error during the answer: peer closed")) == DISCONNECTED
    assert failure_kind(ModelStalled(CPU, "x")) == CPU
    assert failure_kind(OllamaError("XML syntax error")) == "" and failure_kind(ValueError("x")) == ""


class Failing(FakeOllama):
    """The first calls fail as `plan` says ("hang", or an exception); the next ones answer."""

    def __init__(self, plan):
        super().__init__()
        self.plan, self.models, self.unloaded = list(plan), [], []

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.models.append(model)
        step = self.plan.pop(0) if self.plan else None
        if step == "hang":
            self.requests.append({"options": dict(options)})
            await asyncio.sleep(30)
        if isinstance(step, tuple):                  # a stream that dies after some text
            yield {"message": {"content": step[0]}, "done": False}
            raise step[1]
        if isinstance(step, Exception):
            raise step
        async for chunk in super().chat_stream(model, messages, tools, think, options):
            yield chunk

    async def unload_model(self, model):
        self.unloaded.append(model)

    async def is_available(self):
        return True


def arm(h, monkeypatch, plan, stall=0.02, limit=0.0, diagnosis=None):
    fake = Failing(plan)
    h.services.ollama = fake
    h.services.memory_planner._ollama = fake
    h.fake = fake
    agent = h.services.settings.agent
    agent.first_token_warning_s, agent.first_token_stall_s, agent.first_token_limit_s = 0.01, stall, limit
    agent.trace = "always"
    monkeypatch.setattr(model_stall, "CHECK_EVERY_S", 0.02)

    async def diagnose(ollama, model, seconds, **kwargs):
        return diagnosis or seen(100, 1000)

    monkeypatch.setattr("engine.llm.residency.contention.diagnose", diagnose)
    return fake


def test_cpu_placement_is_aborted_and_the_model_reloaded(harness, monkeypatch):
    fake = arm(harness, monkeypatch, ["hang"], diagnosis=seen(0, 6701))
    started = time.monotonic()
    loop, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0))
    assert time.monotonic() - started < 5 and final.startswith("Done")
    assert fake.models == ["coder:30b", "coder:30b"] and fake.unloaded == ["coder:30b"]
    assert any("reloading it" in s for s in statuses(harness)) and loop._model_retried


def test_a_healthy_slow_model_is_never_aborted(harness, monkeypatch):
    fake = arm(harness, monkeypatch, [], diagnosis=seen(38, 1132))
    fake.first_chunk_delay = 0.15
    loop, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and len(fake.models) == 1 and not loop._model_retried


def test_a_turn_on_the_cpu_by_choice_is_never_aborted(harness, monkeypatch):
    fake = arm(harness, monkeypatch, [], diagnosis=seen(0, 6701))
    fake.first_chunk_delay = 0.15
    _, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0, options={"num_gpu": 0}))
    assert final.startswith("Done") and len(fake.models) == 1


def test_the_retried_call_is_not_aborted_again(harness, monkeypatch):
    """A CPU-only Ollama (10-27): the retry lands on the CPU too, and it answers, slowly."""
    fake = arm(harness, monkeypatch, ["hang"], diagnosis=seen(0, 6701))
    fake.first_chunk_delay = 0.15
    _, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and len(fake.models) == 2


def test_no_first_token_by_the_limit_goes_to_the_fast_model(harness, monkeypatch, caplog):
    fake = arm(harness, monkeypatch, ["hang"], stall=0, limit=0.05)
    fast = ModelInfo(name="fast:4b", capabilities=["tools"], context_length=8192)

    async def get(name):
        return fast if name == "fast:4b" else None

    monkeypatch.setattr(harness.services.models, "get", get)
    harness.services.settings.router.fast_model = "fast:4b"
    harness.services.router = SimpleNamespace(fast_model="fast:4b")
    loop, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and fake.models == ["coder:30b", "fast:4b"] and fake.unloaded == ["coder:30b"]
    assert loop._config.model.name == "fast:4b" and "no first token" in caplog.text
    assert any("trying once more on fast:4b" in s for s in statuses(harness))


def test_a_timeout_without_another_model_reloads_the_same(harness, monkeypatch):
    harness.services.settings.router.fast_model = harness.services.settings.ollama.default_model = "coder:30b"
    harness.services.router = SimpleNamespace(fast_model="coder:30b")
    fake = arm(harness, monkeypatch, [ModelTimeoutError("Ollama did not answer within 900 s")])
    _, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and fake.models == ["coder:30b"] * 2 and fake.unloaded == ["coder:30b"]


def test_a_disconnect_is_retried_once_and_only_once(harness, monkeypatch):
    drop = httpx.RemoteProtocolError("Server disconnected without sending a response.")
    fake = arm(harness, monkeypatch, [drop])
    _, final = asyncio.run(run_turn(harness, "Ciao", tool_steps=0))
    assert final.startswith("Done") and len(fake.models) == 2

    fake = arm(harness, monkeypatch, [drop, drop, drop])
    with pytest.raises(httpx.RemoteProtocolError):
        asyncio.run(run_turn(harness, "Ancora", tool_steps=0))
    assert len(fake.models) == 2


def test_after_a_read_only_tool_the_step_is_retried(harness, monkeypatch):
    fake = arm(harness, monkeypatch, [])
    real = fake.chat_stream

    async def second_fails(model, messages, tools=None, think=None, options=None):
        if len(fake.models) == 1:
            fake.plan.append(ModelTimeoutError("x"))
        async for chunk in real(model, messages, tools, think, options):
            yield chunk

    fake.chat_stream = second_fails
    harness.services.settings.router.fast_model = harness.services.settings.ollama.default_model = "coder:30b"
    harness.services.router = SimpleNamespace(fast_model="coder:30b")
    loop, final = asyncio.run(run_turn(harness, "Read a file.", tool_steps=1))
    assert final.startswith("Done") and loop._model_retried


def test_after_a_tool_with_side_effects_nothing_is_retried_nor_aborted(harness, monkeypatch):
    fake = arm(harness, monkeypatch, [], diagnosis=seen(0, 6701))
    tool = harness.services.tools.get("read_file")
    monkeypatch.setattr(type(tool), "read_only", False)
    real = fake.chat_stream

    async def second_fails(model, messages, tools=None, think=None, options=None):
        if len(fake.models) == 1:
            fake.plan.append(ModelTimeoutError("x"))
        async for chunk in real(model, messages, tools, think, options):
            yield chunk

    fake.chat_stream = second_fails
    with pytest.raises(ModelTimeoutError):
        asyncio.run(run_turn(harness, "Change a file.", tool_steps=1))
    assert len(fake.models) == 2 and fake.unloaded == []


def test_the_retry_conditions():
    tools = {"read_file": SimpleNamespace(read_only=True), "write_file": SimpleNamespace(read_only=False)}

    def loop(**kwargs):
        state = dict(_agent_setting=lambda name, default: True, _config=SimpleNamespace(stream_to_user=True),
                     _model_retried=False, modified_files=[], external_steps=0, _hidden_tools={}, _tools=tools,
                     tool_log=[])
        return SimpleNamespace(**{**state, **kwargs})

    assert model_stall.retry_allowed(loop(tool_log=[("read_file", True)]))
    assert not model_stall.retry_allowed(loop(tool_log=[("write_file", False)]))     # a failed call may have acted
    assert not model_stall.retry_allowed(loop(tool_log=[("gone_tool", True)]))       # unknown: assumed to act
    assert not model_stall.retry_allowed(loop(modified_files=["a.py"]))              # a coding turn after an edit
    assert not model_stall.retry_allowed(loop(external_steps=2))
    assert not model_stall.retry_allowed(loop(_model_retried=True))
    assert not model_stall.retry_allowed(loop(_config=SimpleNamespace(stream_to_user=False)))   # a sub-agent
    assert not model_stall.retry_allowed(loop(_agent_setting=lambda name, default: False))


def turn_of(h, text="Ciao, come stai oggi?", **kwargs):
    sent = []

    async def emit(event):
        sent.append(event)

    state = dict(user_text=text, final_text="", loop=None, model=SimpleNamespace(name="lfm2.5:8b"), run_status="",
                 run_detail="", run_error=None, services=h.services, conversation_id=h.conversation_id, emit=emit,
                 request=SimpleNamespace(language="en"))
    return SimpleNamespace(**{**state, **kwargs}), sent


def rows(h):
    return [m for m in h.services.conversations.list_messages(h.conversation_id) if m["role"] == "assistant"]


def test_the_900_s_timeout_leaves_a_message_in_the_chats_language(harness):
    turn, sent = turn_of(harness)
    asyncio.run(cleanup.failed(turn, ModelTimeoutError("Ollama did not answer within 900 s")))
    saved = rows(harness)
    assert len(saved) == 1 and saved[0]["model"] == "lfm2.5:8b"
    assert saved[0]["content"].startswith("Non ho potuto finire questa risposta: il modello non ha risposto in tempo.")
    assert "rimandalo quando vuoi" in saved[0]["content"]
    assert [e.type for e in sent] == ["message_start", "token", "message_end", "error"]


def test_the_message_says_the_retry_happened_and_names_the_cpu(harness):
    loop = SimpleNamespace(_model_retried=True, failed_segment=None, _config=SimpleNamespace(model=ModelInfo(name="b")))
    turn, _ = turn_of(harness, text="Tell me what you have seen today", loop=loop)
    asyncio.run(cleanup.failed(turn, ModelStalled(CPU, "m is 0% in GPU memory with 6701 MB free")))
    text = rows(harness)[0]["content"]
    assert text.startswith("I could not finish this answer, even after trying again: the model ended up on the CPU")
    assert "restarting Ollama" in text and rows(harness)[0]["model"] == "b"


def test_what_was_written_is_kept_and_its_segment_replaced(harness):
    """#9805: llama-server closed the connection mid-answer and nothing was saved."""
    loop = SimpleNamespace(_model_retried=False, failed_segment=("seg1", "La prima parte"),
                           _config=SimpleNamespace(model=ModelInfo(name="b")))
    turn, sent = turn_of(harness, loop=loop)
    asyncio.run(cleanup.failed(turn, BackendInterrupted("b", "llama-server error during the answer: peer closed")))
    text = rows(harness)[0]["content"]
    assert text.startswith("La prima parte\n\nNon ho potuto") and "connessione" in text
    assert sent[0].type == "message_withdrawn" and sent[0].data["id"] == "seg1"


def test_an_overflow_and_a_bug_leave_a_message_too(harness):
    turn, sent = turn_of(harness, text="What is the state of the project now?")
    asyncio.run(cleanup.failed(turn, ContextOverflowError("m", 90000, 65536)))
    asyncio.run(cleanup.failed(turn, ValueError("boom")))
    first, second = rows(harness)
    assert "too long for this model" in first["content"] and "an internal error" in second["content"]


@pytest.mark.parametrize("state", [dict(user_text=""), dict(final_text="The answer, already saved")])
def test_no_message_before_the_request_or_after_the_answer(harness, state):
    turn, sent = turn_of(harness, **state)
    asyncio.run(cleanup.failed(turn, ModelTimeoutError("x")))
    assert rows(harness) == [] and [e.type for e in sent] == ["error"]


def test_a_broken_store_still_sends_the_error(harness, monkeypatch):
    turn, sent = turn_of(harness)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(harness.services.conversations, "add_message", broken)
    asyncio.run(cleanup.failed(turn, ModelTimeoutError("x")))
    assert sent[-1].type == "error"


def test_the_language_of_the_chat():
    assert language_check.spoken("Ciao, come stai oggi? Dimmi cosa hai fatto", "en") == "it"
    assert language_check.spoken("What is the state of the work now", "it") == "en"
    assert language_check.spoken("rigenera", "it-IT") == "it"                       # too short: the interface's
    assert language_check.spoken("[Callback] the time has come for this", "de") == "de"
    assert failure_note.text(ValueError("x"), "", False).startswith("I could not finish")
