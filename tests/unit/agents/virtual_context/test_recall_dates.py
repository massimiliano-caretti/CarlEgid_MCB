"""A recalled item says when it was written: its "today" / "tomorrow" are that day's (live 2026-10-24)."""

from __future__ import annotations

from datetime import timedelta

from engine.agents.virtual_context import describe_item
from engine.agents.virtual_context.archive import ArchivedItem
from engine.core.awareness.time_awareness import local_now


def _item(said_at):
    return ArchivedItem(number=210, kind="assistant", reason="old", tool_name=None, path=None, turn=46, step=2,
                        tokens=396, text="Domani sera (sabato 24 ottobre) pioggia.", said_at=said_at)


def test_yesterdays_message_is_dated_yesterday():
    yesterday = (local_now() - timedelta(days=1)).astimezone().isoformat()
    line = describe_item(_item(yesterday))
    assert line.startswith("assistant message at step 2 of turn 46, 396 tokens, written ") and line.endswith("(yesterday)")


def test_an_item_without_its_message_time_is_described_as_before():
    assert describe_item(_item(None)) == "assistant message at step 2 of turn 46, 396 tokens"
