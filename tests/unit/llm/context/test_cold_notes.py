"""
ollama.cold_drops_past_notes (window.drop_cold_notes; the owner, 2026-10-27): every request of the main chat carried
a past turn's full note, with its old "Now:", her old state and memories since deleted. A turn that starts after the
keep_alive since the chat's last request (the model was unloaded and re-reads the whole prompt anyway: 21k tokens and
~12 min to the first word at each of the day's turns) drops the past turns' notes at no cost. Warm turns plan exactly
as before; off = as before.
"""

from __future__ import annotations

import asyncio

from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder, builder as builder_module

MODEL = ModelInfo(name="m", capabilities=["tools"], context_length=32768)
KEEP_ALIVE = 1800.0
OLD = "## Time orientation\n- Now: Tuesday 27 October 2026, 10:21\n## My own state right now\n- I feel sleepy."


def _history(turns: int) -> list[dict]:
    history, seq = [], 0
    for turn in range(turns):
        seq += 1
        history.append({"seq": seq, "role": "user", "content": f"question {turn}", "turn_note": f"{OLD} (turn {turn})"})
        seq += 1
        history.append({"seq": seq, "role": "assistant", "content": f"answer {turn}"})
    return history


def _requests(cold_after_s, gaps: list[float], monkeypatch) -> list[list[dict]]:
    """One build at the start of each turn, `gaps[i]` seconds after the previous one."""
    clock = [1000.0]
    monkeypatch.setattr(builder_module.time, "monotonic", lambda: clock[0])
    builder = ContextBuilder(16384, cold_after_s=cold_after_s)
    requests = []
    for turn, gap in enumerate(gaps, start=1):
        clock[0] += gap
        split = asyncio.run(builder.convert_and_split(_history(turn), MODEL, 20000, state_key="c1", turn_start=True))
        requests.append(split.kept)
    return requests


def _noted(request: list[dict]) -> list[str]:
    return [m["content"] for m in request if m["role"] == "user" and "Now:" in m["content"]]


def test_a_cold_turn_keeps_only_the_latest_note(monkeypatch):
    requests = _requests(KEEP_ALIVE, [0, 60, 2 * KEEP_ALIVE], monkeypatch)
    assert len(_noted(requests[1])) == 2                            # warm: the past note stays (prefix kept)
    last = _noted(requests[2])
    assert len(last) == 1 and last[0].startswith("question 2")      # cold: only this turn's note
    assert [m["content"] for m in requests[2] if m["role"] == "user"][:2] == ["question 0", "question 1"]


def test_warm_turns_and_off_plan_exactly_as_before(monkeypatch):
    gaps = [0, 60, 120, 30]
    assert _requests(KEEP_ALIVE, gaps, monkeypatch) == _requests(None, gaps, monkeypatch)
    assert _requests(None, [0, 60, 2 * KEEP_ALIVE], monkeypatch)[2] == _requests(None, [0, 60, 60], monkeypatch)[2]


def test_after_a_cold_drop_the_next_warm_turn_extends_the_prefix(monkeypatch):
    requests = _requests(KEEP_ALIVE, [0, 2 * KEEP_ALIVE, 60], monkeypatch)
    cold, warm = requests[1], requests[2]
    assert warm[:len(cold)] == cold                                  # nothing before the end changed


def test_latest_note_only_keeps_the_note_of_now_at_every_turn(monkeypatch):
    """ollama.latest_note_only (2026-11-05): 12 past notes were 54% of her prompt; every turn keeps only its own."""
    from types import SimpleNamespace

    from engine.app.container import _cold_notes_after

    requests = _requests(0.0, [0, 1, 1, 1], monkeypatch)
    for turn, request in enumerate(requests[1:], start=2):
        noted = _noted(request)
        assert len(noted) == 1 and noted[0].startswith(f"question {turn - 1}")
    settings = SimpleNamespace(ollama=SimpleNamespace(latest_note_only=True, cold_drops_past_notes=False))
    assert _cold_notes_after(settings) == 0.0
    settings.ollama.latest_note_only = False
    assert _cold_notes_after(settings) is None
