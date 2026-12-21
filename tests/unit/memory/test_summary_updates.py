"""
PERF-1b: the updates after a turn run one at a time per chat (engine/memory/summary_updates.py), and the summary
prepared for the next cut can be predicted as the next turn start cuts (memory.next_cut_with_request, off).
The golden long chat of the serial updates is in test_summary_reuse.py.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.chat.post_turn import next_request
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder
from engine.memory.summary_updates import SummaryUpdates


def test_one_update_per_chat_at_a_time_in_the_order_asked():
    updates = SummaryUpdates()
    log, running = [], {"a": 0, "b": 0}

    def job(chat, name):
        async def run():
            running[chat] += 1
            log.append((name, "start", dict(running)))
            await asyncio.sleep(0.01)
            running[chat] -= 1
        return run

    async def go():
        return await asyncio.gather(updates.run("a", "m", job("a", "a1")), updates.run("b", "m", job("b", "b1")),
                                    updates.run("a", "other", job("a", "a2")))

    assert asyncio.run(go()) == [True, True, True]          # another model of the chat: never superseded, it waits
    assert [entry[0] for entry in log] == ["a1", "b1", "a2"]
    assert log[1][2] == {"a": 1, "b": 1}                     # two chats side by side
    assert all(state["a"] <= 1 for _, _, state in log)
    assert updates.waited == 1 and updates.superseded == 0 and not updates.running("a") and not updates._latest


def test_a_waiting_request_gives_way_to_a_newer_one_never_a_running_one():
    updates = SummaryUpdates()
    ran = []
    release = None

    def job(name):
        async def run():
            ran.append(name)
            if name == "first":
                await release.wait()
        return run

    async def go():
        nonlocal release
        release = asyncio.Event()
        first = asyncio.ensure_future(updates.run("c", "m", job("first")))
        await asyncio.sleep(0)                                # running
        second = asyncio.ensure_future(updates.run("c", "m", job("second")))
        third = asyncio.ensure_future(updates.run("c", "m", job("third")))
        await asyncio.sleep(0)
        assert updates.running("c")
        release.set()
        return await first, await second, await third

    assert asyncio.run(go()) == (True, False, True)
    assert ran == ["first", "third"] and updates.superseded == 1 and not updates.running("c")


def test_a_failed_update_lets_the_next_one_run():
    updates = SummaryUpdates()
    ran = []

    async def fails():
        raise RuntimeError("the model went away")

    async def works():
        ran.append("works")

    async def go():
        first = asyncio.ensure_future(updates.run("c", "m", fails))
        second = asyncio.ensure_future(updates.run("c", "m", works))
        with pytest.raises(RuntimeError):
            await first
        return await second

    assert asyncio.run(go()) is True and ran == ["works"] and not updates.running("c")


def test_each_event_loop_gets_its_own_lock():
    updates = SummaryUpdates()

    async def nothing():
        await asyncio.sleep(0)

    for _ in range(2):                                       # tests and the engine's restarts run several loops
        assert asyncio.run(updates.run("c", "m", nothing)) is True


def test_the_short_term_memory_runs_the_updates_through_one_queue():
    from engine.memory.short_term_memory import ShortTermMemory

    memory = ShortTermMemory(None, None, "m")
    order = []

    def job(name):
        async def run():
            order.append(name)
            await asyncio.sleep(0)
        return run

    async def go():
        return await asyncio.gather(*(memory.serial_update("c", "m", job(name)) for name in ("a", "b", "c")))

    assert asyncio.run(go()) == [True, False, True] and order == ["a", "c"]


# --------------------------------------------------------------------------- #
# memory.next_cut_with_request: the prediction of the next cut
# --------------------------------------------------------------------------- #

MODEL = ModelInfo(name="m", capabilities=["tools"], context_length=32768)
NOTE = "## Time orientation\n- Now: Monday 21 December 2026, 10:00\n" + "a note line of the turn " * 90
BUDGET = 3000


def chat(turns: int, noted: bool = True) -> list[dict]:
    """Questions and long answers (the long chat of the offline harness, in small); every question but the last turn's
    has its turn note (`noted`: that one too, as after its answer)."""
    history = []
    for turn in range(turns):
        note = {"turn_note": NOTE} if noted or turn < turns - 1 else {}
        history.append({"seq": 2 * turn + 1, "role": "user", "content": f"question {turn}", "id": f"u{turn}", **note})
        history.append({"seq": 2 * turn + 2, "role": "assistant", "content": f"answer {turn} " + "words " * 120})
    return history


async def predictions(stand_in: bool) -> tuple[list[int], list[int]]:
    """(the cut of each turn start, the cut predicted after each answer for the next turn start), turn after turn on
    one chat as the chat runner does it (the prediction on a copy of the window, post_turn._fold_and_prepare)."""
    import copy

    builder = ContextBuilder(16384, cold_after_s=0.0)          # ollama.latest_note_only, shipped on
    starts, predicted = [], []
    for turns in range(1, 30):
        # the turn start: its request is in, its note is not saved yet
        split = await builder.convert_and_split(chat(turns, noted=False)[:-1], MODEL, BUDGET, state_key="c",
                                                turn_start=True)
        starts.append(split.dropped_stored[-1]["seq"] if split.dropped_stored else 0)
        history = chat(turns)                                  # after the answer
        preview = builder.window_state("c#next-turn", MODEL.name)
        preview.__dict__.update(copy.deepcopy(builder.window_state("c", MODEL.name).__dict__))
        ahead = [*history, next_request(history)] if stand_in else history
        split = await builder.convert_and_split(ahead, MODEL, BUDGET, state_key="c#next-turn", turn_start=True)
        predicted.append(split.dropped_stored[-1]["seq"] if split.dropped_stored else 0)
    return starts, predicted


def test_the_stand_in_request_predicts_the_cut_the_next_turn_start_makes():
    """ollama.latest_note_only (shipped on): the turn start drops the past turn's note, which the prediction without a
    next request kept (~600 tokens here): it cut past the real cut and the prepared summary was thrown away
    (memory.next_cut_with_request off). With the stand-in, the same cut whenever the budget is the same."""
    starts, old = asyncio.run(predictions(False))
    starts_again, new = asyncio.run(predictions(True))
    assert starts == starts_again and len(set(starts)) > 3          # the cut moved several times
    assert new[:-1] == starts[1:]
    misses = [(guess, real) for guess, real in zip(old[:-1], starts[1:]) if guess != real]
    assert misses and all(guess > real for guess, real in misses)    # past the real cut: never adopted


def test_the_stand_in_is_past_the_cut_and_never_stored():
    history = chat(3)
    request = next_request(history)
    assert request["seq"] == history[-1]["seq"] + 1 and request["role"] == "user" and not request["content"]
    assert "turn_note" not in request and next_request([])["seq"] == 1
