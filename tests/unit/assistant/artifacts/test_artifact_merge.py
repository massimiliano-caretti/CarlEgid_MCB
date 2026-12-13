"""
Saves at the same time (engine/assistant/artifacts/merge.py): optimistic concurrency instead of last write wins.
  - merge3: changes on different lines are merged, the same change on both sides is taken once, changes on the same
    or touching lines conflict (with their lines);
  - a save based on an older version is merged with the saves made since (PUT, the model's tool, the page's own
    Save through the runtime), a file this save left as it was keeps the other one's change, an overlap is refused
    with 409 and nothing is published; force ("Keep mine") publishes as given;
  - a caller without base_version publishes as before (legacy, logged).
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.merge import merge3
from engine.assistant.artifacts.runtime.access import open_artifact
from engine.assistant.artifacts.runtime.publish import publish_from_page
from engine.assistant.artifacts.service import artifact_service
from engine.assistant.artifacts.store import ArtifactConflict, ArtifactStore, file_changes
from engine.storage.database import Database

OWNER = {"id": "u1", "username": "owner"}
BASE = "".join(f"line {n}\n" for n in range(1, 11))


def test_merge3_different_lines_are_merged():
    mine = BASE.replace("line 2\n", "line two\n")
    theirs = BASE.replace("line 8\n", "line eight\n")
    merged, conflicts = merge3(BASE, mine, theirs)
    assert conflicts == [] and merged == BASE.replace("line 2\n", "line two\n").replace("line 8\n", "line eight\n")


def test_merge3_same_change_once_and_one_sided():
    same = BASE.replace("line 5\n", "five\n")
    assert merge3(BASE, same, same) == (same, [])
    assert merge3(BASE, BASE, same) == (same, []) and merge3(BASE, same, BASE) == (same, [])
    inserted = BASE.replace("line 3\n", "line 3\nnew\n")
    assert merge3(BASE, inserted, inserted.replace("line 9\n", "")) == (inserted.replace("line 9\n", ""), [])


def test_merge3_overlapping_or_touching_lines_conflict():
    assert merge3(BASE, BASE.replace("line 4\n", "mine\n"), BASE.replace("line 4\n", "theirs\n")) == (None, [[4, 4]])
    touching = merge3(BASE, BASE.replace("line 4\n", "mine\n"), BASE.replace("line 5\n", "theirs\n"))
    assert touching[0] is None and touching[1] == [[4, 5]]
    both_insert = merge3(BASE, BASE + "a\n", BASE + "b\n")
    assert both_insert[0] is None


@pytest.fixture()
def services(tmp_path):
    database = Database(tmp_path / "main.db")
    built = SimpleNamespace(database=database, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    yield built
    database.close()


def _page(services, text=BASE):
    return artifact_service(services).create("u1", "Page", [{"path": "index.html", "content": text},
                                                            {"path": "app.js", "content": "let a = 1;\n"}])


def _text(services, artifact_id, path="index.html"):
    return artifact_service(services).read(artifact_id, "u1", path=path)["content"]


def test_a_stale_save_is_merged_with_the_one_made_meanwhile(services):
    service = artifact_service(services)
    made = _page(services)
    theirs = service.publish(made["id"], "u1", [{"path": "index.html", "content": BASE.replace("line 9\n", "nine\n")}],
                             "user", base_version=1)
    assert theirs["current_version"] == 2 and theirs["merged_with"] is None
    # this save loaded version 1, changed line 1 and sent app.js unchanged: line 9 and app.js are kept from v2
    mine = service.publish(made["id"], "u1", [{"path": "index.html", "content": BASE.replace("line 1\n", "one\n")},
                                              {"path": "app.js", "content": "let a = 1;\n"}], "page", base_version=1)
    assert mine["current_version"] == 3 and mine["merged_with"] == 2
    assert _text(services, made["id"]) == BASE.replace("line 1\n", "one\n").replace("line 9\n", "nine\n")


def test_an_untouched_file_keeps_the_other_change(services):
    service = artifact_service(services)
    made = _page(services)
    service.publish(made["id"], "u1", [{"path": "app.js", "content": "let a = 2;\n"}], "user", base_version=1)
    service.publish(made["id"], "u1", [{"path": "app.js", "content": "let a = 1;\n"},
                                       {"path": "index.html", "content": "x\n" + BASE}], "page", base_version=1)
    assert _text(services, made["id"], "app.js") == "let a = 2;\n" and _text(services, made["id"]).startswith("x\nline 1")


def test_an_overlap_is_refused_and_force_keeps_mine(services):
    service = artifact_service(services)
    made = _page(services)
    service.publish(made["id"], "u1", [{"path": "index.html", "content": BASE.replace("line 3\n", "theirs\n")}], "user",
                    base_version=1)
    mine = [{"path": "index.html", "content": BASE.replace("line 3\n", "mine\n")}]
    with pytest.raises(ArtifactConflict) as refused:
        service.publish(made["id"], "u1", mine, "page", base_version=1)
    assert refused.value.status == 409 and refused.value.extra["current_version"] == 2
    assert refused.value.extra["conflicts"] == [{"path": "index.html", "lines": [[3, 3]]}]
    assert service.get(made["id"], "u1")["current_version"] == 2                          # nothing published
    kept = service.publish(made["id"], "u1", mine, "page", base_version=1, force=True)
    assert kept["current_version"] == 3 and "mine" in _text(services, made["id"])


def test_without_base_version_the_save_is_published_as_before_and_logged(services, caplog):
    service = artifact_service(services)
    made = _page(services)
    service.publish(made["id"], "u1", [{"path": "index.html", "content": "a\n"}], "user", base_version=1)
    with caplog.at_level(logging.INFO, logger="engine.assistant.artifacts.merge"):
        legacy = service.publish(made["id"], "u1", [{"path": "index.html", "content": "b\n"}], "page")
    assert legacy["current_version"] == 3 and _text(services, made["id"]) == "b\n"
    assert any("without base_version" in record.getMessage() for record in caplog.records)


def test_a_base_from_the_future_is_a_conflict(services):
    made = _page(services)
    with pytest.raises(ArtifactConflict):
        artifact_service(services).publish(made["id"], "u1", [{"path": "index.html", "content": "z\n"}], "user",
                                           base_version=7)


def test_the_page_save_carries_its_base_version(services):
    made = _page(services)
    service = artifact_service(services)
    service.publish(made["id"], "u1", [{"path": "index.html", "content": BASE.replace("line 10\n", "ten\n")}], "user",
                    base_version=1)
    opened = open_artifact(services, made["id"], OWNER, False, False)
    answer = publish_from_page(services, opened, {"index.html": BASE.replace("line 1\n", "one\n")}, "edited",
                               base_version=1)
    assert answer == {"version": 3, "merged_with": 2}
    assert _text(services, made["id"]) == BASE.replace("line 1\n", "one\n").replace("line 10\n", "ten\n")
    with pytest.raises(ArtifactConflict):
        publish_from_page(services, opened, {"index.html": "other\n"}, "edited", base_version=1)
    assert publish_from_page(services, opened, {"index.html": "other\n"}, "edited", base_version=1, force=True) == {
        "version": 4}
    assert publish_from_page(services, opened, {"index.html": "legacy\n"}, "") == {"version": 5}


def test_a_lost_race_is_merged_again(services, monkeypatch):
    service = artifact_service(services)
    made = _page(services)
    store = services.artifacts
    real = store.publish
    raced = []

    def racing(artifact_id, changes, *args, **kwargs):
        if not raced:                       # another save lands between the merge and this commit
            raced.append(1)
            real(artifact_id, file_changes([{"path": "app.js", "content": "let a = 3;\n"}]), "user", "", None)
        return real(artifact_id, changes, *args, **kwargs)

    monkeypatch.setattr(store, "publish", racing)
    done = service.publish(made["id"], "u1", [{"path": "index.html", "content": "new\n" + BASE}], "page", base_version=1)
    assert done["current_version"] == 3 and done["merged_with"] == 2
    assert _text(services, made["id"], "app.js") == "let a = 3;\n" and _text(services, made["id"]).startswith("new\n")
