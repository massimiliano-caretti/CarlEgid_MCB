"""
Settings > Health > Support bundle (launch report point 5): the redacted bundle is shown before it is saved, a summary
and the whole JSON; "Download" saves exactly what was shown (no second request), "Cancel" saves nothing.
"""

from __future__ import annotations

import json

from tests.interface.test_review_interface import needs_node, run_node

SCRIPT = """
mount("dialog-layer");
const saved = [];
URL.createObjectURL = (blob) => { saved.push(blob); return "blob:x"; };
URL.revokeObjectURL = () => {};
const { renderHealthSettings } = await import("__JS__/components/health_settings.js");
const bundle = { carlegid: "support bundle", generated_at: "2026-12-07T10:11:12+00:00", secrets_masked: 2,
  platform: { system: "Linux", release: "7.0", machine: "x86_64", python: "3.12.1", cpus: 8 },
  doctor: { counts: { ok: 5, warn: 1, fail: 0 }, checks: [] },
  operations: { models: [], jobs: [], automations: [], users: [{ role: "owner" }], recent_errors: ["x"] },
  settings: { server: {}, ollama: { api_key: "[redacted]" } } };
const calls = [];
const client = { request: async (url) => { calls.push(url); return bundle; } };
const body = document.createElement("div");
renderHealthSettings(body, client);
const layer = document.getElementById("dialog-layer");
const buttons = () => walk(layer).filter((n) => n.tagName === "BUTTON");
const press = async (label) => { buttons().find((n) => n.textContent === label).click(); await new Promise((r) => setTimeout(r, 0)); };
const open = async () => {
  walk(body).find((n) => n.tagName === "BUTTON" && n.textContent === "Support bundle").click();
  await new Promise((r) => setTimeout(r, 0));
};
await open();
const pre = walk(layer).find((n) => n.tagName === "PRE");
const items = walk(layer).filter((n) => n.tagName === "LI").map((n) => n.textContent);
const shownJson = JSON.parse(pre.textContent);
const downloadEnabled = !buttons().find((n) => n.textContent === "Download").disabled;
await press("Cancel");
const afterCancel = { saved: saved.length, open: walk(layer).some((n) => n.tagName === "PRE") };
await open();
await press("Download");
const text = await saved[0].text();
console.log(JSON.stringify({ calls, items, shownJson, downloadEnabled, afterCancel, savedText: text,
  savedCount: saved.length, closed: !walk(layer).some((n) => n.tagName === "PRE") }));
"""


@needs_node
def test_the_bundle_is_shown_before_it_is_saved():
    out = run_node(SCRIPT)
    assert out["calls"] == ["/api/system/doctor/bundle", "/api/system/doctor/bundle"]
    assert out["shownJson"]["settings"]["ollama"]["api_key"] == "[redacted]"
    assert out["downloadEnabled"] is True
    assert any("5 ok, 1 warnings, 0 failures" in item for item in out["items"])
    assert any("masked: 2" in item for item in out["items"])
    assert out["afterCancel"] == {"saved": 0, "open": False}                 # Cancel: nothing saved
    assert out["savedCount"] == 1 and out["closed"] is True
    assert out["savedText"].strip() == json.dumps(out["shownJson"], indent=2)   # what was shown
