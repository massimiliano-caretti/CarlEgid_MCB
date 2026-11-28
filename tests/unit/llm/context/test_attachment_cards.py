"""
Regression: the second question of a chat failed with KeyError 'path'.

Answers carry interface cards that are not files (follow-up suggestions, sources, todo list,
verification, arena...). Rebuilding the history for the next turn must skip them, never crash.
"""

import asyncio

from engine.llm.context.context_builder import ContextBuilder, describe_attachment_reference, stored_message_as_text
from engine.llm.catalogue.model_registry import ModelInfo

CARDS = [
    {"kind": "suggestions", "items": ["Tell me more", "Give an example"]},
    {"kind": "sources", "sources": [{"n": 1, "url": "https://example.org"}]},
    {"kind": "todos", "items": [{"id": "1", "text": "write tests", "status": "done"}]},
    {"kind": "verification", "status": "verified"},
    {"kind": "arena", "arena_id": "a1"},
    {"kind": "preview", "title": "Page"},
    {"kind": "plan", "status": "pending"},
]
FILE = {"id": "f1", "kind": "document", "name": "report.pdf", "path": "/tmp/report.pdf"}


def history() -> list[dict]:
    return [
        {"seq": 1, "role": "user", "content": "First question", "attachments": [], "created_at": None},
        {"seq": 2, "role": "assistant", "content": "First answer", "tool_calls": [], "attachments": [*CARDS, FILE]},
        {"seq": 3, "role": "user", "content": "Second question", "attachments": [{"kind": "suggestions"}],
         "created_at": None},
    ]


def test_cards_without_a_file_are_not_described_to_the_model():
    for card in CARDS:
        if card["kind"] not in ("preview", "plan"):
            assert describe_attachment_reference(card) == ""
    assert "report.pdf" in describe_attachment_reference(FILE)


def test_second_turn_history_with_cards_is_converted():
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8000)
    split = asyncio.run(ContextBuilder(8000).convert_and_split(history(), model, budget_tokens=4000))
    texts = [m["content"] for m in split.kept]
    assert any("First answer" in t and "report.pdf" in t for t in texts)
    assert not any("suggestions" in t for t in texts)
    assert any("Second question" in t for t in texts)


def test_summary_text_with_cards():
    text = stored_message_as_text(history()[1])
    assert "First answer" in text and "report.pdf" in text


def test_followup_options_are_parsed_from_noisy_replies():
    from engine.agents.chat.followups import parse_options
    assert parse_options('["A?", "B?"]\nHope this helps [1]') == ["A?", "B?"]
    assert parse_options('Here you go:\n```json\n["One", "Two", "Three"]\n```\nNote: see [docs]') == ["One", "Two", "Three"]
    assert parse_options('[1, 2]\n["Real one"]') == ["Real one"]
    assert parse_options("no list here") == []
