"""
A form's calls through the interface's bridge (components/artifact_form_bridge.js): Submit sends the answers as JSON
and only real files, each under "file.<field id>", in one multipart POST; the listing carries after / limit; the
delete names the response escaped; anything odd in place of the answers is sent as {}.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
globalThis.FormData = class { constructor() { this.data = {}; } append(key, value, name) { this.data[key] = name ? { name } : value; } };
const { formCall } = await import("__JS__/components/artifact_form_bridge.js");
const sent = [];
const bridge = { artifactId: "a 1", call: async (url, options) => { sent.push({ url, method: options && options.method, body: options && options.body }); return { deleted: true }; } };
await formCall(bridge, "form.submit", { answers: { who: "x", days: ["a"] },
  files: { cv: new File(["%PDF-1.4"], "cv.pdf", { type: "application/pdf" }), odd: "not a file" } });
await formCall(bridge, "form.submit", { answers: ["not", "an", "object"], files: null });
await formCall(bridge, "form.responses", { after: "r2", limit: 500 });
const deleted = await formCall(bridge, "form.delete", { id: "r/1" });
console.log(JSON.stringify({ sent: sent.map((s) => ({ url: s.url, method: s.method || "GET", body: s.body && s.body.data })), deleted }));
"""


@needs_node
def test_the_form_calls_reach_their_routes():
    out = run_node(SCRIPT)
    base = "/api/artifacts/a%201/runtime/form/responses"
    assert out["sent"] == [
        {"url": base, "method": "POST", "body": {"answers": '{"who":"x","days":["a"]}', "file.cv": {"name": "cv.pdf"}}},
        {"url": base, "method": "POST", "body": {"answers": "{}"}},
        {"url": base + "?after=r2&limit=500", "method": "GET"},
        {"url": base + "/r%2F1", "method": "DELETE"}]
    assert out["deleted"] is True
