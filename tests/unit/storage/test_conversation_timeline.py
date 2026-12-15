"""
The timeline of a chat export (engine/storage/conversation_timeline.py): the "First.Last" speaker of every message
(the same rule as the VS Code chat's speaker_label.js), and the kept earlier versions placed after the turn they belong
to, only when they are given. The Markdown export keeps its old output when the chat has no labels.
"""

from __future__ import annotations

from engine.storage.conversation_export import conversation_to_markdown
from engine.storage.conversation_timeline import ANSWER, BRANCH, EarlierVersion, Turn, build, labels, speaker

CHAT = {"id": "c1", "title": "Chat", "interlocutor": {"id": "person:p", "label": "Ada.Byron"}, "user_label": "owner"}


def _message(ident: str, role: str, content: str = "", **extra) -> dict:
    return {"id": ident, "role": role, "content": content, "created_at": "2026-11-24T10:00:00+00:00",
            "attachments": [], "tool_calls": [], **extra}


def test_labels_come_from_the_interlocutor_and_none_without_it():
    assert labels(CHAT) == {"assistant": "Ada.Byron", "user": "owner"}
    assert labels({"id": "c", "title": "x"}) is None
    assert speaker(_message("m", "assistant"), None) == ""


def test_every_speaker_has_the_label_the_interfaces_draw():
    chat_labels = labels(CHAT)
    card = {"kind": "speaker", "person": "friend", "name": "Mario", "label": "Mario.Rossi"}
    assert speaker(_message("u", "user"), chat_labels) == "owner"
    assert speaker(_message("a", "assistant"), chat_labels) == "Ada.Byron"
    assert speaker(_message("g", "assistant", attachments=[card]), chat_labels) == "Mario.Rossi"   # a group chat
    assert speaker(_message("n", "assistant", attachments=[{"kind": "speaker", "name": "Luca"}]), chat_labels) == "Luca"
    assert speaker(_message("t", "tool"), chat_labels) == ""


def test_without_hidden_versions_the_timeline_is_the_visible_chat():
    messages = [_message("u1", "user", "hi"), _message("a1", "assistant", "hello")]
    items = build(CHAT, messages)
    assert [type(item) for item in items] == [Turn, Turn]
    assert [item.speaker for item in items] == ["owner", "Ada.Byron"]


def test_earlier_versions_go_after_their_turn_and_branches_before_the_edited_message():
    messages = [_message("u1", "user", "first"), _message("a1", "assistant", "answer 3"),
                _message("u2", "user", "second, edited"), _message("a2", "assistant", "answer")]
    hidden = [
        _message("h1", "assistant", "answer 1", variant_group="u1", variant_index=1),
        _message("h2", "assistant", "answer 2", variant_group="u1", variant_index=4),
        _message("h3", "user", "second", variant_group="edit:a1", variant_index=1),
        _message("h4", "assistant", "old", variant_group="edit:a1", variant_index=1),
        _message("h5", "user", "very first", variant_group="edit:start:c1", variant_index=1),
        _message("h6", "assistant", "lost", variant_group="gone", variant_index=1),
    ]
    items = build(CHAT, messages, hidden)
    shape = [(item.kind, item.number, [t.message["id"] for t in item.turns]) if isinstance(item, EarlierVersion)
             else item.message["id"] for item in items]
    # the start branch, u1, its answer, its two earlier answers (numbered 1, 2), the edited branch, u2..., the orphan
    assert shape == [(BRANCH, 1, ["h5"]), "u1", "a1", (ANSWER, 1, ["h1"]), (ANSWER, 2, ["h2"]),
                     (BRANCH, 1, ["h3", "h4"]), "u2", "a2", (ANSWER, 1, ["h6"])]
    assert items[5].turns[0].speaker == "owner" and items[5].turns[1].speaker == "Ada.Byron"


def test_markdown_unchanged_without_labels_and_labelled_with_them():
    plain = {"id": "c1", "title": "Chat"}
    messages = [_message("u1", "user", "hi"), _message("a1", "assistant", "hello")]
    text = conversation_to_markdown(plain, messages)
    assert "### User — " in text and "### Assistant — " in text
    labelled = conversation_to_markdown(CHAT, messages)
    assert "### owner: — " in labelled and "### Ada.Byron: — " in labelled


def test_markdown_shows_the_earlier_versions_only_when_given():
    messages = [_message("u1", "user", "q"), _message("a1", "assistant", "new answer")]
    hidden = [_message("h1", "assistant", "old answer", variant_group="u1", variant_index=1)]
    assert "old answer" not in conversation_to_markdown(CHAT, messages)
    text = conversation_to_markdown(CHAT, messages, hidden)
    assert "Earlier version 1 of the answer" in text and text.index("new answer") < text.index("old answer")
