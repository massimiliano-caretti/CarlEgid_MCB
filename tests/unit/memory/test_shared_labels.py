"""engine/memory/shared_labels.py: label proposals, the owner's confirmation and archive, and the reference readers."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.memory import shared_labels as labels
from engine.memory.proposals import CONFIRMED, DISMISSED, PENDING, ProposalStore


@pytest.fixture
def services(tmp_path):
    return SimpleNamespace(proposals=ProposalStore(tmp_path / "proposals.json"))


def _candidates(*words, kind="name"):
    return [{"label": word, "kind": kind} for word in words]


def test_one_proposal_per_turn_never_twice_and_never_a_known_label(services):
    from engine.assistant.language import shared_words

    assert labels.propose(services, "owner", "c1", []) == []
    created = labels.propose(services, "owner", "c1", _candidates("il giardino segreto", "la torta di mele"))
    assert [item["text"] for item in created] == ["il giardino segreto"] and created[0]["label_kind"] == "name"
    assert labels.propose(services, "owner", "c1", _candidates("Il  giardino segreto")) == []
    known = [shared_words.digest("la torta di mele")]
    assert labels.propose(services, "owner", "c1", _candidates("la torta di mele"), known=known) == []
    odd = labels.propose(services, "owner", "c1", _candidates("la torta di mele", kind="unknown"))
    assert odd[0]["label_kind"] == "name"


def test_never_more_than_the_pending_limit(services):
    for index in range(labels.MAX_PENDING):
        services.proposals.create(labels.KIND_SHARED_LABEL, "owner", "c1", f"etichetta numero {index}")
    assert labels.propose(services, "owner", "c1", _candidates("una nuova etichetta")) == []


def test_confirm_edits_and_refuses_what_is_not_the_owner_s_pending_label(services):
    first = services.proposals.create(labels.KIND_SHARED_LABEL, "owner", "c1", "la gita al lago")
    other = services.proposals.create("rule", "owner", "c1", "a rule")
    with pytest.raises(labels.SharedLabelError):
        labels.confirm(services, first["id"], "someone else")
    with pytest.raises(labels.SharedLabelError):
        labels.confirm(services, other["id"], "owner")
    with pytest.raises(labels.SharedLabelError):
        labels.confirm(services, first["id"], "owner", text="  \"\"  ")      # nothing left of it
    confirmed = labels.confirm(services, first["id"], "owner", text="la gita al lago di Como, quella estate lontana")
    assert confirmed["status"] == CONFIRMED and len(confirmed["text"]) <= 40
    with pytest.raises(labels.SharedLabelError):
        labels.confirm(services, first["id"], "owner")                       # no longer pending


def test_archive_and_what_a_personal_turn_reads(services):
    store = services.proposals
    kept = store.create(labels.KIND_SHARED_LABEL, "owner", "c1", "la gita al lago", label_kind="moment")
    waiting = store.create(labels.KIND_SHARED_LABEL, "owner", "c2", "parola in attesa")
    refused = store.create(labels.KIND_SHARED_LABEL, "owner", "c3", "parola rifiutata")
    gone = store.create(labels.KIND_SHARED_LABEL, "owner", "c4", "parola archiviata")
    labels.confirm(services, kept["id"], "owner")
    store.resolve(refused["id"], DISMISSED)
    assert labels.archive(services, gone["id"], "someone else") is None
    assert labels.archive(services, "missing", "owner") is None
    assert labels.archive(services, gone["id"], "owner")["status"] == labels.ARCHIVED
    rows = {row["id"]: row for row in labels.synced(services, "owner")}
    assert rows[kept["id"]] == {"id": kept["id"], "status": CONFIRMED, "kind": "moment", "conversation": "c1",
                                "label": "la gita al lago"}
    assert rows[gone["id"]]["status"] == labels.ARCHIVED and "label" not in rows[gone["id"]]
    assert waiting["id"] not in rows and refused["id"] not in rows and store.get(waiting["id"])["status"] == PENDING
    assert labels.is_shared_label(kept) and not labels.is_shared_label(None)


class _Database:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.asked = rows or [], error, []

    def query(self, sql, parameters):
        self.asked.append((sql, parameters))
        if self.error:
            raise self.error
        return self.rows


def test_confirmed_memories_are_references_only():
    database = _Database(rows=[(7, "fact", "c1")])
    found = labels.confirmed_memories(SimpleNamespace(database=database), ["c1", "c1", None, "c2"])
    assert found == [{"id": "7", "type": "fact", "conversation": "c1"}]
    sql, parameters = database.asked[0]
    assert parameters == ("c1", "c2") and "confirmed = 1" in sql
    assert labels.confirmed_memories(SimpleNamespace(database=None), ["c1"]) == []
    assert labels.confirmed_memories(SimpleNamespace(database=database), []) == []
    broken = SimpleNamespace(database=_Database(error=RuntimeError("locked")))
    assert labels.confirmed_memories(broken, ["c1"]) == []


def test_the_topics_of_a_chat():
    rows = [(json.dumps(["garden", "cake", "lake", "boat", 3]),)]
    assert labels.topics(SimpleNamespace(database=_Database(rows=rows)), "c1") == ["garden", "cake", "lake"]
    assert labels.topics(SimpleNamespace(database=_Database(rows=[('{"a": 1}',)])), "c1") == []
    assert labels.topics(SimpleNamespace(database=_Database()), "c1") == []
    assert labels.topics(SimpleNamespace(database=_Database(error=ValueError("x"))), "c1") == []
    assert labels.topics(SimpleNamespace(database=None), "c1") == [] and labels.topics(SimpleNamespace(), None) == []
