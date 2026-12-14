"""
The old canvas documents in the interface (interface/js/components/canvas_retired.js, docs/ARTIFACTS.md §9; the
canvas editor was removed 2026-12-14), in node: a canvas document's preview opens the document artifact the engine
names (GET /api/artifacts/canvas/{id}); none, or a failed request, says the document is not found.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_a_canvas_document_opens_its_artifact_or_says_it_is_not_found():
    out = run_node(r"""
const { isCanvasDocument, openRetiredDocument } = await import("__JS__/components/canvas_retired.js");
const preview = { preview_kind: "document", document_id: "d1", title: "Notes" };
const opened = [], notices = [];
const asked = [];
const client = (answer) => ({ request: async (path) => { asked.push(path); if (answer instanceof Error) throw answer; return answer; } });
const open = (c, id) => { opened.push(id); };
const notify = (text) => { notices.push(text); };
const done = await openRetiredDocument(client({ artifact_id: "art9" }), preview, open, notify);
const none = await openRetiredDocument(client({ artifact_id: null }), preview, open, notify);
const failed = await openRetiredDocument(client(new Error("404")), preview, open, notify);
console.log(JSON.stringify({ done, none, failed, opened, notices, asked,
  document: isCanvasDocument(preview), other: isCanvasDocument({ preview_kind: "diagram", document_id: "d1" }),
  bare: isCanvasDocument({ preview_kind: "document" }) }));
""")
    assert out["done"] is True and out["none"] is False and out["failed"] is False
    assert out["opened"] == ["art9"] and out["notices"] == ["Document not found"] * 2
    assert out["asked"] == ["/api/artifacts/canvas/d1"] * 3
    assert out["document"] is True and out["other"] is False and out["bare"] is False
