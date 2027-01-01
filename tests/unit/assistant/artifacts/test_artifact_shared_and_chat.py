"""
"Shared with you" (engine/assistant/artifacts/seen.py) and the artifact open beside the chat
(engine/assistant/artifacts/chat_turn.py):
  - a share link opens another account's shared artifact and keeps it in his list; a rotated link, a private artifact,
    the owner himself, a guest and a wrong token are never listed; scope everything = his own + shared with him;
  - the open artifact reaches the turn only when it is the user's own; the note stays under its size bound, a
    selection brings only its lines; the turn offers artifact_publish + artifact_read and no other artifact tool.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import chat_turn
from engine.assistant.artifacts.seen import SharedWithMe, parse_link
from engine.assistant.artifacts.service import ArtifactService, Viewer
from engine.assistant.artifacts.store import ArtifactInvalid, ArtifactNotFound, ArtifactStore, file_changes
from engine.storage.database import Database

DOC = [{"path": "index.md", "content": "# Notes\n\nHello.\n"}]


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "main.db")
    with database.transaction() as conn:
        for user_id, name in (("ada", "Ada Lovelace"), ("max", "Max")):
            conn.execute("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                         "(?, ?, ?, 'x', '2026-11-15')", (user_id, user_id, name))
    yield ArtifactStore(database, tmp_path / "artifacts")
    database.close()


def _shared(store, owner="ada", title="Research notes"):
    record = store.create(owner, title, file_changes(DOC), "document")
    shared = store.share(record["id"], "shared")
    return shared, f"https://pc.local:8781/a/{shared['id']}/@{shared['share_token']}/"


def test_parse_link_reads_the_share_link_forms():
    assert parse_link("https://h/a/abc123/@" + "t" * 32 + "/index.html") == ("abc123", "t" * 32)
    assert parse_link("/a/abc123/?view=" + "k" * 20) == ("abc123", "k" * 20)
    assert parse_link("https://h/a/abc123/") is None and parse_link("") is None and parse_link("/a/x/@short/") is None


def test_shared_with_me_lists_while_the_link_works(store):
    shared, link = _shared(store)
    seen = SharedWithMe(store)
    opened = seen.open("max", link)
    assert opened["shared_with_me"] is True and opened["owner_name"] == "Ada Lovelace"
    assert opened["frame_url"] == f"/a/{shared['id']}/@{shared['share_token']}/" and "user_id" not in opened
    assert [item["id"] for item in seen.list("max")] == [shared["id"]]
    assert seen.list("ada") == [] and seen.list(None) == []
    assert seen.open("ada", link)["is_owner"] is True and seen.list("ada") == []        # the owner: never recorded
    seen.open(None, link)                                                                  # a guest: nothing to key
    with pytest.raises(ArtifactNotFound):
        seen.open("max", link.replace(shared["share_token"], "x" * 32))
    with pytest.raises(ArtifactInvalid):
        seen.open("max", "https://example.com/not-a-link")
    store.share(shared["id"], "shared", rotate=True)                                       # the old link is revoked
    assert seen.list("max") == []
    with pytest.raises(ArtifactNotFound):
        seen.open("max", link)
    again = store.get(shared["id"])
    new_link = f"/a/{again['id']}/@{again['share_token']}/"
    seen.open("max", new_link)
    assert len(seen.list("max")) == 1 and len(seen.list("max", kind="document", query="research")) == 1
    assert seen.list("max", kind="page") == [] and seen.list("max", query="zzz") == []
    store.share(shared["id"], "private")
    assert seen.list("max") == []
    assert seen.forget("max", shared["id"]) is True and seen.forget("max", shared["id"]) is False


def test_scope_everything_merges_and_delete_drops_the_rows(store):
    service = ArtifactService(store)
    own = store.create("max", "Mine", file_changes(DOC), "document")
    shared, link = _shared(store)
    SharedWithMe(store).open("max", link)
    everything = service.list(Viewer("max"), "everything")
    assert {item["id"]: item["is_owner"] for item in everything} == {own["id"]: True, shared["id"]: False}
    assert [item["id"] for item in service.list(Viewer("max"), "with_me")] == [shared["id"]]
    assert [item["id"] for item in service.list(Viewer("max"), "all")] == [own["id"]]
    store.delete(shared["id"])
    assert service.list(Viewer("max"), "with_me") == []
    assert store._db.query("SELECT COUNT(*) AS n FROM artifact_seen")[0]["n"] == 0


class _Tools:
    def __init__(self, names):
        self.known = {name: SimpleNamespace(name=name) for name in names}

    def get(self, name):
        return self.known.get(name)


def _services(store):
    return SimpleNamespace(artifacts=store, database=store._db, settings=None,
                           tools=_Tools(["artifact_publish", "artifact_read", "artifact_list", "web_search"]))


def _request(artifact_id, user="max", selection=None, action=None):
    return SimpleNamespace(artifact_id=artifact_id, user_id=user, restricted=False, remote=False,
                           artifact_selection=selection, artifact_action=action)


def test_the_open_artifact_is_the_users_own_only(store):
    services = _services(store)
    mine = store.create("max", "Plan", file_changes(DOC), "document")
    theirs = store.create("ada", "Theirs", file_changes(DOC), "document")
    context = chat_turn.for_turn(services, _request(mine["id"]))
    assert context["id"] == mine["id"] and context["version"] == 1 and "# Notes" in context["source"]
    assert "state" not in context and context["source"].startswith("# Notes")    # a document: its raw Markdown
    assert chat_turn.for_turn(services, _request(theirs["id"])) is None           # another account's: ignored
    assert chat_turn.for_turn(services, _request("nope")) is None
    assert chat_turn.for_turn(services, _request(mine["id"], user="ada")) is None
    assert chat_turn.for_turn(services, _request(None)) is None
    note = chat_turn.turn_note(context)
    assert f'artifact_id="{mine["id"]}"' in note and "base_version=1" in note and "edits=[" in note
    assert "Or by section: ops=" in note                                # the section ops stay an option
    assert chat_turn.turn_note(None) == ""


def test_the_note_stays_small_for_the_local_model(store):
    services = _services(store)
    lines = [f"Line {number}: " + "words " * 30 for number in range(400)]
    big = store.create("max", "Big", file_changes([{"path": "index.md", "content": "\n".join(lines)}]), "document")
    context = chat_turn.for_turn(services, _request(big["id"]))
    note = chat_turn.turn_note(context)
    assert context["truncated"] is True and context["outline"] is True       # large: its outline (§6), not its start
    assert context["source"].startswith("index.md: 400 lines") and "§1 block · lines 1-" in context["source"]
    assert len(note) <= chat_turn.MAX_NOTE_CHARS < 10_000 and "artifact_read with part='§N'" in note
    picked = chat_turn.for_turn(services, _request(big["id"], selection="Line 200: words words"))
    excerpt = picked["source"].splitlines()
    assert picked["excerpt"] is True and len(excerpt) <= chat_turn.SELECTION_CONTEXT_LINES + 2
    assert any(line.startswith("Line 200:") for line in excerpt) and not any(line.startswith("Line 150:") for line in excerpt)
    small = chat_turn.turn_note(picked)
    assert len(small) < 5000 and "The user selected" in small and "around the selection" in small
    missing = chat_turn.for_turn(services, _request(big["id"], selection="not in the file at all"))
    assert missing["excerpt"] is False and missing["outline"] is True and len(missing["source"]) < 1000


def test_the_turn_offers_publish_and_read_only_of_the_artifact_tools(store):
    services = _services(store)
    selected = [SimpleNamespace(name="web_search"), SimpleNamespace(name="artifact_list"),
                SimpleNamespace(name="artifact_data")]
    assert chat_turn.with_tools(services, selected, None) is selected
    names = [tool.name for tool in chat_turn.with_tools(services, selected, {"id": "x"})]
    assert names == ["web_search", "artifact_publish", "artifact_read"]


def test_quick_actions_on_a_selection_ask_for_an_edit_or_an_answer(store):
    from engine.assistant.artifacts import turn_intent
    services = _services(store)
    lines = [f"Line {number}: " + "words " * 5 for number in range(40)]
    doc = store.create("max", "Doc", file_changes([{"path": "index.md", "content": "\n".join(lines)}]), "document")
    improve = chat_turn.for_turn(services, _request(doc["id"], selection="Line 20: words", action="improve"))
    note = chat_turn.turn_note(improve)
    assert improve["action"] == "improve" and "Quick action IMPROVE" in note and 'edits=[{"old"' in note
    assert len(note) <= chat_turn.MAX_NOTE_CHARS
    assert turn_intent.for_open("Migliora questo passaggio", improve)["artifact_id"] == doc["id"]   # the reminder
    explain = chat_turn.for_turn(services, _request(doc["id"], selection="Line 20: words", action="explain"))
    assert "Do not change the artifact" in chat_turn.turn_note(explain)
    assert turn_intent.for_open("Spiega questo passaggio", explain) is None
    assert chat_turn.for_turn(services, _request(doc["id"], selection="Line 2", action="rm -rf"))["action"] == ""
    assert chat_turn.for_turn(services, _request(doc["id"], action="improve"))["action"] == ""     # no selection
    plain = chat_turn.turn_note(chat_turn.for_turn(services, _request(doc["id"], selection="Line 20: words")))
    assert "Quick action" not in plain
    for action in ("refactor", "tests", "bugs", "fix"):           # a CodiCEBook cell's code actions: chat answers only
        context = chat_turn.for_turn(services, _request(doc["id"], selection="Line 20: words", action=action))
        note = chat_turn.turn_note(context)
        assert context["action"] == action and f"Quick action {action.upper()}" in note
        assert "Do not change the artifact" in note and len(note) <= chat_turn.MAX_NOTE_CHARS
        assert action not in chat_turn.EDIT_ACTIONS
