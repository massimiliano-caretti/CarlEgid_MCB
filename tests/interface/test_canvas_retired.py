"""
The old canvas off in the interface (interface/js/components/canvas_retired.js, docs/ARTIFACTS.md §9), in node: a
canvas document's preview is retired only with the config's canvas_documents false; it opens the artifact the engine
names, and the old editor when there is none or the request fails.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_a_canvas_document_opens_its_artifact_and_falls_back_to_the_old_editor():
    out = run_node(r"""
const { canvasRetired, openRetiredDocument } = await import("__JS__/components/canvas_retired.js");
const preview = { preview_kind: "document", document_id: "d1", title: "Notes" };
const opened = [], fallbacks = [];
const client = (answer) => ({ canvasDocument: async (id) => { if (answer instanceof Error) throw answer; return { id, ...answer }; } });
const open = (c, id) => { opened.push(id); };
const done = await openRetiredDocument(client({ artifact_id: "art9" }), preview, () => fallbacks.push("a"), open);
const none = await openRetiredDocument(client({ artifact_id: null }), preview, () => fallbacks.push("b"), open);
const failed = await openRetiredDocument(client(new Error("404")), preview, () => fallbacks.push("c"), open);
console.log(JSON.stringify({ done, none, failed, opened, fallbacks,
  off: canvasRetired(preview, { canvas_documents: false }), on: canvasRetired(preview, { canvas_documents: true }),
  unknown: canvasRetired(preview, {}), legacy: canvasRetired({ ...preview, legacy: true }, { canvas_documents: false }),
  other: canvasRetired({ preview_kind: "diagram", document_id: "d1" }, { canvas_documents: false }) }));
""")
    assert out["done"] is True and out["none"] is False and out["failed"] is False
    assert out["opened"] == ["art9"] and out["fallbacks"] == ["b", "c"]
    assert out["off"] is True and out["on"] is False and out["unknown"] is False
    assert out["legacy"] is False and out["other"] is False
