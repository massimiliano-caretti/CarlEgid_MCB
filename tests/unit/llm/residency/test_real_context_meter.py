"""
The context ring follows the model's own count on the context the loaded model really has (the owner, 2026-11-21):
the prompt the backend counted (prompt_eval_count) replaces the estimate once a call finishes, the window is /api/ps
context_length when the model is loaded, the measured fill is kept with the turn, and a chat opened after a restart
shows that fill instead of the estimate of its whole stored history on the configured num_ctx.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.runs import activity
from engine.agents.chat.context_ring import idle_context
from engine.core.stream_events import StreamEvent
from engine.llm.residency import warm_state
from engine.llm.residency.warm_state import WarmTracker, chat_state, loaded_window, measured_prompt
from tests.unit.llm.residency.test_memclock_warm_state import FakeOllama, record


def test_the_backends_count_replaces_the_estimate_unless_it_is_only_the_new_part():
    assert measured_prompt(26420, 21000) == 26420
    assert measured_prompt(900, 21000) == 21000          # a warm cache counted only the new tokens
    assert measured_prompt(0, 21000) == 21000 and measured_prompt(None, 0) == 0
    assert loaded_window({"context_length": 32768}, 40960) == 32768
    assert loaded_window({}, 40960) == 40960 and loaded_window(None, 0) == 0


def test_the_idle_ring_is_the_measured_fill_on_the_loaded_context():
    ollama = FakeOllama(running=[{"name": "qwen3.5:9b", "context_length": 32768, "expires_at": None}])
    call = record(ollama.warm, "qwen3.5:9b", "chat-meter", main=True, prompt=21000, window=40960)
    WarmTracker.finished(call, {"prompt_eval_count": 26420, "eval_count": 300})
    state = asyncio.run(chat_state(ollama, "chat-meter", "qwen3.5:9b"))
    assert state["context"] == {"used": 26720, "window": 32768}


def test_after_a_restart_the_last_measured_fill_is_shown():
    messages = [{"role": "user", "content": "x" * 400_000},
                {"role": "assistant", "content": "ok", "stats": {"turn": {"context": {"used": 26720, "window": 32768}}}},
                {"role": "user", "content": "e ora?"}]
    assert idle_context(messages, 120_000, 40960) == {"used": 26720, "window": 32768, "measured": True}
    assert idle_context(messages[:1], 120_000, 40960) == {"used": 120_000, "window": 40960}   # nothing measured
    assert idle_context([], 0, 40960) is None


def test_the_tracker_keeps_the_measured_fill_with_the_turn():
    asyncio.run(_tracker_turn())


async def _tracker_turn():
    sent = []
    tracker = activity.ActivityTracker(sent.append, heartbeat_s=60, min_gap_s=0)
    tracker.activate()
    tracker.observe(StreamEvent("context_usage", {"used": 21000, "window": 32768}))           # the estimate first
    tracker.observe(StreamEvent("context_usage", {"used": 26720, "window": 32768, "measured": True}))
    assert tracker.prompt_tokens == 21000 and tracker.measured_context == {"used": 26720, "window": 32768}
    tracker._finish()
    assert tracker.final["context"] == {"used": 26720, "window": 32768}


def test_the_loaded_context_comes_from_the_known_ps_answer_only():
    ollama = SimpleNamespace(_ps_cache=(0.0, [{"name": "qwen3.5:9b", "context_length": 32768}]))
    assert activity.loaded_context(ollama, "qwen3.5:9b") == 32768
    assert activity.loaded_context(ollama, "other") == 0
    assert activity.loaded_context(SimpleNamespace(), "qwen3.5:9b") == 0
    assert warm_state.loaded_window(None, 8192) == 8192
