"""
The artifact tools (engine/tools/artifacts): artifact_data reads and writes the shared database as the assistant,
artifact_comments lists the threads and replies as the assistant; both refuse an artifact the turn's user may not
open and a capability the artifact did not declare, and their results are fenced as data written by others.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.runtime.comments import ArtifactComments, Author
from engine.security.guards.injection_guard import UNTRUSTED_TOOLS
from engine.security.auth.user_store import UserStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_comments import ArtifactCommentsTool
from engine.tools.artifacts.artifact_data import ArtifactDataTool
from tests.support.fakes.artifact_core import FakeArtifactCore


@pytest.fixture()
def world(tmp_path):
    database = Database(tmp_path / "carlegid.sqlite3")
    users = UserStore(database)
    alice = users.register("alice", "correct-horse-1", "Alice")
    bob = users.register("bob", "correct-horse-2", "Bob")
    core = FakeArtifactCore()
    services = SimpleNamespace(database=database, users=users, artifacts=core)
    yield SimpleNamespace(services=services, core=core, alice=alice, bob=bob, database=database)
    database.close()


def _context(world, user, restricted=True):
    return SimpleNamespace(services=world.services, user_id=user["id"] if user else None, restricted=restricted)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_artifact_data_reads_and_writes_as_the_assistant(world):
    world.core.add("art1", world.alice["id"], ["db"])
    tool, context = ArtifactDataTool(), _context(world, world.alice)
    written = _run(tool, {"action": "set", "artifact_id": "art1", "collection": "votes", "doc_id": "v1",
                          "data": {"choice": "tea"}}, context)
    assert written.ok and json.loads(written.output)["updated_by"] == "assistant"
    _run(tool, {"action": "update", "artifact_id": "art1", "collection": "votes", "doc_id": "v1",
                "data": {"n": 1}}, context)
    got = json.loads(_run(tool, {"action": "get", "artifact_id": "art1", "collection": "votes", "doc_id": "v1"},
                          context).output)
    assert got["document"]["data"] == {"choice": "tea", "n": 1} and got["document"]["version"] == 2
    found = json.loads(_run(tool, {"action": "query", "artifact_id": "art1", "collection": "votes",
                                   "filters": [{"field": "n", "op": "gte", "value": 1}]}, context).output)
    assert [d["id"] for d in found["documents"]] == ["v1"]
    conflict = _run(tool, {"action": "set", "artifact_id": "art1", "collection": "votes", "doc_id": "v1",
                           "data": {}, "if_version": 1}, context)
    assert not conflict.ok and "changed meanwhile" in conflict.output
    batch = json.loads(_run(tool, {"action": "batch", "artifact_id": "art1", "operations": [
        {"op": "delete", "collection": "votes", "id": "v1"}]}, context).output)
    assert batch["results"][0]["deleted"] is True
    overview = json.loads(_run(tool, {"action": "collections", "artifact_id": "art1"}, context).output)
    assert overview["collections"] == [] and overview["documents"] == 0


def test_the_tools_refuse_what_the_user_may_not_open_or_was_not_declared(world):
    world.core.add("art1", world.alice["id"], ["db", "comments"])
    world.core.add("art2", world.alice["id"], ["storage"])
    as_bob = _context(world, world.bob)
    for tool, arguments in ((ArtifactDataTool(), {"action": "collections"}), (ArtifactCommentsTool(), {"action": "list"})):
        refused = _run(tool, {**arguments, "artifact_id": "art1"}, as_bob)
        assert not refused.ok and "not found" in refused.output
        undeclared = _run(tool, {**arguments, "artifact_id": "art2"}, _context(world, world.alice))
        assert not undeclared.ok and "did not declare" in undeclared.output
    signed_out = _run(ArtifactDataTool(), {"action": "collections", "artifact_id": "art1"},
                      _context(world, None, restricted=True))
    assert not signed_out.ok                                # a network turn is never the signed-out owner
    assert {"artifact_data", "artifact_comments"} <= UNTRUSTED_TOOLS


def test_artifact_comments_lists_and_replies(world):
    world.core.add("art1", world.alice["id"], ["comments"])
    store = ArtifactComments(world.database)
    thread = store.create("art1", Author(world.bob["id"], "Bob"), "Why 42?", {"selector": "#total"}, to_assistant=True)
    store.create("art1", Author(world.bob["id"], "Bob"), "Nice")
    tool, context = ArtifactCommentsTool(), _context(world, world.alice)
    listed = json.loads(_run(tool, {"action": "list", "artifact_id": "art1", "for_assistant": True}, context).output)
    assert [t["thread_id"] for t in listed] == [thread["id"]] and listed[0]["anchor"] == {"selector": "#total"}
    assert listed[0]["comments"][0] == {"author": "Bob", "kind": "user", "text": "Why 42?",
                                        "at": listed[0]["comments"][0]["at"]}
    replied = _run(tool, {"action": "reply", "artifact_id": "art1", "thread_id": thread["id"],
                          "body": "It is the sum of the votes."}, context)
    assert replied.ok and "2 comments" in replied.output
    assert store.thread("art1", thread["id"])["comments"][1]["author_kind"] == "assistant"
    missing = _run(tool, {"action": "reply", "artifact_id": "art1", "thread_id": "nope", "body": "x"}, context)
    assert not missing.ok
