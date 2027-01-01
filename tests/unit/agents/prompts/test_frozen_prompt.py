"""
The prompt moves only at a deliberate cut: a rewritten summary waits for the cut, a changed list of models and the
complex-task judgement never touch msg0, and a restart of the engine is not a cut (prompt_state.py).
"""

from __future__ import annotations

from dataclasses import replace

from engine.agents.chat.runner import ChatRunner
from engine.agents.prompts.prompt_snapshot import PromptSnapshots
from engine.agents.prompts.prompt_state import PromptStateStore, forget
from engine.agents.prompts.prompts import COMPLEX_TASK_MODE, PromptContext, build_orchestrator_prompt as build
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder.window import WindowState
from tests.unit.agents.prompts.test_stable_prompt import chat_turn, remember
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, extends, offline, text_chunk

KEY = ("chat", "m")


def context(tmp_path, **fields):
    defaults = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path,
                    computer_access=False, memory_index="- [user] a - b", conversation_summary="old summary",
                    available_models=["m", "n"])
    return PromptContext(**{**defaults, **fields})


def stable_of(snapshots, live, **kwargs):
    resolved = snapshots.resolve(KEY, live, build, **kwargs)
    return build(resolved.context).stable, resolved


def test_a_rewritten_summary_waits_for_the_cut(tmp_path):
    snapshots = PromptSnapshots()
    first, _ = stable_of(snapshots, context(tmp_path), window_cut=5)
    rewritten = context(tmp_path, conversation_summary="new summary")
    assert stable_of(snapshots, rewritten, window_cut=5)[0] == first
    cut, resolved = stable_of(snapshots, rewritten, window_cut=9)
    assert resolved.refreshed and "new summary" in cut


def test_a_cut_without_a_new_summary_keeps_the_prompt_and_counts_as_seen(tmp_path):
    snapshots = PromptSnapshots()
    first, _ = stable_of(snapshots, context(tmp_path), window_cut=5)
    assert stable_of(snapshots, context(tmp_path), window_cut=9)[0] == first
    assert stable_of(snapshots, context(tmp_path, conversation_summary="later"), window_cut=9)[0] == first


def test_a_summary_gone_is_adopted_at_once(tmp_path):
    snapshots = PromptSnapshots()
    stable_of(snapshots, context(tmp_path), window_cut=5)
    assert "old summary" not in stable_of(snapshots, context(tmp_path, conversation_summary=""), window_cut=5)[0]


def test_memory_and_models_go_in_the_note_not_in_msg0(tmp_path):
    snapshots = PromptSnapshots()
    first, _ = stable_of(snapshots, context(tmp_path))
    live = context(tmp_path, memory_index="- [user] a - b\n- [user] c - d", available_models=["m", "n", "o"])
    stable, resolved = stable_of(snapshots, live)
    assert stable == first and "- [user] c - d" in resolved.updates and "m, n, o" in resolved.updates


def test_the_complex_task_section_lives_in_the_note(tmp_path):
    plain, active = build(context(tmp_path)), build(context(tmp_path, complex_task=True))
    assert plain.stable == active.stable
    assert COMPLEX_TASK_MODE in active.dynamic and COMPLEX_TASK_MODE not in plain.dynamic
    old = build(context(tmp_path, complex_task=True, complex_in_note=False))    # stable_prompt_per_chat off
    assert COMPLEX_TASK_MODE in old.stable and COMPLEX_TASK_MODE not in old.dynamic


def test_the_snapshot_survives_a_restart(tmp_path):
    store = PromptStateStore(tmp_path)
    first, _ = stable_of(PromptSnapshots(store=store), context(tmp_path), flags=(True,), window_cut=5)
    live = context(tmp_path, memory_index="- [user] z - y", conversation_summary="rewritten")
    stable, resolved = stable_of(PromptSnapshots(store=store), live, flags=(True,), window_cut=5)
    assert stable == first and not resolved.refreshed and "z - y" in resolved.updates


def test_the_window_survives_a_restart_and_a_deleted_chat_leaves_nothing(tmp_path):
    store = PromptStateStore(tmp_path)
    state = WindowState(cut_seq=7, note_frontier=4, initialized=True, task_state="done so far", last_request_at=9.0,
                        superseded={3, 5}, session_index="- 2 older blocks")
    store.save_window("chat", "m", state)
    assert store.load_window("chat", "m") == replace(state, last_request_at=0.0)
    forget(tmp_path, "chat")
    assert store.load_window("chat", "m") is None and store.load_snapshot(KEY) is None


def test_a_broken_file_is_a_new_chat(tmp_path):
    store = PromptStateStore(tmp_path)
    store.save_window("chat", "m", WindowState())
    next(tmp_path.rglob("*.window.json")).write_text("{", encoding="utf-8")
    assert store.load_window("chat", "m") is None


def chat(services, answers=4):
    recorder = RecordingModel([text_chunk(f"Answer {n}.") for n in range(answers)])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    return recorder, services.conversations.create_conversation()["id"]


def steps(recorder, start=0):
    return [r for r in recorder.requests[start:] if r["kind"] == "step"]


def test_a_restart_leaves_the_prompt_and_the_history_as_they_were(services):
    recorder, cid = chat(services)
    remember(services, "pet", "The user has a cat called Miso")
    chat_turn(ChatRunner(services), cid, "Tell me a fun fact about owls.")
    last = steps(recorder)[-1]["messages"]
    remember(services, "city", "The user lives in Bologna")             # saved after the turn, as the extractor does
    services.context_builder._windows.clear()                         # a new process: nothing left in memory
    start = len(recorder.requests)
    chat_turn(ChatRunner(services), cid, "And one about penguins, please.")
    request = steps(recorder, start)[0]["messages"]
    assert extends(last, request) and "Bologna" not in request[0]["content"] and "Bologna" in request[-1]["content"]


def test_the_calendar_line_is_written_once_per_day_per_chat(services):
    recorder, cid = chat(services)
    runner = ChatRunner(services)
    calendar = []
    for text in ("Tell me a fun fact about owls.", "And one about penguins, please.", "One about snowy owls?"):
        start = len(recorder.requests)
        chat_turn(runner, cid, text)
        request = steps(recorder, start)[0]["messages"]
        calendar.append(sum("- Calendar" in str(m.get("content")) for m in request))
    assert calendar == [1, 1, 1]                                      # the first note's line stays in the window
    notes = [str(m.get("content")) for m in steps(recorder)[-1]["messages"] if m["role"] == "user"]
    assert "- Now:" in notes[-1] and "- Calendar" not in notes[-1] and "- Calendar" in notes[0]


def test_a_dropped_note_brings_the_calendar_line_back(services):
    recorder, cid = chat(services)
    runner = ChatRunner(services)
    chat_turn(runner, cid, "Tell me a fun fact about owls.")
    state = services.context_builder.window_state(cid, MODEL)
    state.note_frontier = max(m["seq"] for m in services.conversations.list_messages(cid))   # as a compaction does
    start = len(recorder.requests)
    chat_turn(runner, cid, "And one about penguins, please.")
    assert "- Calendar" in str(steps(recorder, start)[0]["messages"][-1]["content"])


def test_a_window_with_expired_notes_survives_the_save(tmp_path):
    """agent.step_note_expiry keeps sets in WindowState: a set in the JSON ended the turn before its "done" event."""
    from engine.agents.prompts.prompt_state import PromptStateStore
    from engine.llm.context.context_builder.window import WindowState

    store = PromptStateStore(tmp_path)
    store.save_window("chat", "model", WindowState(superseded={3}, expired_notes={5, 7}, newly_expired={7}))
    loaded = store.load_window("chat", "model")
    assert (loaded.superseded, loaded.expired_notes, loaded.newly_expired) == ({3}, {5, 7}, {7})
