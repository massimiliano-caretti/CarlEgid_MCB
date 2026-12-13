"""
Text SEARCH/REPLACE edit blocks as an edit channel (engine/agents/loop/edit_blocks.py, tool_call_repair.parse_edit_blocks,
agent.text_edit_blocks):

  - a fenced ```edit path block with <<<<<<< SEARCH / ======= / >>>>>>> REPLACE pairs becomes an edit_file call, several
    pairs for one file a multi_edit call (edit_file calls when multi_edit is not offered); malformed blocks are ignored;
  - auto = size class small or a measured edit_file failure share >= HIGH_FAILURE; the edit format's sticky note gets
    the one sentence that shows the form; off = recogniser disabled and note unchanged;
  - through the real ChatRunner: a small model writing an edit block as text edits the file through the normal edit_file
    path (read-before-edit, permissions, diff, EditStats) with the telemetry outcome text_format / edit_block; off: the
    text is an ordinary answer and nothing is written.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop.tool_call_repair import TEXT_EDIT_BLOCK, parse_edit_blocks
from engine.agents.tool_choice import tool_telemetry as tt
from engine.coding.assist.edit_format import (
    BLOCK_NOTE, EDIT_BLOCK_NOTE, EDIT_BLOCK_NOTE_ALONE, SMALL_FILE_LINES, EditStats, choose_format,
    text_edit_blocks_wanted,
)
from engine.coding.assist.model_profile import profile_of
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.agents.loop.test_tools_turns import MODEL, assert_clean, drain, make_project, offline_runner, tool_call

BOTH = {"edit_file", "multi_edit", "read_file"}
ONE_BLOCK = ("I will fix parse.\n\n```edit pkg/lib.py\n<<<<<<< SEARCH\ndef parse(text):\n    return text\n=======\n"
             "def parse(text):\n    return text.strip()\n>>>>>>> REPLACE\n```\n\nThen the tests.")


# --------------------------------------------------------------------------- #
# The parser
# --------------------------------------------------------------------------- #

def test_one_block_is_one_edit_file_call_and_the_text_keeps_the_narration():
    calls, cleaned = parse_edit_blocks(ONE_BLOCK, BOTH)
    assert calls == [{"name": "edit_file", "arguments": {"path": "pkg/lib.py", "old_text": "def parse(text):\n    return text",
                                                         "new_text": "def parse(text):\n    return text.strip()"}}]
    assert cleaned == "I will fix parse.\n\n\nThen the tests."


def test_several_pairs_make_a_multi_edit_or_several_edit_file_calls():
    text = ("```edit a.py\n<<<<<<< SEARCH\nimport os\n=======\nimport os, sys\n>>>>>>> REPLACE\n"
            "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n```\n"
            "```edit b.py\n<<<<<<< SEARCH\ny = 1\n=======\ny = 2\n>>>>>>> REPLACE\n```\n"
            "```edit a.py\n<<<<<<< SEARCH\nz = 1\n=======\n>>>>>>> REPLACE\n```\n")
    calls, cleaned = parse_edit_blocks(text, BOTH)
    assert [call["name"] for call in calls] == ["multi_edit", "edit_file"] and cleaned == ""
    assert calls[0]["arguments"]["path"] == "a.py"
    assert [(e["old_text"], e["new_text"]) for e in calls[0]["arguments"]["edits"]] == \
        [("import os", "import os, sys"), ("x = 1", "x = 2"), ("z = 1\n", "")]      # a deletion takes its line break
    assert calls[1]["arguments"] == {"path": "b.py", "old_text": "y = 1", "new_text": "y = 2"}
    # Without multi_edit among the tools: one edit_file call per pair, in order
    calls, _ = parse_edit_blocks(text, {"edit_file"})
    assert [(c["name"], c["arguments"]["path"]) for c in calls] == [("edit_file", "a.py")] * 3 + [("edit_file", "b.py")]
    # Without edit_file nothing is recognised and the text is untouched
    assert parse_edit_blocks(text, {"read_file", "multi_edit"}) == ([], text)


def test_malformed_blocks_are_ignored_and_left_in_the_text():
    no_divider = "```edit a.py\n<<<<<<< SEARCH\nx = 1\nx = 2\n>>>>>>> REPLACE\n```\n"
    no_replace = "```edit a.py\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n```\n"
    unclosed = "```edit a.py\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n"
    no_path = "```edit\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n```\n"
    out_of_order = "```edit a.py\n=======\nx = 1\n<<<<<<< SEARCH\nx = 2\n>>>>>>> REPLACE\n```\n"
    empty = "```edit a.py\n```\n"
    for text in (no_divider, no_replace, unclosed, no_path, out_of_order, empty):
        assert parse_edit_blocks(text, BOTH) == ([], text), text
    # A malformed block next to a good one: only the good one becomes a call, the other stays as text
    calls, cleaned = parse_edit_blocks(no_divider + ONE_BLOCK, BOTH)
    assert len(calls) == 1 and calls[0]["arguments"]["path"] == "pkg/lib.py" and no_divider.strip() in cleaned
    # Plain prose and ordinary code fences are not edits
    assert parse_edit_blocks("Use ```python\nx = 1\n``` here", BOTH) == ([], "Use ```python\nx = 1\n``` here")
    assert parse_edit_blocks("", BOTH) == ([], "") and parse_edit_blocks(None, BOTH) == ([], None)


def test_marker_tolerance_nested_fences_and_quoted_paths():
    text = ("```edit  \"docs/guide.md\"\n<<<<<<<< SEARCH\n```python\nold()\n```\n========\n```python\nnew()\n```\n"
            ">>>>>>>> REPLACE\n```\n")
    calls, cleaned = parse_edit_blocks(text, BOTH)
    assert calls == [{"name": "edit_file", "arguments": {"path": "docs/guide.md", "old_text": "```python\nold()\n```",
                                                         "new_text": "```python\nnew()\n```"}}] and cleaned == ""
    # Indented markers (a model writing inside a list) and five-character markers
    text = "  ```edit a.py\n  <<<<< SEARCH\n  x = 1\n  =====\n  x = 2\n  >>>>> REPLACE\n  ```\n"
    calls, _ = parse_edit_blocks(text, BOTH)
    assert calls[0]["arguments"] == {"path": "a.py", "old_text": "  x = 1", "new_text": "  x = 2"}


# --------------------------------------------------------------------------- #
# The setting and the note
# --------------------------------------------------------------------------- #

def test_auto_covers_small_models_and_measured_weak_ones(tmp_path):
    small = profile_of(ModelInfo("small:4b", parameter_size="4B"))
    medium = profile_of(ModelInfo("mid:30b", parameter_size="30B"))
    stats = EditStats(tmp_path / "edit_stats.json")
    assert text_edit_blocks_wanted(small, stats) is True and text_edit_blocks_wanted(medium, stats) is False
    for ok in (False,) * 5 + (True,) * 3:                       # 62% failed over 8 samples: weak at edit_file
        stats.record("mid:30b", "edit_file", ok)
    assert text_edit_blocks_wanted(medium, stats) is True
    for _ in range(12):
        stats.record("mid:30b", "edit_file", True)             # 25%: trusted again
    assert text_edit_blocks_wanted(medium, stats) is False
    assert text_edit_blocks_wanted(small, stats, {"text_edit_blocks": "off"}) is False
    assert text_edit_blocks_wanted(medium, stats, {"text_edit_blocks": "on"}) is True
    assert text_edit_blocks_wanted(small, stats, {"text_edit_blocks": False}) is False       # YAML bare off
    assert text_edit_blocks_wanted(medium, None, {"text_edit_blocks": True}) is True


def test_the_edit_note_shows_the_form_only_for_covered_models(tmp_path):
    small = profile_of(ModelInfo("small:4b", parameter_size="4B"))
    medium = profile_of(ModelInfo("mid:30b", parameter_size="30B"))
    big = profile_of(ModelInfo("big:70b", parameter_size="70B"))
    stats = EditStats(tmp_path / "edit_stats.json")
    assert choose_format(small, stats).note == BLOCK_NOTE.format(lines=SMALL_FILE_LINES) + " " + EDIT_BLOCK_NOTE
    assert choose_format(small, stats, {"text_edit_blocks": "off"}).note == BLOCK_NOTE.format(lines=SMALL_FILE_LINES)
    assert choose_format(big, stats).note == "" and choose_format(medium, stats).note == ""
    # A medium model weak at edit_file but worse at whole-block edits keeps the diff format: the sentence alone
    for _ in range(8):
        stats.record("mid:30b", "edit_file", False)
        stats.record("mid:30b", "write_file", False)
    chosen = choose_format(medium, stats)
    assert chosen.name == "diff" and chosen.note == EDIT_BLOCK_NOTE_ALONE
    assert choose_format(big, stats, {"text_edit_blocks": "on"}).note == EDIT_BLOCK_NOTE_ALONE


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def chat_turns(services, project, scripts_1, scripts_2):
    """Two coding turns of one chat with edit_file / multi_edit offered; returns the events and requests of each."""
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)

    async def select(*args, **kwargs):
        return [services.tools.get(n) for n in ("read_file", "edit_file", "multi_edit", "write_file", "run_tests")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        fake.scripts = list(scripts_1)
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                               message="Fix the bug in pkg/lib.py: parse must strip the text.",
                                                               model=MODEL, language="en", verification="off")))
        turn_1 = list(fake.requests)
        fake.scripts = list(scripts_2)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                message="Now make parse handle None too.",
                                                                model=MODEL, language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, turn_1, fake.requests[len(turn_1):]

    return asyncio.run(scenario())


def note_count(requests) -> int:
    return sum(EDIT_BLOCK_NOTE in str(m.get("content")) for r in requests for m in r["messages"])


def test_small_model_edit_block_edits_the_file_through_edit_file(services, tmp_path):
    tt.forget_stores()
    project = make_project(tmp_path)
    steps = [tool_call("read_file", path="pkg/lib.py"), {"message": {"content": ONE_BLOCK}, "done": True},
             {"message": {"content": "Done: parse strips the text."}, "done": True}]
    first, second, turn_1, turn_2 = chat_turns(services, project, steps, [{"message": {"content": "Nothing else."}, "done": True}])
    assert_clean(first) and assert_clean(second)
    assert (project / "pkg" / "lib.py").read_text() == "def parse(text):\n    return text.strip()\n"
    results = [m["content"] for m in turn_1[-1]["messages"] if m["role"] == "tool"]
    assert any(text.startswith("File edited: pkg/lib.py") for text in results), results
    edit_step = next(m for m in turn_1[-1]["messages"] if m["role"] == "assistant"
                     and any(c["function"]["name"] == "edit_file" for c in m.get("tool_calls") or []))
    assert "I will fix parse." in str(edit_step["content"]) and "<<<<<<< SEARCH" not in str(edit_step["content"])
    assert edit_step["tool_calls"][0]["function"]["arguments"]["new_text"] == "def parse(text):\n    return text.strip()"
    # Telemetry: the call came from the text, format edit_block
    entries = [e for e in tt.store_for(services).all_entries() if e["model"] == MODEL]
    assert entries and entries[0]["formats"] == {TEXT_EDIT_BLOCK: 1} and entries[0]["outcomes"]["text_format"] == 1
    # The sticky edit note of this small model shows the form once, in the first coding turn of the chat
    assert note_count([turn_1[0]]) == 1
    second_turn_messages = turn_2[0]["messages"][len(turn_1[-1]["messages"]):]
    assert not any(EDIT_BLOCK_NOTE in str(m.get("content")) for m in second_turn_messages)


def test_off_the_block_is_an_ordinary_answer_and_nothing_is_written(services, tmp_path):
    services.settings.agent.text_edit_blocks = "off"
    project = make_project(tmp_path)
    # The block written as text changes no file: the final gate's no-change note comes once, the model answers again
    steps = [tool_call("read_file", path="pkg/lib.py"), {"message": {"content": ONE_BLOCK}, "done": True},
             {"message": {"content": ONE_BLOCK}, "done": True}]
    first, second, turn_1, turn_2 = chat_turns(services, project, steps, [{"message": {"content": "ok"}, "done": True}])
    assert_clean(first) and assert_clean(second)
    assert (project / "pkg" / "lib.py").read_text() == "def parse(text):\n    return text\n"
    assert not any("File edited" in str(m.get("content")) for r in turn_1 + turn_2 for m in r["messages"])
    assert note_count(turn_1 + turn_2) == 0
    final = [e for e in first if e["type"] == "message_end"]
    assert final and "<<<<<<< SEARCH" in str(final[-1]["message"])              # the block stays in the model's answer
