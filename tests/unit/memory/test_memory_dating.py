"""
EV-4 (EV26-08), the parts by code (engine/memory/memory_dating.py): the limit a memory's text states, the past period a
request names, the dates every writer records (save, update, confirm, keep, restore), the label, the index and the
recall tool with memory.dated_memory on, and with it off exactly as before.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from engine.agents.prompts.prompts import memories_section, memory_label
from engine.memory import memory_dating
from engine.memory.long_term_memory import LongTermMemory
from engine.storage.database import Database

TODAY = date(2026, 12, 18)


class NoEmbeddings:
    async def embed(self, model, texts):
        raise RuntimeError("no embeddings in this test")


def _sql(store, sql, params=()):
    with store.database.transaction() as conn:
        conn.execute(sql, params)


@pytest.fixture
def store(tmp_path):
    database = Database(tmp_path / "main.sqlite3")
    yield LongTermMemory(database, NoEmbeddings(), "embed")
    database.close()


@pytest.mark.parametrize("text,expected", [
    ("The user is in Rome until 30 June 2027.", "2027-06-30"),
    ("Abita a Roma fino al 3 gennaio", "2027-01-03"),
    ("Valid until the end of March 2027", "2027-03-31"),
    ("Il contratto vale fino a marzo 2027", "2027-03-31"),
    ("Office closed until 2027-01-07", "2027-01-07"),
    ("The user worked at Acme until 30 June 2025.", None),        # a past fact, never a limit
    ("The user lives in Turin.", None),
    ("Works up to 8 hours a day.", None),
])
def test_the_limit_a_text_states(text, expected):
    assert memory_dating.until_of(text, TODAY) == expected


@pytest.mark.parametrize("text,expected", [
    ("What was it in May?", (date(2026, 5, 1), date(2026, 5, 31), "May 2026")),
    ("dove lavoravo a maggio?", (date(2026, 5, 1), date(2026, 5, 31), "May 2026")),
    ("and in March 2025?", (date(2025, 3, 1), date(2025, 3, 31), "March 2025")),
    ("what did I say last month", (date(2026, 11, 1), date(2026, 11, 30), "November 2026")),
    ("com'era l'anno scorso?", (date(2025, 1, 1), date(2025, 12, 31), "2025")),
    ("nel 2024 dove abitavo?", (date(2024, 1, 1), date(2024, 12, 31), "2024")),
    ("Where do I work?", None),
    ("in December", None),                                          # not over yet: the memory as it is answers
    ("I may come", None),
    ("meglio di mai", None),
])
def test_the_past_period_a_request_names(text, expected):
    assert memory_dating.past_period(text, TODAY) == expected


def test_every_writer_dates_the_fact_and_the_versions_keep_the_dates(store):
    today = date.today().isoformat()
    first = asyncio.run(store.save("The user works at Acme.", "Where the user works", "user", name="job"))
    assert first["as_of"] == today and first["valid_until"] is None
    _sql(store, "UPDATE memories SET as_of = '2026-01-10' WHERE id = ?", (first["id"],))
    later = asyncio.run(store.save("The user works at Globex until 30 June 2099.", "Where the user works", "user",
                                   name="job"))
    assert later["as_of"] == today and later["valid_until"] == "2099-06-30"   # said again today, with its limit
    versions = store.history.versions(first["id"], None)
    assert [(v["content"], v["valid_until"]) for v in versions] == [
        ("The user works at Globex until 30 June 2099.", "2099-06-30"), ("The user works at Acme.", None)]
    # the same text again keeps the limit; a new text without one drops it; the panel's own date wins
    assert store.update(first["id"], content=later["content"])["valid_until"] == "2099-06-30"
    assert store.update(first["id"], content="The user works at Initech.")["valid_until"] is None
    assert store.update(first["id"], valid_until="2099-01-01")["valid_until"] == "2099-01-01"
    assert store.update(first["id"], valid_until="")["valid_until"] is None
    assert asyncio.run(store.save("The user works at Initech.", "Where the user works", "user", name="job",
                                  valid_until="2099-02-02"))["valid_until"] == "2099-02-02"
    # Confirm and Keep date it again (the user said it holds)
    _sql(store, "UPDATE memories SET as_of = '2026-01-10' WHERE id = ?", (first["id"],))
    assert store.confirm(first["id"])["as_of"] == today
    _sql(store, "UPDATE memories SET as_of = '2026-01-10' WHERE id = ?", (first["id"],))
    assert store.keep(first["id"])["as_of"] == today
    # a restore brings back the text, its limit and the day it was stated then
    restored = asyncio.run(store.restore(first["id"], versions[0]["version"], None))
    assert restored["content"] == "The user works at Globex until 30 June 2099."
    assert restored["valid_until"] == "2099-06-30" and restored["as_of"] == versions[0]["as_of"]


def test_the_label_says_as_of_for_an_old_fact_and_the_limit(store):
    base = {"name": "job", "type": "user", "content": "Works at Acme.", "updated_at": "2026-12-01T10:00:00",
            "confirmed": 1}
    assert memory_label(base, TODAY) == "[memory, saved 2026-12-01]"
    old = {**base, "as_of": "2026-03-02"}
    recent = {**base, "as_of": "2026-12-01", "valid_until": "2027-01-31"}
    assert memory_dating.label(old, TODAY) == "as of 2026-03-02"
    assert memory_dating.label({**base, "as_of": "2026-12-01"}, TODAY) == ""          # recent: as before
    assert memory_dating.label(recent, TODAY) == "saved 2026-12-01, holds until 2027-01-31"
    assert memory_dating.label(base, TODAY) == ""                                     # legacy: unknown, as before
    assert memory_label({**old, "dated": memory_dating.label(old, TODAY)}, TODAY) == "[memory, as of 2026-03-02]"
    assert memory_label(old, TODAY) == "[memory, saved 2026-12-01]"                  # no "dated" key: as before


def test_the_index_leaves_an_expired_fact_out_only_with_the_switch(store):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    asyncio.run(store.save("The user is in Rome this week.", "In Rome this week", "project", name="rome"))
    asyncio.run(store.save("The user plays the cello.", "Plays the cello", "user", name="cello"))
    _sql(store, "UPDATE memories SET valid_until = ? WHERE name = 'rome'", (yesterday,))
    both = store.index_text(None)
    assert "rome" in both and "cello" in both
    store.dated = True
    assert "rome" not in store.index_text(None) and "cello" in store.index_text(None)
    assert {m["name"] for m in store.list_all(None)} == {"rome", "cello"}            # kept for the panel


def test_the_turn_memories_with_the_switch(store):
    today = date.today()
    period = memory_dating.past_period("what was it in May?", today) or memory_dating.past_period("in May 2025", today)
    first, last, words = period
    memory = asyncio.run(store.save("The user works at Acme.", "Where the user works", "user", name="job"))
    asyncio.run(store.save("The user works at Globex.", "Where the user works", "user", name="job"))
    _sql(store, "UPDATE memory_versions SET created_at = ? WHERE memory_id = ? AND version = 1",
                      ((first - timedelta(days=20)).isoformat() + "T09:00:00", memory["id"]))
    _sql(store, "UPDATE memory_versions SET created_at = ?, as_of = ? WHERE memory_id = ? AND version = 2",
                      ((last + timedelta(days=10)).isoformat() + "T09:00:00", (last + timedelta(days=10)).isoformat(),
                       memory["id"]))
    _sql(store, "UPDATE memory_versions SET as_of = ? WHERE memory_id = ? AND version = 1",
                      ((first - timedelta(days=20)).isoformat(), memory["id"]))
    found = store.list_all(None)
    asked = f"Where did I work in {words}?"
    dated = memory_dating.for_turn(store, found, asked, None, today)
    assert "The user works at Globex." in dated[0]["content"]
    assert f"(In {words} this memory said, as of {(first - timedelta(days=20)).isoformat()}: The user works at Acme.)" \
        in dated[0]["content"]
    assert memory_dating.for_turn(store, found, "Where do I work?", None, today) == found     # a current question
    expired = {**found[0], "valid_until": (today - timedelta(days=1)).isoformat()}
    assert memory_dating.for_turn(store, [expired], "Where do I work?", None, today) == []


def test_the_recall_tool_marks_an_expired_fact_only_with_the_switch(store):
    from engine.tools.framework.base import ToolContext
    from engine.tools.personal.memory import RecallTool

    asyncio.run(store.save("The user is in Rome this week.", "In Rome this week", "project", name="rome"))
    _sql(store, "UPDATE memories SET valid_until = '2020-01-02'")
    services = SimpleNamespace(long_term_memory=store, settings=SimpleNamespace(memory=SimpleNamespace()))

    async def emit(event):
        pass

    def recall():
        context = ToolContext(conversation_id="c", model_name="m", services=services, emit=emit, computer_access=False)
        return asyncio.run(RecallTool().run({"query": "Rome week"}, context)).output
    assert "no longer holds" not in recall()
    store.dated = True
    assert "[no longer holds: it held until 2020-01-02] The user is in Rome this week." in recall()


def test_the_memories_section_is_unchanged_without_dated_keys():
    memory = {"name": "job", "type": "user", "content": "Works at Acme.", "updated_at": "2026-12-01T10:00:00",
              "as_of": "2026-01-01", "valid_until": "2099-01-01", "confirmed": 1}
    assert "as of" not in memories_section([memory], TODAY) and "holds until" not in memories_section([memory], TODAY)
