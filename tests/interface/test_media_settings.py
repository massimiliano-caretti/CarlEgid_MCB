"""
Settings > Generated media (interface/js/components/media_settings.js; LC-1, owner 2026-12-10): the owner's switch of
the "AI-generated" mark, sent to PUT /api/media/ai-mark; while it is off a line under it says that whoever shares the
files must label them; a refusal restores the switch; the song generator follows only with the media feature.
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node

SETUP = """
const { renderMediaSettings } = await import("__JS__/components/media_settings.js");
const calls = [];
let state = { on: true }, refuse = false;
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (url === "/api/music-model") return { configured: false, current: null, generators: [] };
  if (options?.method === "PUT") {
    if (refuse) throw new Error("settings.local.yaml is not writable");
    state = { on: options.body.on };
  }
  return state;
} };
const toggle = (body) => walk(body).find((n) => n.tagName === "INPUT" && n.attrs.id === "ai-mark");
const note = (body) => walk(body).filter((n) => (n.className || "").includes("ai-mark-note")).length;
"""


@needs_node
def test_the_switch_and_its_personal_use_line():
    out = run_node(SETUP + """
const body = document.createElement("div");
await renderMediaSettings(body, client, (feature) => feature === "voice");
const first = { checked: toggle(body).checked, note: note(body), text: body.textContent };
toggle(body).checked = false;
toggle(body).dispatchEvent({ type: "change" });
await tick(); await tick();
const off = { checked: toggle(body).checked, note: note(body), text: body.textContent };
refuse = true;
toggle(body).checked = true;
toggle(body).dispatchEvent({ type: "change" });
await tick(); await tick();
console.log(JSON.stringify({ calls, first, off, refused: toggle(body).checked, note: note(body),
                             toasts: document.getElementById("toast-layer").textContent }));
""")
    assert out["first"]["checked"] is True and out["first"]["note"] == 0
    assert "Generated media" in out["first"]["text"] and "always marked" in out["first"]["text"]
    assert out["off"]["checked"] is False and out["off"]["note"] == 1
    assert "Personal use only: if you share these files, say yourself that they are AI-generated." in out["off"]["text"]
    assert out["calls"][1] == {"url": "/api/media/ai-mark", "method": "PUT", "body": {"on": False}}
    assert out["refused"] is False and out["note"] == 1 and "not writable" in out["toasts"]
    assert not [call for call in out["calls"] if call["url"] == "/api/music-model"]     # no media feature: no songs


@needs_node
def test_the_song_generator_follows_with_the_media_feature_and_an_old_engine_shows_no_switch():
    out = run_node(SETUP + """
const body = document.createElement("div");
await renderMediaSettings(body, client, () => true);
const old = document.createElement("div");
const oldEngine = { request: async (url) => {
  if (url === "/api/media/ai-mark") throw new Error("404");
  return { configured: false, current: null, generators: [] };
} };
await renderMediaSettings(old, oldEngine, () => true);
console.log(JSON.stringify({ urls: calls.map((c) => c.url), text: body.textContent, old: old.textContent,
                             oldSwitch: Boolean(toggle(old)) }));
""")
    assert out["urls"] == ["/api/media/ai-mark", "/api/music-model"]
    assert "Song generator" in out["text"] and "Generated media" in out["text"]
    assert out["oldSwitch"] is False and "Song generator" in out["old"] and "Generated media" not in out["old"]
