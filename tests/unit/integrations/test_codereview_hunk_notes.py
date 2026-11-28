"""
A note on a KEPT hunk (engine/integrations/editor_review.py accept(note=...), POST /api/editor/changes/{chat}/accept
with "note"): the change stays, the comment reaches the agent at its next turn with the lines it is about.

  - an acceptance without a note leaves no note and answers as before;
  - one hunk / a whole file / everything, an already accepted hunk can be commented too;
  - multi-turn ChatRunner: turn 2 receives "[Editor review] ... KEPT ... comment: ..." and the file is unchanged;
  - the web changes panel sends the note ("Keep with a note"); the VS Code CodeLens asks for it (fake vscode).
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.integrations import editor_review as review
from tests.unit.integrations.test_vscode_extension import (  # noqa: F401  (api is a fixture)
    EXTENSION_DIR, MODEL, api, call, chat_with_project, fake_turn, final, offline, read_exact, sse_events, write_exact,
)

NODE = shutil.which("node")
ORIGINAL = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
CHANGED = "def add(a, b):\n    return b + a\n\n\ndef sub(a, b):\n    return abs(a - b)\n"


def test_accept_with_and_without_a_note(api, tmp_path):
    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    app_py = project / "app.py"
    write_exact(app_py, ORIGINAL)
    fake_turn(services, chat, {app_py: CHANGED})
    hunks = api.get(f"/api/editor/changes/{chat}").json()["files"][0]["hunks"]
    assert "hunk_notes" in api.get("/api/editor/capabilities").json()["features"]

    plain = api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(app_py), "hunk_ids": [hunks[0]["id"]]})
    assert plain.json() == {"accepted": 1}                                  # as before
    assert api.get(f"/api/editor/notes/{chat}").json()["notes"] == []
    blank = api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(app_py), "hunk_ids": [hunks[1]["id"]],
                                                                 "note": "   "})
    assert blank.json() == {"accepted": 1}                                  # an empty note is no note

    # an already accepted hunk can be commented: the change stays on disk
    noted = api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(app_py), "hunk_ids": [hunks[1]["id"]],
                                                                 "note": "keep this,\n but rename sub to difference"})
    assert noted.json() == {"accepted": 0, "noted": True}
    assert read_exact(app_py) == CHANGED
    [note] = api.get(f"/api/editor/notes/{chat}").json()["notes"]
    assert note.startswith("- KEPT your change in app.py (lines 6-6), with a comment of the user")
    assert "comment: keep this, but rename sub to difference" in note and "| " + "    return abs(a - b)" in note

    api.post(f"/api/editor/changes/{chat}/accept", json={"path": "app.py", "note": "whole file ok"})
    api.post(f"/api/editor/changes/{chat}/accept", json={"note": "x" * 2000})
    notes = api.get(f"/api/editor/notes/{chat}").json()["notes"]
    assert notes[1].startswith("- KEPT your changes to app.py, with a comment") and "whole file ok" in notes[1]
    assert notes[2].startswith("- KEPT all your changes of that turn")
    assert len(notes[2]) < review.MAX_COMMENT_CHARS + 200                   # the comment is capped
    [taken] = review.take_review_notes(services, chat)
    assert taken.startswith("[Editor review]") and "KEPT your change in app.py" in taken
    # a stale hunk is still refused, with or without a note
    stale = api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(app_py), "hunk_ids": ["deadbeef"],
                                                                 "note": "hi"})
    assert stale.status_code == 409 and review.pending_notes(services, chat) == []


def test_multi_turn_chat_with_a_kept_hunk_note(api, tmp_path):
    services = api.services
    chat, project = chat_with_project(services, tmp_path)
    app_py = project / "app.py"
    write_exact(app_py, ORIGINAL)
    tools = [services.tools.get("read_file"), services.tools.get("write_file")]
    scripted = offline(services, [
        call("read_file", {"path": "app.py"}),
        call("write_file", {"path": "app.py", "content": CHANGED}),
        final("I changed add and sub."),
        final("I will rename sub."),
    ], tools)

    def turn(text):
        response = api.post("/api/chat", json={"conversation_id": chat, "message": text, "model": MODEL, "effort": "fast",
                                               "language": "en", "verification": "off"})
        assert response.status_code == 200
        events = sse_events(response.text)
        assert not [e for e in events if e["type"] == "error"], events
        return events

    turn("Swap the operands of add and make sub return the absolute value")
    assert read_exact(app_py) == CHANGED
    hunks = api.get(f"/api/editor/changes/{chat}").json()["files"][0]["hunks"]
    sub_hunk = next(h for h in hunks if "abs" in "".join(h["added"]))
    kept = api.post(f"/api/editor/changes/{chat}/accept", json={"path": str(app_py), "hunk_ids": [sub_hunk["id"]],
                                                                "note": "keep this, but rename sub to difference"})
    assert kept.json() == {"accepted": 1, "noted": True}
    calls_before = len(scripted.calls)
    turn("Go on")
    prompt = "\n".join(str(m.get("content")) for m in scripted.calls[calls_before])
    assert "[Editor review]" in prompt and "KEPT your change in app.py" in prompt
    assert "keep this, but rename sub to difference" in prompt and "return abs(a - b)" in prompt
    assert read_exact(app_py) == CHANGED                                    # kept: nothing restored
    assert api.get(f"/api/editor/notes/{chat}").json()["notes"] == []      # consumed by turn 2
    status = {h["id"]: h["status"] for h in api.get(f"/api/editor/changes/{chat}").json()["files"][0]["hunks"]}
    assert status[sub_hunk["id"]] == "accepted"


needs_node = pytest.mark.skipif(NODE is None, reason="node not available")


@needs_node
def test_web_changes_panel_keeps_a_hunk_with_a_note():
    from tests.interface.test_review_interface import run_node

    out = run_node("""
const { ChangesPanel } = await import("__JS__/components/changes_panel.js");
const calls = [];
let accepted = false;
const hunk = () => ({ id: "h1", old_start: 1, old_lines: 1, new_start: 1, new_lines: 1, removed: ["a\\n"], added: ["b\\n"],
  status: accepted ? "accepted" : "pending" });
const client = {
  editorChanges: async () => ({ checkpoint: { id: 2, label: "t" }, pending: accepted ? 0 : 1, files: [{ path: "/p/a.py",
    relative: "a.py", status: "modified", added: 1, removed: 1, pending: accepted ? 0 : 1, hunks: [hunk()] }] }),
  acceptChanges: async (id, body) => { calls.push([id, body]); accepted = true; return { accepted: 1, noted: Boolean(body.note) }; },
};
const panel = new ChangesPanel(client, () => "chat-A");
await panel.open();
const layer = document.getElementById("dialog-layer");
buttonWithText(layer, "Keep with a note").click();
await tick();
const input = walk(layer).filter((n) => n.tagName === "INPUT").at(-1);
input.value = "keep, but rename b";
walk(layer).filter((n) => n.tagName === "BUTTON" && n.textContent === "Keep with a note").at(-1).click();
await tick(); await tick(); await tick();
const afterNote = Boolean(buttonWithText(layer, "Add a note"));
console.log(JSON.stringify({ calls, afterNote }));
""")
    assert out["calls"] == [["chat-A", {"path": "/p/a.py", "hunk_ids": ["h1"], "checkpoint": 2, "note": "keep, but rename b"}]]
    assert out["afterNote"] is True                                          # an accepted hunk offers "Add a note"


@needs_node
def test_vscode_codelens_keep_with_a_note():
    """integrations/vscode-carlegid/test/codereview_i121_hunk_notes.test.js under node --test (fake vscode)."""
    script = EXTENSION_DIR / "test" / "codereview_i121_hunk_notes.test.js"
    completed = subprocess.run([NODE, "--test", str(script)], capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stdout + completed.stderr
