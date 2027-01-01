"""
VS Code extension (integrations/vscode-carlegid) and its engine endpoints (engine/api/routes/files/editor.py,
engine/integrations/editor_review.py).

  - per-hunk accept / reject restores the EXACT original text from the restore point (line endings, final newline),
    stale requests are refused, new / deleted files, reject all, undo of the whole turn, busy chat refused;
  - diagnostics feed (verification card -> Problems panel) and evidence feed (per-test results -> Testing view);
  - multi-turn chat through the ChatRunner with a scripted model: turn 1 edits two files, the "reject hunk"
    endpoint restores one hunk, turn 2 receives the review note and reads the corrected file;
  - the extension's pure logic under `node --test` (hunks, SSE parsing, card rendering, l10n...), `node --check` of
    every extension file, hunk ids identical in Python and JavaScript, the install script.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.integrations import editor_review as review
from engine.llm.catalogue.model_registry import ModelInfo

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EXTENSION_DIR = PROJECT_ROOT / "integrations" / "vscode-carlegid"
NODE = shutil.which("node")
LOCAL = ("127.0.0.1", 50000)
MODEL = "m-test"

ORIGINAL_APP = "def add(a, b):\r\n    return a + b\r\n\r\n\r\ndef sub(a, b):\r\n    return a - b"   # CRLF, no final newline
CHANGED_APP = "def add(a, b):\r\n    return b + a\r\n\r\n\r\ndef sub(a, b):\r\n    return abs(a - b)\r\n# end\r\n"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        client.runner = application.state.chat_runner
        yield client


def write_exact(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))


def read_exact(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def fake_turn(services, conversation_id: str, changes: dict[Path, str | None], label: str = "change the code") -> None:
    """What a turn of the agent leaves behind: a restore point with the originals, then the new files."""
    services.checkpoints.begin(conversation_id, label)
    for path, new_text in changes.items():
        original = read_exact(path) if path.exists() else None
        services.checkpoints.save_original(conversation_id, path, original)
        if new_text is None:
            path.unlink()
        else:
            write_exact(path, new_text)


def chat_with_project(services, tmp_path: Path) -> tuple[str, Path]:
    project = tmp_path / "project"
    project.mkdir()
    chat = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    return chat["id"], project


# --------------------------------------------------------------------------- #
# Per-hunk review
# --------------------------------------------------------------------------- #

def test_reject_hunk_restores_the_exact_original_text(api, tmp_path):
    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    app_py = project / "app.py"
    write_exact(app_py, ORIGINAL_APP)
    fake_turn(services, chat, {app_py: CHANGED_APP})

    assert {"changes", "hunks", "undo_turn", "diagnostics", "evidence"} <= set(api.get("/api/editor/capabilities").json()["features"])
    data = api.get(f"/api/editor/changes/{chat}").json()
    assert data["checkpoint"]["id"] == 1 and data["busy"] is False
    [entry] = data["files"]
    assert entry["relative"] == "app.py" and entry["status"] == "modified"
    assert entry["original"] == ORIGINAL_APP and entry["current"] == CHANGED_APP          # CR kept on both sides
    hunks = entry["hunks"]
    assert len(hunks) == 2 and all(h["status"] == "pending" for h in hunks) and data["pending"] == 2
    assert hunks[0]["removed"] == ["    return a + b\r\n"] and hunks[0]["added"] == ["    return b + a\r\n"]

    # Accept the first hunk: nothing changes on disk, the hunk is marked
    assert api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(app_py), "hunk_ids": [hunks[0]["id"]]}).json() == {"accepted": 1}
    assert read_exact(app_py) == CHANGED_APP
    listed = api.get(f"/api/editor/changes/{chat}").json()["files"][0]["hunks"]
    assert [h["status"] for h in listed] == ["accepted", "pending"]

    # Reject the second hunk (relative path accepted too): the original lines are back byte for byte
    response = api.post(f"/api/editor/changes/{chat}/reject", json={"path": "app.py", "hunk_id": hunks[1]["id"]})
    assert response.status_code == 200, response.text
    assert read_exact(app_py) == "def add(a, b):\r\n    return b + a\r\n\r\n\r\ndef sub(a, b):\r\n    return a - b"
    left = response.json()["file"]
    assert [h["id"] for h in left["hunks"]] == [hunks[0]["id"]] and left["hunks"][0]["status"] == "accepted"
    assert left["pending"] == 0

    # The same hunk again: refused (stale), the file is not touched
    again = api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(app_py), "hunk_id": hunks[1]["id"]})
    assert again.status_code == 409 and "refresh the review" in again.json()["detail"]
    # An explicit hunk that does not match the file: refused as well
    forged = {**hunks[0], "added": ["    return 42\r\n"]}
    assert api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(app_py), "hunk": forged}).status_code == 409

    # Reject the accepted hunk too: the whole file is the original again (no final newline, CRLF)
    assert api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(app_py), "hunk_id": hunks[0]["id"]}).status_code == 200
    assert read_exact(app_py) == ORIGINAL_APP
    assert api.get(f"/api/editor/changes/{chat}").json()["files"][0]["status"] == "unchanged"

    # The agent is told, and must read the file again before editing it
    notes = api.get(f"/api/editor/notes/{chat}").json()["notes"]
    assert len(notes) == 2 and all("REJECTED" in n and "app.py" in n for n in notes)
    assert "return abs(a - b)" in notes[0] and "return a - b" in notes[0]
    assert services.file_reads.problem_before_edit(chat, app_py)


def test_new_and_deleted_files_reject_all_and_undo(api, tmp_path):
    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    keep, gone, extra = project / "keep.py", project / "gone.py", project / "new.py"
    write_exact(keep, "x = 1\n")
    write_exact(gone, "y = 2\n")
    fake_turn(services, chat, {keep: "x = 10\n", gone: None, extra: "z = 3\n"})
    files = {f["relative"]: f for f in api.get(f"/api/editor/changes/{chat}").json()["files"]}
    assert (files["new.py"]["status"], files["gone.py"]["status"], files["keep.py"]["status"]) == ("added", "deleted", "modified")

    # Rejecting the only hunk of a new file deletes it; of a deleted file brings it back
    assert api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(extra), "hunk_id": files["new.py"]["hunks"][0]["id"]}).status_code == 200
    assert not extra.exists()
    assert api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(gone), "hunk_id": files["gone.py"]["hunks"][0]["id"]}).status_code == 200
    assert read_exact(gone) == "y = 2\n"
    # Reject all: every file of the turn as before
    assert api.post(f"/api/editor/changes/{chat}/reject", json={}).json()["restored"] == [str(keep.resolve())]
    assert read_exact(keep) == "x = 1\n"
    assert api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(keep)}).status_code == 409   # already original

    # A second turn, then undo it from VS Code: the restore point is applied and the agent is told
    fake_turn(services, chat, {keep: "x = 99\n"}, label="second turn")
    assert api.get(f"/api/editor/changes/{chat}").json()["checkpoint"]["label"] == "second turn"
    api.runner.is_busy = lambda conversation_id: True
    assert api.post(f"/api/editor/changes/{chat}/undo", json={"checkpoint": 2}).status_code == 409   # turn running
    assert api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(keep)}).status_code == 409
    api.runner.is_busy = lambda conversation_id: False
    assert api.post(f"/api/editor/changes/{chat}/undo", json={"checkpoint": 2}).json()["restored"] == [str(keep.resolve())]
    assert read_exact(keep) == "x = 1\n"
    assert any("UNDID the whole turn" in n for n in api.get(f"/api/editor/notes/{chat}").json()["notes"])
    assert api.post(f"/api/editor/changes/{chat}/undo", json={"checkpoint": 2}).status_code == 404
    # The review notes become ONE note for the next turn, then they are gone
    [note] = review.take_review_notes(services, chat)
    assert note.startswith("[Editor review]") and "read them again" in note
    assert review.take_review_notes(services, chat) == []


def test_editor_routes_are_for_the_owner_and_the_own_chats(api, tmp_path):
    services = api.services
    chat, _ = chat_with_project(services, tmp_path)
    remote = TestClient(api.app, client=("192.168.1.50", 40000))
    assert remote.get(f"/api/editor/changes/{chat}").status_code in (401, 403)
    assert api.get("/api/editor/changes/not-a-chat").status_code == 404
    empty = api.get(f"/api/editor/changes/{chat}").json()
    assert empty["checkpoint"] is None and empty["files"] == []
    assert api.get(f"/api/editor/changes/{chat}?checkpoint=7").status_code == 404
    assert api.get("/api/editor/context").status_code == 200                     # the old routes still work


# --------------------------------------------------------------------------- #
# Diagnostics and evidence feeds
# --------------------------------------------------------------------------- #

VERIFICATION_CARD = {
    "id": "v1", "kind": "verification", "name": "verification", "level": "standard", "status": "issues",
    "tests": {"ran": True, "ok": False, "passed": 3, "failed": 1, "after_last_change": True,
              "failing": ["tests/test_calc.py::test_div"], "regressions": ["tests/test_calc.py::test_add"],
              "pre_existing": ["tests/test_old.py::test_legacy"]},
    "static": {"problems": [{"tool": "ruff", "file": "calc.py", "line": 3, "code": "F401", "message": "unused import",
                             "severity": "warning"}]},
    "security": {"sast": [{"tool": "bandit", "rule": "B602", "file": "calc.py", "line": 9, "severity": "medium",
                           "message": "subprocess with shell=True", "blocking": True}],
                 "secrets": [{"rule": "aws", "description": "AWS key", "file": "conf.py", "line": 2, "masked": "AKIA****"},
                             {"rule": "x", "file": "ok.py", "line": 1, "allowed": True}]},
    "findings": [{"severity": "high", "message": "division by zero", "evidence": "b can be 0", "file": "calc.py",
                  "line": 7, "source": "reviewer"}, {"severity": "low", "message": "no file"}],
    "mutation": {"surviving": [{"file": "calc.py", "line": 8, "operator": "AOR", "mutation": "+ -> -"}]},
    "uncovered": ["calc.py:10-12"], "red_green": [{"test": "tests/test_calc.py::test_new", "status": "proven"}],
    "flaky": ["tests/test_net.py::test_slow"],
}


def test_diagnostics_feed_follows_the_latest_coding_turn(api, tmp_path):
    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    conversations = services.conversations
    conversations.add_message(chat, "user", "fix calc")
    answer = conversations.add_message(chat, "assistant", "Fixed.")
    conversations.append_attachment(answer["id"], VERIFICATION_CARD)

    data = api.get(f"/api/editor/diagnostics/{chat}").json()
    assert data["message_id"] == answer["id"] and data["status"] == "issues" and data["root"] == str(project)
    rows = [(Path(r["file"]).name, r["line"], r["severity"], r["source"]) for r in data["diagnostics"]]
    assert rows == [("calc.py", 3, "warning", "CarlEgid ruff"), ("calc.py", 9, "error", "CarlEgid security bandit"),
                    ("conf.py", 2, "error", "CarlEgid security"), ("calc.py", 7, "error", "CarlEgid review"),
                    ("calc.py", 8, "information", "CarlEgid mutation"), ("calc.py", 10, "hint", "CarlEgid coverage")]
    assert all(r["file"].startswith(str(project)) for r in data["diagnostics"])
    assert "b can be 0" in data["diagnostics"][3]["message"]

    # A chat turn about something else: the problems stay
    conversations.add_message(chat, "user", "what does calc do?")
    conversations.add_message(chat, "assistant", "It computes.")
    assert len(api.get(f"/api/editor/diagnostics/{chat}").json()["diagnostics"]) == 6
    # A later coding turn without verification card: cleared
    conversations.add_message(chat, "user", "change more")
    later = conversations.add_message(chat, "assistant", "Changed.")
    conversations.append_attachment(later["id"], {"id": "d2", "kind": "delivery_report", "name": "delivery_report", "files": []})
    assert api.get(f"/api/editor/diagnostics/{chat}").json() == {
        "message_id": None, "card_id": None, "status": None, "root": str(project), "diagnostics": []}


def test_evidence_feed_has_per_test_results(api, tmp_path):
    from engine.agents.runs.task_store import TaskRecorder
    from engine.coding.verification.evidence import EvidenceLog, RunRecord

    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    store = services.task_store
    run_id = store.begin_run(chat, None, request_text="fix calc")
    recorder = TaskRecorder(store, run_id, chat)
    log = EvidenceLog()
    log.record(RunRecord(kind="test", source="impact", command="pytest", framework="pytest",
                         passed=["tests/test_calc.py::test_add", "tests/test_calc.py::test_div"],
                         failed=["tests/test_calc.py::test_mul"], exit_code=1))
    log.record(RunRecord(kind="test", source="final", command="pytest", framework="pytest",
                         passed=["tests/test_calc.py::test_mul"], failed=["tests/test_calc.py::test_div"],
                         skipped=["tests/test_calc.py::test_slow"], exit_code=1))
    loop = SimpleNamespace(verification=SimpleNamespace(evidence=log, last_report=None, fix_rounds=0), modified_files=[])
    recorder.checkpoint(loop)
    recorder.finish("finished", loop=loop)
    events = [e for e in store.events(run_id) if e["kind"] == "test"]
    assert events[0]["results"]["failed"] == ["tests/test_calc.py::test_mul"] and events[1]["framework"] == "pytest"

    conversations = services.conversations
    conversations.add_message(chat, "user", "fix calc")
    answer = conversations.add_message(chat, "assistant", "Done.")
    conversations.append_attachment(answer["id"], VERIFICATION_CARD)
    data = api.get(f"/api/editor/evidence/{chat}").json()
    assert data["run_id"] == run_id and len(data["runs"]) == 2 and data["runs"][1]["has_results"]
    tests = {t["id"]: t for t in data["tests"]}
    assert tests["tests/test_calc.py::test_add"]["status"] == "passed"
    assert tests["tests/test_calc.py::test_mul"]["status"] == "passed"               # the later run wins
    assert tests["tests/test_calc.py::test_div"]["status"] == "failed"
    assert tests["tests/test_calc.py::test_slow"]["status"] == "skipped"
    assert tests["tests/test_calc.py::test_add"]["flags"] == ["regression"]
    assert tests["tests/test_old.py::test_legacy"]["flags"] == ["pre_existing"]
    assert tests["tests/test_calc.py::test_new"]["flags"] == ["proven"]
    assert tests["tests/test_net.py::test_slow"]["flags"] == ["flaky"]
    assert tests["tests/test_calc.py::test_div"]["file"] == "tests/test_calc.py"
    assert tests["tests/test_calc.py::test_div"]["path"] == str(project / "tests/test_calc.py")
    assert data["summary"]["failed"] == 1
    # Another chat sees nothing
    (tmp_path / "other").mkdir()
    other, _ = chat_with_project(services, tmp_path / "other")
    assert api.get(f"/api/editor/evidence/{other}").json()["tests"] == []


# --------------------------------------------------------------------------- #
# Multi-turn chat: turn 1 edits two files, one hunk is rejected, turn 2 sees the corrected state
# --------------------------------------------------------------------------- #

class ScriptedModel:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls: list[list[dict]] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.calls.append([dict(m) for m in messages])
        script = self.scripts.pop(0) if self.scripts else [{"message": {"content": "Done."}, "done": True}]

        async def stream():
            for chunk in script:
                yield chunk
        return stream()


def offline(services, scripts, tools):
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    scripted = ScriptedModel(scripts)

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return list(tools)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = scripted
    services.ollama.embed = nothing
    return scripted


def call(name, arguments):
    return [{"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}]


def final(text):
    return [{"message": {"content": text}, "done": True, "prompt_eval_count": 100, "eval_count": 20,
             "eval_duration": 1_000_000_000, "done_reason": "stop"}]


def sse_events(text: str) -> list[dict]:
    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]


def test_multi_turn_chat_with_a_rejected_hunk(api, tmp_path):
    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    app_py, util_py = project / "app.py", project / "util.py"
    original_app = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
    write_exact(app_py, original_app)
    write_exact(util_py, "VALUE = 1\n")
    new_app = "def add(a, b):\n    return b + a\n\n\ndef sub(a, b):\n    return abs(a - b)\n"
    tools = [services.tools.get("read_file"), services.tools.get("write_file")]
    scripted = offline(services, [
        call("read_file", {"path": "app.py"}),
        call("read_file", {"path": "util.py"}),
        call("write_file", {"path": "app.py", "content": new_app}),
        call("write_file", {"path": "util.py", "content": "VALUE = 2\n"}),
        final("I changed add, sub and VALUE."),
        call("read_file", {"path": "app.py"}),
        final("sub is back to a - b, add keeps b + a."),
    ], tools)

    def turn(text):
        response = api.post("/api/chat", json={"conversation_id": chat, "message": text, "model": MODEL, "effort": "fast",
                                               "language": "en", "verification": "off"})
        assert response.status_code == 200
        events = sse_events(response.text)
        assert not [e for e in events if e["type"] == "error"], events
        return events

    first = turn("In app.py swap the operands of add and make sub return the absolute value; set VALUE to 2 in util.py")
    assert any(e["type"] == "attachment" and e["file"].get("kind") == "delivery_report" for e in first)
    assert read_exact(app_py) == new_app and read_exact(util_py) == "VALUE = 2\n"

    # The review in VS Code: two files, app.py with two hunks; the sub hunk is rejected
    data = api.get(f"/api/editor/changes/{chat}").json()
    files = {f["relative"]: f for f in data["files"]}
    assert set(files) == {"app.py", "util.py"} and data["pending"] == 3
    sub_hunk = next(h for h in files["app.py"]["hunks"] if "abs" in "".join(h["added"]))
    rejected = api.post(f"/api/editor/changes/{chat}/reject", json={"path": str(app_py), "hunk_id": sub_hunk["id"],
                                                                     "reason": "keep sub signed"})
    assert rejected.status_code == 200, rejected.text
    corrected = "def add(a, b):\n    return b + a\n\n\ndef sub(a, b):\n    return a - b\n"
    assert read_exact(app_py) == corrected and read_exact(util_py) == "VALUE = 2\n"
    assert api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(util_py)}).json() == {"accepted": 1}

    # Turn 2: the model receives the review note and reads the corrected file
    second = turn("Check app.py again")
    calls_turn2 = scripted.calls[5:]
    first_prompt = "\n".join(str(m.get("content")) for m in calls_turn2[0])
    assert "[Editor review]" in first_prompt and "REJECTED one of your changes in app.py" in first_prompt
    assert "keep sub signed" in first_prompt and "return abs(a - b)" in first_prompt
    read_result = [m for m in calls_turn2[1] if m.get("role") == "tool"][-1]           # the read of turn 2
    assert "return b + a" in read_result["content"] and "return a - b" in read_result["content"]
    assert "abs(" not in read_result["content"]
    assert api.get(f"/api/editor/notes/{chat}").json()["notes"] == []               # consumed by turn 2
    assert second[-1]["type"] == "done"

    # The history (with the delivery card attachment) still loads, and the review shows turn 1's state
    messages = api.get(f"/api/conversations/{chat}").json()["messages"]
    assert messages[-1]["content"].startswith("sub is back")
    after = {f["relative"]: f for f in api.get(f"/api/editor/changes/{chat}").json()["files"]}
    assert [h["status"] for h in after["util.py"]["hunks"]] == ["accepted"] and len(after["app.py"]["hunks"]) == 1


# --------------------------------------------------------------------------- #
# The extension itself (Node, no VS Code needed)
# --------------------------------------------------------------------------- #

def extension_scripts() -> list[Path]:
    return sorted(p for p in EXTENSION_DIR.rglob("*.js") if "node_modules" not in p.parts)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_extension_scripts_are_valid_javascript():
    scripts = extension_scripts()
    assert len(scripts) >= 15
    for script in scripts:
        result = subprocess.run([NODE, "--check", str(script)], capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, f"{script.name}: {result.stderr}"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_extension_node_test_suite():
    tests = sorted(str(p) for p in (EXTENSION_DIR / "test").glob("*.test.js"))
    assert len(tests) >= 7
    result = subprocess.run([NODE, "--test", *tests], capture_output=True, text=True, timeout=300, cwd=EXTENSION_DIR)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]
    assert "# fail 0" in result.stdout


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_hunk_ids_are_the_same_in_python_and_javascript():
    cases = [("a\nb\nc\nd\ne\n", "a\nB\nc\nd\nE\nf\n"), (None, "x\ny"), ("x\r\ny\r\n", None),
             ("é\n€\n", "é\n€\n😀\n"), ("1\n2\n3\n", "0\n1\n3\n4\n")]
    script = ("const H = require('./lib/hunks.js'); const cases = JSON.parse(process.argv[1]);"
              "console.log(JSON.stringify(cases.map(([a, b]) => H.computeHunks(a, b))));")
    result = subprocess.run([NODE, "-e", script, json.dumps(cases)], capture_output=True, text=True, timeout=60,
                            cwd=EXTENSION_DIR)
    assert result.returncode == 0, result.stderr
    javascript = json.loads(result.stdout)
    for (original, current), js_hunks in zip(cases, javascript):
        python_hunks = review.compute_hunks(original, current)
        assert js_hunks == python_hunks, (original, current)


def test_extension_manifest_and_localization():
    manifest = json.loads((EXTENSION_DIR / "package.json").read_text(encoding="utf-8"))
    version = tuple(int(part) for part in manifest["version"].split("."))          # compared as numbers: 0.10 > 0.2
    assert manifest["main"] == "./extension.js" and version >= (0, 2, 0)
    commands = {c["command"] for c in manifest["contributes"]["commands"]}
    assert {"carlegid.ask", "carlegid.newChat", "carlegid.openInBrowser", "carlegid.openChat", "carlegid.verifyWorkspace",
            "carlegid.openRunPage", "carlegid.review.rejectHunk", "carlegid.review.undoTurn"} <= commands
    # The shield button in the editor title bar (like Claude's): CarlEgid's own icon; since G:001.0017 every press opens
    # one more chat in a panel of its own (carlegid.newChatPanel), also on the chat panels
    [button] = [m for m in manifest["contributes"]["menus"]["editor/title"] if m["command"] == "carlegid.newChatPanel"]
    assert button["group"].startswith("navigation") and "config.carlegid.editorTitleButton" in button["when"]
    [open_chat] = [c for c in manifest["contributes"]["commands"] if c["command"] == "carlegid.newChatPanel"]
    for theme in ("light", "dark"):
        icon = EXTENSION_DIR / open_chat["icon"][theme]
        assert icon.is_file() and "<svg" in icon.read_text(encoding="utf-8")
    assert manifest["contributes"]["configuration"]["properties"]["carlegid.editorTitleButton"]["default"] is True
    for language in ("", ".it", ".de", ".es", ".fr", ".pt-br", ".ru", ".ja", ".zh-cn"):
        assert (EXTENSION_DIR / f"package.nls{language}.json").is_file()
        assert json.loads((EXTENSION_DIR / f"package.nls{language}.json").read_text(encoding="utf-8"))["config.editorTitleButton"]
    for language in ("it", "de", "es", "fr", "pt", "ru", "ja", "zh"):
        assert (EXTENSION_DIR / "l10n" / f"{language}.json").is_file()
    # No network beyond the configured engine: no other address in the extension's code
    for script in extension_scripts():
        if "test" in script.parts:
            continue
        if script.name == "highlight.min.js":
            # The vendored highlight.js (the same file as interface/vendor): its only addresses are links inside
            # deprecation messages, it makes no request
            assert "fetch(" not in script.read_text(encoding="utf-8") and "XMLHttpRequest" not in script.read_text(encoding="utf-8")
            continue
        for address in ("https://", "http://"):
            for line in script.read_text(encoding="utf-8").splitlines():
                if address in line:
                    assert "127.0.0.1" in line, f"{script.name}: {line.strip()}"


def test_install_script_copies_the_whole_extension(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path), "CARLEGID_VSCODE_CLI": ""}
    script = PROJECT_ROOT / "scripts" / "install" / "install_vscode_extension.sh"
    version = json.loads((EXTENSION_DIR / "package.json").read_text())["version"]
    extensions = tmp_path / ".vscode" / "extensions"
    extensions.mkdir(parents=True)
    # An earlier removal's mark would keep VS Code from loading the copied folder
    (extensions / ".obsolete").write_text(json.dumps({f"carlegid.carlegid-vscode-{version}": True, "other.x-1": True}))
    result = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads((extensions / ".obsolete").read_text()) == {"other.x-1": True}
    target = extensions / f"carlegid.carlegid-vscode-{version}"
    for name in ("package.json", "extension.js", "package.nls.it.json", "src/chat_panel.js", "lib/hunks.js",
                 "media/chat.js", "media/chat.css", "l10n/it.json", "README.md"):
        assert (target / name).is_file(), name
    assert not (target / "test").exists()
    removed = subprocess.run(["bash", str(script), "--remove"], capture_output=True, text=True, env=env, timeout=60)
    assert removed.returncode == 0 and not target.exists()


def test_install_script_installs_a_vsix_through_the_code_command(tmp_path):
    """With the `code` command the script hands VS Code a packed .vsix (a copied folder is ignored by 1.143)."""
    log = tmp_path / "calls.txt"
    fake = tmp_path / "fake-code"
    fake.write_text('#!/usr/bin/env bash\necho "$@" >> "$CALLS"\n'
                    'if [ "$1" = "--install-extension" ]; then cp "$2" "$CALLS.vsix"; fi\n')
    fake.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "CARLEGID_VSCODE_CLI": str(fake), "CALLS": str(log)}
    script = PROJECT_ROOT / "scripts" / "install" / "install_vscode_extension.sh"
    result = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, timeout=60)
    assert result.returncode == 0, result.stderr
    calls = log.read_text().splitlines()
    assert calls[0] == "--uninstall-extension carlegid.carlegid-vscode"
    assert calls[1].startswith("--install-extension ") and calls[1].endswith(".vsix --force")
    package = json.loads((EXTENSION_DIR / "package.json").read_text())
    with zipfile.ZipFile(f"{log}.vsix") as archive:
        names = set(archive.namelist())
        manifest = archive.read("extension.vsixmanifest").decode()
    assert {"[Content_Types].xml", "extension/package.json", "extension/extension.js", "extension/media/chat.js",
            "extension/l10n/it.json"} <= names
    assert not any(name.startswith("extension/test/") for name in names)
    assert f'Id="{package["name"]}" Version="{package["version"]}" Publisher="{package["publisher"]}"' in manifest
