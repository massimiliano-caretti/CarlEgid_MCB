"""
Patch control as a live script through the API (coding audit A5, TODO CA-5): the whole life of an agent's patch, over
an app of its own (TestClient, the data in this test's temporary folder: never the running CarlEgid) and a scripted
model.

  1. turn 1: the agent reads calc.py and writes a fix with TWO hunks (add fixed, mul broken: int(a * b));
  2. the user edits the same file in an editor (a docstring line on top);
  3. conflicts, nothing written: the agent's next edit without a fresh read is refused ("file changed since it was
     last read"), and a reject sent with the hunk as loaded before the user's edit is refused (409, "refresh");
  4. the add hunk is accepted through the editor-review API (nothing changes on disk);
  5. "restart the engine": the app is shut down and built again over the SAME data folder: the restore point, its
     original copy, the accepted mark and the pending hunks are all still there;
  6. the pending mul hunk is rejected: the tree is the ACCEPTED one (the user's docstring kept, add fixed, mul
     original); pytest on it passes, where the proposal failed;
  7. undo of the turn: calc.py is back to the exact bytes before the turn, the restore point is gone, the revert is
     logged, the agent gets the note; pytest shows the original failure again.

Every step is asserted and logged (`-s` prints the log). scripts/dev/patch_control_check.py runs this file.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.support.reliability_chat import MODEL, call_chunk, final_chunk, offline

LOCAL = ("127.0.0.1", 50000)

ORIGINAL = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"
PROPOSAL = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return int(a * b)\n"
USER_LINE = '"""Small calculator."""\n'
ACCEPTED = USER_LINE + "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
TESTS = ("from calc import add, mul\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
         "def test_mul_float():\n    assert mul(0.5, 3) == 1.5\n")


class StepLog:
    """Each asserted step, printed as it passes (the log of the live script)."""

    def __init__(self):
        self.steps: list[str] = []

    def ok(self, text: str) -> None:
        self.steps.append(text)
        print(f"[patch control] step {len(self.steps)}: {text}")


def read_exact(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def pytest_in(folder: Path) -> tuple[int, str]:
    """pytest run in the project folder by the same interpreter (exit code, last line)."""
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(folder)],
                          cwd=folder, capture_output=True, text=True, timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    return done.returncode, lines[-1] if lines else done.stderr[-300:]


def start_app():
    from engine.main import create_app

    application = create_app()
    client = TestClient(application, client=LOCAL)
    client.__enter__()
    client.services = application.state.services
    return client


def stop_app(client) -> None:
    client.__exit__(None, None, None)


def sse_events(text: str) -> list[dict]:
    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]


def chat_turn(api, chat: str, text: str) -> list[dict]:
    response = api.post("/api/chat", json={"conversation_id": chat, "message": text, "model": MODEL, "effort": "fast",
                                           "language": "en", "verification": "off"})
    assert response.status_code == 200, response.text
    events = sse_events(response.text)
    assert not [e for e in events if e["type"] == "error"], events
    assert events[-1]["type"] == "done"
    return events


def tool_results(calls: list[list[dict]]) -> list[str]:
    return [str(m.get("content") or "") for m in calls[-1] if m.get("role") == "tool"]


@pytest.fixture()
def project(tmp_path) -> Path:
    folder = tmp_path / "project"
    (folder / "tests").mkdir(parents=True)
    (folder / "calc.py").write_bytes(ORIGINAL.encode())
    (folder / "tests" / "test_calc.py").write_text(TESTS, encoding="utf-8")
    (folder / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
    return folder


def test_patch_control_edit_conflict_accept_restart_undo(isolated_settings, project, tmp_path):
    log = StepLog()
    calc = project / "calc.py"
    data_dir = Path(isolated_settings.paths.data_dir)
    assert tmp_path in data_dir.parents, "the script only ever runs over a temporary data folder"
    assert pytest_in(project)[0] == 1                                    # the original: test_add fails

    api = start_app()
    try:
        services = api.services
        chat = services.conversations.create_conversation(model=MODEL)["id"]
        services.conversations.update_conversation(chat, code_folder=str(project))
        tools = [services.tools.get(name) for name in ("read_file", "write_file", "edit_file")]
        scripted = offline(services, [
            [call_chunk("read_file", {"path": "calc.py"})],
            [call_chunk("write_file", {"path": "calc.py", "content": PROPOSAL})],
            [final_chunk("add fixed; mul now returns an int.")],
            [call_chunk("edit_file", {"path": "calc.py", "old_text": "    return int(a * b)\n",
                                      "new_text": "    return a * b\n"})],
            [final_chunk("The file changed: I will read it again first.")],
        ], tools)

        # 1. The agent's patch: two hunks
        chat_turn(api, chat, "Fix add in calc.py so that test_add passes")
        assert read_exact(calc) == PROPOSAL
        review = api.get(f"/api/editor/changes/{chat}").json()
        [entry] = review["files"]
        assert review["checkpoint"]["id"] == 1 and entry["relative"] == "calc.py" and len(entry["hunks"]) == 2
        add_hunk, mul_hunk = entry["hunks"]
        assert "return a + b" in "".join(add_hunk["added"]) and "int(a * b)" in "".join(mul_hunk["added"])
        proposal_tree = tmp_path / "proposal"
        shutil.copytree(project, proposal_tree)
        proposal_result = pytest_in(proposal_tree)
        assert proposal_result[0] == 1 and "1 failed, 1 passed" in proposal_result[1]
        log.ok(f"turn 1 proposed 2 hunks; pytest on the proposal: {proposal_result[1]}")

        # 2. The user edits the same file
        calc.write_bytes((USER_LINE + PROPOSAL).encode())
        user_version = read_exact(calc)
        log.ok("the user added a docstring line on top of calc.py in an editor")

        # 3a. The agent's edit computed on the old text is refused; nothing is written
        chat_turn(api, chat, "In calc.py make mul return the plain product again")
        refused = tool_results(scripted.calls)
        assert any("file changed since it was last read" in result for result in refused), refused
        assert read_exact(calc) == user_version
        # 3b. A reject sent with the hunk as loaded before the user's edit: refused, nothing is written
        stale = api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(calc), "hunk": mul_hunk})
        assert stale.status_code == 409 and "refresh the review" in stale.json()["detail"]
        assert read_exact(calc) == user_version
        log.ok("conflicts refused with nothing written: the agent's stale edit and a stale reject (409)")

        # 4. Accept the add hunk (its id survives the user's line above it)
        refreshed = {h["id"]: h for h in api.get(f"/api/editor/changes/{chat}").json()["files"][0]["hunks"]}
        assert {add_hunk["id"], mul_hunk["id"]} <= set(refreshed) and len(refreshed) == 3   # + the user's line
        accepted = api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(calc), "hunk_ids": [add_hunk["id"]]})
        assert accepted.json() == {"accepted": 1} and read_exact(calc) == user_version
        log.ok("the add hunk accepted through the editor-review API, the file untouched")
    finally:
        stop_app(api)

    # 5. Restart: the app built again over the same data folder
    api = start_app()
    try:
        services = api.services
        assert Path(services.settings.paths.data_dir) == data_dir
        points = services.checkpoints.list(chat)
        assert [point["id"] for point in points] == [1] and points[0]["files"] == [str(calc.resolve())]
        assert points[0]["label"].startswith("Fix add in calc.py")
        [(path, original)] = services.checkpoints.point_files(chat, 1)
        assert original == ORIGINAL                                      # the copy of the original survived
        after = api.get(f"/api/editor/changes/{chat}").json()
        statuses = {h["id"]: h["status"] for h in after["files"][0]["hunks"]}
        assert statuses[add_hunk["id"]] == "accepted" and statuses[mul_hunk["id"]] == "pending"
        log.ok("after the restart: restore point 1, its original, the accepted mark and the pending hunks are there")

        # 6. Reject the pending mul hunk: the accepted tree; pytest runs on it, not on the proposal
        rejected = api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(calc), "hunk_id": mul_hunk["id"]})
        assert rejected.status_code == 200, rejected.text
        assert read_exact(calc) == ACCEPTED                               # the user's line kept, add fixed, mul original
        accepted_result = pytest_in(project)
        assert accepted_result[0] == 0 and "2 passed" in accepted_result[1]
        assert accepted_result != proposal_result
        log.ok(f"pytest on the accepted tree: {accepted_result[1]} (the proposal: {proposal_result[1]})")

        # 7. Undo the turn: the exact bytes before it, the point gone, the revert logged, the agent told
        undone = api.post(f"/api/editor/changes/{chat}/undo", json={"checkpoint": 1})
        assert undone.status_code == 200, undone.text
        assert undone.json()["restored"] == [str(calc.resolve())] and read_exact(calc) == ORIGINAL
        assert api.get(f"/api/editor/changes/{chat}").json()["checkpoint"] is None
        assert [item["number"] for item in services.checkpoints.reverts(chat)] == [1]
        notes = api.get(f"/api/editor/notes/{chat}").json()["notes"]
        assert any("UNDID the whole turn" in str(note) for note in notes), notes
        undone_result = pytest_in(project)
        assert undone_result[0] == 1 and "1 failed, 1 passed" in undone_result[1]
        log.ok(f"undo: calc.py back to the bytes before the turn; pytest: {undone_result[1]}")
    finally:
        stop_app(api)
    assert len(log.steps) == 7
