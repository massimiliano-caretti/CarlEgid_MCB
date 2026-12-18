"""
SR26-31 in the memory panel (interface/js/components/memory_panel.js): every memory shows where it came from as a small
label (saved by you, saved by CarlEgid, from a document, imported, origin unknown: a memory of before, or one without
the field, is "unknown"); a memory read in a document and not confirmed is a warning, and its Confirm row says it was
read in a document and is not verified. Every label is in the Italian catalog.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.interface.test_review_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
LABELS = ("Saved by you", "Saved by CarlEgid", "From a document", "Imported", "Origin unknown",
          "Where this memory came from", "CarlEgid read this in a document: it is not verified. Is it right?")


@needs_node
def test_each_memory_shows_its_origin_and_a_document_one_asks_to_be_verified():
    out = run_node("""
const { MemoryPanel } = await import("__JS__/components/memory_panel.js");
const panel = new MemoryPanel({});
const base = { type: "user", name: "a", description: "a", content: "c", updated_at: new Date().toISOString(),
               use_count: 0, confirmed: 1 };
const shown = (memory) => {
  const item = panel.memoryItem(memory, () => {}, null, null);
  const nodes = walk(item);
  const label = nodes.find((n) => n.matches?.("span.memory-origin"));
  const decision = nodes.find((n) => n.matches?.("div.memory-decision"));
  return { text: label?.textContent, cls: label?.className, title: label?.title || label?.getAttribute("title"),
           decision: decision ? decision.querySelector("span").textContent : null };
};
console.log(JSON.stringify({
  user: shown({ ...base, id: "1", origin: "user" }),
  model: shown({ ...base, id: "2", origin: "model" }),
  imported: shown({ ...base, id: "3", origin: "imported" }),
  legacy: shown({ ...base, id: "4" }),
  odd: shown({ ...base, id: "5", origin: "something-new" }),
  document: shown({ ...base, id: "6", origin: "document", confirmed: 0, type: "reference" }),
  verified: shown({ ...base, id: "7", origin: "document", confirmed: 1 }),
  inferred: shown({ ...base, id: "8", origin: "model", confirmed: 0 }),
}));
""")
    assert [out[key]["text"] for key in ("user", "model", "imported", "legacy", "odd")] == \
        ["Saved by you", "Saved by CarlEgid", "Imported", "Origin unknown", "Origin unknown"]
    assert out["user"]["title"] == "Where this memory came from"
    assert out["document"]["text"] == "From a document" and "unverified" in out["document"]["cls"]
    assert out["document"]["decision"] == "CarlEgid read this in a document: it is not verified. Is it right?"
    assert out["verified"]["text"] == "From a document" and "unverified" not in out["verified"]["cls"]
    assert out["verified"]["decision"] is None
    assert out["inferred"]["decision"] == "CarlEgid inferred this from a conversation. Is it right?"


def test_the_labels_are_translated():
    italian = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    assert all(italian.get(label) for label in LABELS)
