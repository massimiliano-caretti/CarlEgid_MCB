"""
The chat export in the interface (interface/js/components/chat_export_dialog.js, UNS-16), driven in node with the
fake DOM: the dialog offers Markdown, JSON, HTML, JSONL, PDF and the typeset PDF with "include the earlier versions";
a download asks for the versions only when ticked and passes the interface language; the file keeps the engine's
name (a non-Latin title through filename*); a failure is a toast; the sidebar's chat menu keeps its Markdown and
JSON items and gains "Export..."; every new string is in every catalogue.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.interface.test_review_interface import needs_node, run_node

INTERFACE = Path(__file__).resolve().parents[2] / "interface"

PRELUDE = """
const fetched = [];
const downloads = [];
globalThis.URL.createObjectURL = () => "blob:x";
globalThis.URL.revokeObjectURL = () => {};
const realEl = document.createElement.bind(document);
document.createElement = (tag) => {
  const node = realEl(tag);
  if (tag === "a") node.click = () => downloads.push(node.getAttribute ? node.getAttribute("download") : node.download);
  return node;
};
globalThis.fetch = async (url) => {
  fetched.push(url);
  return { ok: true, blob: async () => "data",
           headers: { get: () => "attachment; filename=\\"chat.html\\"; filename*=UTF-8''%E6%97%A5%E6%9C%AC.html" } };
};
const client = { exportUrl: (id, format, query = "") => `/api/conversations/${id}/export?format=${format}${query}` };
"""


@needs_node
def test_the_dialog_offers_every_format_and_the_versions_only_when_ticked():
    out = run_node(PRELUDE + """
const { openExportDialog, exportFileName } = await import("__JS__/components/chat_export_dialog.js");
const walkAll = (node, found = []) => { found.push(node); (node.children || []).forEach((c) => walkAll(c, found)); return found; };
openExportDialog(client, "c1");
let nodes = walkAll(document.body);
const buttons = nodes.filter((n) => n.tagName === "BUTTON" && n._cls?.has("button")).map((n) => n.textContent);
const box = nodes.find((n) => n.tagName === "INPUT" && n.getAttribute("type") === "checkbox");
nodes.find((n) => n.tagName === "BUTTON" && n.textContent === "HTML").dispatchEvent({ type: "click" });
await new Promise((resolve) => setTimeout(resolve, 0));
openExportDialog(client, "c1");
nodes = walkAll(document.body);
const box2 = nodes.filter((n) => n.tagName === "INPUT" && n.getAttribute("type") === "checkbox").pop();
box2.checked = true;
nodes.filter((n) => n.tagName === "BUTTON" && n.textContent === "JSONL").pop().dispatchEvent({ type: "click" });
await new Promise((resolve) => setTimeout(resolve, 0));
console.log(JSON.stringify({ buttons, box: Boolean(box), fetched, downloads,
  plain: exportFileName('attachment; filename="My chat.md"', "c1", "md"), none: exportFileName("", "c1", "pdf_latex") }));
""")
    assert out["buttons"][-6:] == ["Markdown", "JSON", "HTML", "JSONL", "PDF", "PDF (typeset)"] and out["box"]
    assert out["fetched"][0] == "/api/conversations/c1/export?format=html&lang=en"
    assert out["fetched"][1] == "/api/conversations/c1/export?format=jsonl&versions=true&lang=en"
    assert out["downloads"][0] == "日本.html"
    assert out["plain"] == "My chat.md" and out["none"] == "chat-c1.pdf"


@needs_node
def test_a_failed_export_is_a_toast():
    out = run_node(PRELUDE + """
globalThis.fetch = async () => ({ ok: false, json: async () => ({ detail: "PDF export needs Google Chrome" }) });
const { downloadExport } = await import("__JS__/components/chat_export_dialog.js");
const done = await downloadExport(client, "c1", "pdf");
const text = (node) => [node.textContent || "", ...(node.children || []).map(text)].join(" ");
console.log(JSON.stringify({ done, toasts: text(document.body) }));
""")
    assert out["done"] is False and "PDF export needs Google Chrome" in out["toasts"]


@needs_node
def test_the_sidebar_menu_keeps_markdown_and_json_and_adds_export():
    out = run_node("""
for (const id of ["conversation-list", "chat-search", "new-chat", "sidebar-close", "sidebar-open", "show-archived", "app"]) mount(id);
const { Sidebar } = await import("__JS__/components/sidebar.js");
const sidebar = new Sidebar({ conversations: async () => [] }, { onSelect() {}, onNewChat() {}, onDeleted() {}, onShare() {} });
const anchor = document.createElement("button");
anchor.getBoundingClientRect = () => ({ bottom: 0, left: 0, right: 0 });
globalThis.innerHeight = 800;
sidebar.openItemMenu({ id: "c1", title: "t" }, anchor, document.createElement("div"));
const menu = document.body.children.find((n) => n._cls?.has("context-menu"));
console.log(JSON.stringify({ items: menu.children.map((b) => b.textContent) }));
""")
    labels = " | ".join(out["items"])
    assert "Export as Markdown" in labels and "Export as JSON" in labels and "Export..." in labels


def test_every_new_string_is_in_every_catalogue():
    keys = ["HTML", "JSONL", "PDF (typeset)", "Include the earlier versions of the answers",
            "Markdown is readable, JSON is complete (every message and tool call), HTML is one page that opens "
            "offline, JSONL has one message per line (for training or analysis), PDF is for printing.",
            "Exported from CarlEgid on {date}", "Earlier version {number} of the answer", "Uses the tool {name}",
            "{name} ({size}): not embedded, over the {limit} limit of an export"]
    for code in ("it", "fr", "es", "de", "pt", "ru", "zh", "ja"):
        catalog = json.loads((INTERFACE / "i18n" / f"{code}.json").read_text(encoding="utf-8"))
        assert all(catalog.get(key) for key in keys), code
