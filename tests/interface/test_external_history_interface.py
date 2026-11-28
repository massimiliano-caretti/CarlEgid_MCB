"""
Settings > Import from Claude Code / Cursor > Chat history (interface/js/components/external_history.js): nothing is
read before its button; the list shows every session with its source, project and message count, a box only for the
ones not imported yet; nothing is sent without a ticked session; the import sends exactly the ticked sessions with
their digests and draws the answer's list, with the skipped ones named.
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node

VIEW = """
const history = { total: 3, problems: ["Cursor broken/state.vscdb could not be read: file is not a database"],
  sessions: [
    { id: "claude_code:s1", source: "claude_code", project: "~/proj", title: "Fix the parser",
      started: "2026-10-19T14:14:13+00:00", updated: "2026-10-19T14:16:30+00:00", messages: 6, digest: "d1", conversation_id: "" },
    { id: "cursor:chat:t1", source: "cursor", project: "~/app", title: "Rename the module",
      started: "", updated: "", messages: 2, digest: "d2", conversation_id: "" },
    { id: "claude_code:s0", source: "claude_code", project: "~/old", title: "Old chat",
      started: "", updated: "", messages: 4, digest: "d0", conversation_id: "c0" },
  ] };
const after = { ...history, sessions: history.sessions.map((s) => s.id === "claude_code:s1" ? { ...s, conversation_id: "c1" } : s) };
const calls = [];
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (url.endsWith("/apply")) return { imported: [{ id: "claude_code:s1", conversation_id: "c1", title: "Fix the parser" }],
    skipped: ["Rename the module: changed since the preview"], history: after };
  return history;
} };
const boxes = (root) => walk(root).filter((n) => n.tagName === "INPUT");
const tickBox = (box) => { box.checked = true; box.dispatchEvent({ type: "change", target: box }); };
"""


@needs_node
def test_nothing_is_read_before_the_button_and_the_list_shows_every_session():
    out = run_node(VIEW + """
const { renderExternalHistory } = await import("__JS__/components/external_history.js");
const body = document.createElement("div");
renderExternalHistory(body, client);
const before = calls.length;
buttonWithText(body, "Show the chat sessions").click();
await tick(); await tick();
console.log(JSON.stringify({ before, text: body.textContent, boxes: boxes(body).length, calls }));
""")
    assert out["before"] == 0 and out["calls"] == [{"url": "/api/import/external/history", "method": "GET", "body": None}]
    for part in ("Fix the parser", "~/proj", "6 messages", "Claude Code", "Cursor", "already imported", "Left out",
                 "file is not a database", "Import the selected sessions", "Select all not imported"):
        assert part in out["text"], part
    assert out["boxes"] == 2                                                    # none for the imported one


@needs_node
def test_only_the_ticked_sessions_are_sent_and_the_answer_is_drawn():
    out = run_node(VIEW + """
const { renderExternalHistory } = await import("__JS__/components/external_history.js");
const body = document.createElement("div");
renderExternalHistory(body, client);
buttonWithText(body, "Show the chat sessions").click();
await tick(); await tick();
buttonWithText(body, "Import the selected sessions").click();
await tick();
const sentWithout = calls.length;
tickBox(boxes(body)[0]);
buttonWithText(body, "Import the selected sessions").click();
await tick(); await tick();
console.log(JSON.stringify({ sentWithout, calls, text: body.textContent, boxes: boxes(body).length,
  toast: document.getElementById("toast-layer").textContent }));
""")
    assert out["sentWithout"] == 1                                              # no box ticked: nothing sent
    assert out["calls"][1] == {"url": "/api/import/external/history/apply", "method": "POST",
                               "body": {"sessions": [{"id": "claude_code:s1", "digest": "d1"}]}}
    assert "changed since the preview" in out["text"] and out["boxes"] == 1
    assert "Imported 1 chats" in out["toast"]


@needs_node
def test_select_all_ticks_every_session_not_imported():
    out = run_node(VIEW + """
const { renderExternalHistory } = await import("__JS__/components/external_history.js");
const body = document.createElement("div");
renderExternalHistory(body, client);
buttonWithText(body, "Show the chat sessions").click();
await tick(); await tick();
buttonWithText(body, "Select all not imported").click();
buttonWithText(body, "Import the selected sessions").click();
await tick(); await tick();
console.log(JSON.stringify({ sent: calls[1].body }));
""")
    assert out["sent"] == {"sessions": [{"id": "claude_code:s1", "digest": "d1"}, {"id": "cursor:chat:t1", "digest": "d2"}]}
