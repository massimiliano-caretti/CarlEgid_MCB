"""
One chat message per line (UNS-16's JSONL chat export, engine/formats/chat_export/jsonl.py) imported as training
examples (dataset_import/message_lines.py): the lines of one conversation become one chat example, the hidden earlier
versions are left out, other records pass through unchanged, and an exported chat imports with no mapping.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.science.mlresearch.dataset_import import import_dataset
from engine.domains.science.mlresearch.dataset_import.message_lines import grouped, is_message_line
from engine.formats.chat_export import chat_lines
from engine.storage.conversation_timeline import build


def _line(conversation: str, role: str, content: str, hidden: bool = False, **extra) -> dict:
    return {"role": role, "content": content, **extra,
            "meta": {"conversation_id": conversation, **({"hidden": True} if hidden else {})}}


def test_lines_of_one_conversation_become_one_chat_and_hidden_ones_are_left_out():
    records = [_line("a", "user", "q1"), _line("a", "assistant", "old", hidden=True), _line("a", "assistant", "r1"),
               _line("b", "user", "q2"), _line("b", "assistant", "r2"), {"text": "a text row"}]
    assert list(grouped(iter(records))) == [
        {"messages": [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "r1"}]},
        {"messages": [{"role": "user", "content": "q2"}, {"role": "assistant", "content": "r2"}]},
        {"text": "a text row"},
    ]


def test_other_records_are_never_taken_for_message_lines():
    assert not is_message_line({"role": "user", "text": "x"})                     # no content: a text record
    assert not is_message_line({"messages": [], "role": "user", "content": "x"})
    assert not is_message_line({"role": "narrator", "content": "x"})
    rows = [{"instruction": "a", "output": "b"}, {"prompt": "p", "response": "r"}]
    assert list(grouped(iter(rows))) == rows


def _exported_chat() -> str:
    chat = {"id": "c" * 32, "title": "Chat", "interlocutor": {"id": "person:p", "label": "Ada.Byron"},
            "user_label": "owner"}

    def message(ident, role, content, **extra):
        return {"id": ident, "seq": 0, "conversation_id": chat["id"], "role": role, "content": content,
                "created_at": "2026-11-24T10:00:00+00:00", "attachments": [], "tool_calls": [], **extra}
    messages = [message("u1", "user", "What is 2+2?"),
                message("a1", "assistant", "", tool_calls=[{"id": "k", "name": "calc", "arguments": {"x": "2+2"}}]),
                message("t1", "tool", "4", tool_call_id="k", tool_name="calc"),
                message("a2", "assistant", "It is 4.")]
    hidden = [message("h1", "assistant", "Five.", variant_group="u1", variant_index=1)]
    return chat_lines(build(chat, messages, hidden))


def test_an_exported_chat_imports_as_one_example_without_its_hidden_answer(tmp_path: Path):
    source = tmp_path / "src" / "chat.jsonl"
    source.parent.mkdir()
    source.write_text(_exported_chat(), encoding="utf-8")
    result = import_dataset(source, root=tmp_path / "datasets")
    assert result.report["format"]["detected"] == "messages"
    rows = [json.loads(line) for name in ("train.jsonl", "validation.jsonl")
            for line in (result.folder / name).read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    turns = rows[0]["messages"]
    assert [turn["role"] for turn in turns] == ["user", "assistant", "tool", "assistant"]
    assert turns[1]["tool_calls"][0]["function"]["name"] == "calc" and turns[2]["tool_call_id"] == "k"
    assert "Five." not in json.dumps(rows) and "meta" not in turns[0]
