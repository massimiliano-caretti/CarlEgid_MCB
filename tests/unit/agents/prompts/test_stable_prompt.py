"""
D85: the stable system prompt is a per-chat snapshot. A multi-turn chat replayed through the real ChatRunner, with
memories saved between the turns (as the memory extractor does) and a language change, sends a byte-identical
system message in every request; the changes reach the model in the turn note of the turn where they appear.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.prompts.prompt_snapshot import UPDATES_TITLE, PromptSnapshots, context_updates
from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, extends, offline, text_chunk


def chat_turn(runner, cid, text, language="en"):
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=text, model=MODEL,
                                                                language=language, verification="off"))))


def remember(services, name, description):
    asyncio.run(services.long_term_memory.save(f"{description}.", description, "user", name=name))


def replay(services, enabled=True):
    services.settings.agent.stable_prompt_per_chat = enabled
    recorder = RecordingModel([text_chunk("First answer."), text_chunk("Second answer."), text_chunk("Third answer.")])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    remember(services, "pet", "The user has a cat called Miso")
    cid = services.conversations.create_conversation()["id"]
    runner = ChatRunner(services)
    turns = []
    for text, language, memory in (("Tell me a fun fact about owls.", "en", ("city", "The user lives in Bologna")),
                                   ("And one about penguins, please.", "en", ("job", "The user is a physicist")),
                                   ("E una sui gufi delle nevi?", "it", None)):
        start = len(recorder.requests)
        events = chat_turn(runner, cid, text, language)
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        turns.append([r for r in recorder.requests[start:] if r["kind"] == "step"])
        if memory:
            remember(services, *memory)              # the extractor saves between the turns
    return turns


def user_texts(request):
    return "\n".join(str(m.get("content")) for m in request["messages"] if m["role"] == "user")


def test_system_prompt_is_byte_identical_across_turns_with_memory_updates(services):
    turns = replay(services)
    systems = {r["messages"][0]["content"] for turn in turns for r in turn}
    assert len(systems) == 1                                       # one system prompt for the whole chat
    system = systems.pop()
    assert "Miso" in system and "Bologna" not in system and "physicist" not in system
    # Every turn extends the previous one: the prefix cache of the backend is reusable across turns
    assert extends(turns[0][-1]["messages"], turns[1][0]["messages"])
    assert extends(turns[1][-1]["messages"], turns[2][0]["messages"])
    # The memory saved after turn 1 is visible from turn 2 (turn note), and stays visible later
    second, third = user_texts(turns[1][0]), user_texts(turns[2][0])
    assert UPDATES_TITLE in second and "city" in second and "Bologna" in second
    third_note = third.rsplit(UPDATES_TITLE, 1)[1]                 # the latest note alone is complete (cumulative)
    assert "Bologna" in third_note and "physicist" in third_note and "Italian" in third_note
    assert UPDATES_TITLE not in user_texts(turns[0][0])


def test_without_the_snapshot_the_system_prompt_changes(services):
    """The harness detects the problem D85 fixes: rebuilt every turn, the memory index changes the system prompt."""
    turns = replay(services, enabled=False)
    systems = [turn[0]["messages"][0]["content"] for turn in turns]
    assert len(set(systems)) == 3 and "Bologna" in systems[1]


# --------------------------------------------------------------------------- #
# PromptSnapshots unit rules
# --------------------------------------------------------------------------- #

def context(tmp_path, **fields):
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path, computer_access=False)
    return PromptContext(**{**base, **fields})


def test_structural_changes_take_a_new_snapshot(tmp_path):
    snapshots = PromptSnapshots()
    first = snapshots.resolve(("c", "m"), context(tmp_path, memory_index="- [user] a - A"), build_orchestrator_prompt)
    assert first.refreshed and first.updates == ""
    # Only a volatile input moved: kept, with a delta
    kept = snapshots.resolve(("c", "m"), context(tmp_path, memory_index="- [user] a - A\n- [user] b - B"),
                             build_orchestrator_prompt)
    assert not kept.refreshed and "- [user] b - B" in kept.updates
    assert build_orchestrator_prompt(kept.context).stable == snapshots.get(("c", "m")).stable
    # The mode changed (conversation -> coding): a new snapshot from the live values, no delta
    coding = snapshots.resolve(("c", "m"), context(tmp_path, coding_task=True, memory_index="- [user] b - B"),
                               build_orchestrator_prompt)
    assert coding.refreshed and coding.updates == "" and "- [user] b - B" in build_orchestrator_prompt(coding.context).stable


def test_project_notes_presence_is_never_a_delta(tmp_path):
    """I128 / D40b: CarlEgid.md reaches only the turns it reached before; a conversation turn never inherits it."""
    snapshots = PromptSnapshots()
    notes = "## Open code project\n### Project notes (CarlEgid.md) - follow them\nRun pytest"
    snapshots.resolve(("c", "m"), context(tmp_path, project_notes=notes), build_orchestrator_prompt, flags=(True,))
    conversation = snapshots.resolve(("c", "m"), context(tmp_path, project_notes=""), build_orchestrator_prompt,
                                     flags=(False,))
    assert conversation.refreshed and "Run pytest" not in build_orchestrator_prompt(conversation.context).full
    # Both turns with notes: a decision added to the knowledge goes in the delta
    snapshots.resolve(("c", "m"), context(tmp_path, project_notes=notes), build_orchestrator_prompt, flags=(True,))
    changed = snapshots.resolve(("c", "m"), context(tmp_path, project_notes=notes + "\n- Decision: use uv"),
                                build_orchestrator_prompt, flags=(True,))
    assert not changed.refreshed and "Decision: use uv" in changed.updates
    # A rule removed or rewritten: the notes are sent again exactly as they are (never "ignore that line")
    rewritten = snapshots.resolve(("c", "m"), context(tmp_path, project_notes=notes.replace("Run pytest", "Run tox")),
                                  build_orchestrator_prompt, flags=(True,))
    assert rewritten.refreshed and "Run tox" in build_orchestrator_prompt(rewritten.context).stable
    assert "Run pytest" not in build_orchestrator_prompt(rewritten.context).stable


def test_compaction_or_a_large_delta_folds_the_changes_back(tmp_path):
    snapshots = PromptSnapshots()
    snapshots.resolve(("c", "m"), context(tmp_path), build_orchestrator_prompt, note_frontier=0)
    with_memory = context(tmp_path, memory_index="- [user] b - B")
    assert not snapshots.resolve(("c", "m"), with_memory, build_orchestrator_prompt, note_frontier=0).refreshed
    # Old turn notes dropped by a compaction: the delta is folded into a new snapshot
    folded = snapshots.resolve(("c", "m"), with_memory, build_orchestrator_prompt, note_frontier=7)
    assert folded.refreshed and folded.updates == ""
    big = context(tmp_path, memory_index="\n".join(f"- [user] m{i} - {'x' * 80}" for i in range(40)))
    assert snapshots.resolve(("c", "m"), big, build_orchestrator_prompt, note_frontier=7).refreshed
    # Preview (commit=False) never stores anything
    preview = PromptSnapshots()
    preview.resolve(("p", "m"), context(tmp_path), build_orchestrator_prompt, commit=False)
    assert preview.get(("p", "m")) is None


def test_language_delta(tmp_path):
    frozen = context(tmp_path, reply_language="en")
    live = context(tmp_path, reply_language="it")
    assert "by default Italian" in context_updates(frozen, live)
    assert context_updates(frozen, frozen) == ""
