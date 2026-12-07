"""
The owner's "What is left" page (engine/assistant/artifacts/todo_page.py): TODO_LIST.md read as
scripts/dev/todo_renumber.py numbers it (the parts only, ✅ lines left out), published as ONE tracker artifact per
account: made at the first refresh, the same id afterwards, a new version only when the list changed, made again
when the owner deleted it.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from engine.assistant.artifacts import todo_page
from engine.assistant.artifacts.service import ArtifactService, Viewer
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database

ROOT = Path(__file__).resolve().parents[4]
OWNER = Viewer(user_id="owner1")

SAMPLE = """# TODO_LIST — CarlEgid

The intro is not an item: 1. ⬜ X-0 — not this one.

<!-- counts:start -->
| Part / phase | Numbers |
<!-- counts:end -->

## 1. Autonomous work

### 1.1 Foundations

*Everything builds on this.*

#### UNS — Gaps

1. ⚠️ UNS-1 — Training page `finetune_run` <data>/x
2. ✅ SEC-2 — Done, not yet removed
3. ⬜ UNS-2 — Live charts

## 2. The owner's decisions

4. ❓ OWN-1 — Pick one
5. 🚫 I213 G — On hold

## Appendix — notes, not items (unnumbered)

- ⬜ APP-1 — an appendix line
"""


@pytest.fixture()
def service(tmp_path):
    database = Database(tmp_path / "main.db")
    yield ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def test_the_parts_only_and_never_a_done_line():
    data = todo_page.todo_data(SAMPLE, "T", "S")
    assert [(item["number"], item["status"], item["id"]) for item in data["items"]] == [
        (1, "verify", "UNS-1"), (3, "open", "UNS-2"), (4, "waiting", "OWN-1"), (5, "hold", "I213 G")]
    assert data["items"][0]["text"] == "Training page `finetune_run` <data>/x"
    assert data["items"][0]["section"] == "UNS — Gaps" and data["items"][2]["part"] == "2. The owner's decisions"
    assert data["notes"] == [{"at": "1.1 Foundations", "text": "Everything builds on this."}]
    assert data["title"] == "T" and data["source"] == "TODO_LIST.md"


@pytest.mark.skipif(not (ROOT / "TODO_LIST.md").is_file(), reason="TODO_LIST.md is the owner's local file (not published)")
def test_the_real_list_agrees_with_todo_renumber():
    spec = importlib.util.spec_from_file_location("todo_artifact", ROOT / "scripts" / "dev" / "todo_artifact.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    text = (ROOT / "TODO_LIST.md").read_text(encoding="utf-8")
    data = todo_page.todo_data(text)
    assert data["items"] and script.mismatches(text, data) == []


def test_one_artifact_new_versions_only_when_the_list_changed(service, tmp_path):
    todo = tmp_path / "TODO_LIST.md"
    todo.write_text(SAMPLE, encoding="utf-8")
    first = todo_page.refresh(service, OWNER, tmp_path, "it", path=todo)
    record = first["artifact"]
    assert first["created"] and first["changed"] and first["items"] == 4
    assert record["kind"] == "tracker" and record["title"] == "Cosa manca a CarlEgid" and record["current_version"] == 1
    assert json.loads((tmp_path / todo_page.STATE_FILE).read_text()) == {"owner1": record["id"]}
    page, _ = service.store.read_file(record["id"], 1, "index.html")
    assert b"&lt;data&gt;/x" in page and b"<code>finetune_run</code>" in page

    same = todo_page.refresh(service, OWNER, tmp_path, "it", path=todo)
    assert not same["changed"] and same["artifact"]["id"] == record["id"] and same["artifact"]["current_version"] == 1

    todo.write_text(SAMPLE.replace("3. ⬜ UNS-2", "3. ⚠️ UNS-2"), encoding="utf-8")
    later = todo_page.refresh(service, OWNER, tmp_path, "it", path=todo)
    assert later["changed"] and not later["created"] and later["artifact"]["id"] == record["id"]
    assert later["artifact"]["current_version"] == 2 and later["artifact"]["versions"][0]["label"] == "TODO_LIST.md"

    other = todo_page.refresh(service, Viewer(user_id="someone"), tmp_path, path=todo)
    assert other["created"] and other["artifact"]["id"] != record["id"]           # each account its own

    service.delete(record["id"], OWNER)
    again = todo_page.refresh(service, OWNER, tmp_path, path=todo)
    assert again["created"] and again["artifact"]["id"] != record["id"] and again["artifact"]["title"] == \
        "What is left in CarlEgid"


def test_a_missing_list_is_said(service, tmp_path):
    with pytest.raises(todo_page.TodoMissing):
        todo_page.refresh(service, OWNER, tmp_path, path=tmp_path / "nothing.md")
    assert not (tmp_path / todo_page.STATE_FILE).exists()


def test_two_refreshes_at_once_make_one_artifact(service, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    todo = tmp_path / "TODO_LIST.md"
    todo.write_text(SAMPLE, encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as pool:
        done = list(pool.map(lambda _: todo_page.refresh(service, OWNER, tmp_path, path=todo), range(4)))
    assert len({result["artifact"]["id"] for result in done}) == 1
    assert sum(result["created"] for result in done) == 1
