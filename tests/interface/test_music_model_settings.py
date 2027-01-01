"""
Settings > Song generator (interface/js/components/music_model_settings.js; I76): the select shows
both ACE-Step generators with translated labels, the one in force selected, a missing one disabled with its install
hint; a change is sent to PUT /api/music-model and the answer redrawn; a refusal restores the previous view.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

from tests.interface.test_review_interface import JS, PROJECT_ROOT, needs_node, run_node

VIEW = """
const view = (current, v15Installed) => ({ configured: true, current, generators: [
  { id: "ace_step_v1", checkpoint: "ace_step_v1_3.5b.safetensors", installed: true, missing: [], install_docs: "docs v1", default: true },
  { id: "ace_step_15", checkpoint: "acestep_v1.5_turbo.safetensors", installed: v15Installed,
    missing: v15Installed ? [] : ["vae/ace_1.5_vae.safetensors"], install_docs: "docs/OPTIONAL_COMPONENTS.md (1.5)", default: false },
] });
const options = (root) => walk(root).filter((n) => n.tagName === "OPTION").map((o) => ({
  value: o.attrs.value ?? o.value, selected: "selected" in o.attrs, disabled: o.disabled, text: o.textContent }));
"""


@needs_node
def test_both_generators_listed_missing_one_disabled_with_its_hint():
    out = run_node(VIEW + """
const { renderMusicModelSettings } = await import("__JS__/components/music_model_settings.js");
const calls = [];
const client = { request: async (url, options) => { calls.push({ url, options }); return view("ace_step_v1", false); } };
const body = document.createElement("div");
await renderMusicModelSettings(body, client);
console.log(JSON.stringify({ calls, options: options(body), text: body.textContent }));
""")
    assert out["calls"] == [{"url": "/api/music-model"}]
    v1, v15 = out["options"]
    assert v1["value"] == "ace_step_v1" and v1["selected"] and not v1["disabled"] and "default" in v1["text"]
    assert v15["value"] == "ace_step_15" and not v15["selected"] and v15["disabled"] and "(not installed)" in v15["text"]
    assert "missing vae/ace_1.5_vae.safetensors" in out["text"] and "docs/OPTIONAL_COMPONENTS.md (1.5)" in out["text"]


@needs_node
def test_a_change_is_saved_and_a_refusal_restores_the_view():
    out = run_node(VIEW + """
const { renderMusicModelSettings } = await import("__JS__/components/music_model_settings.js");
const calls = [];
let refuse = false;
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (options?.method === "PUT") { if (refuse) throw new Error("ace_step_15 is not installed"); return view(options.body.generator, true); }
  return view("ace_step_v1", true);
} };
const body = document.createElement("div");
await renderMusicModelSettings(body, client);
const select = () => walk(body).find((n) => n.tagName === "SELECT");
select().value = "ace_step_15";
select().dispatchEvent({ type: "change" });
await tick(); await tick();
const afterSave = options(body).filter((o) => o.selected).map((o) => o.value);
refuse = true;
select().value = "ace_step_v1";
select().dispatchEvent({ type: "change" });
await tick(); await tick();
const afterRefusal = options(body).filter((o) => o.selected).map((o) => o.value);
console.log(JSON.stringify({ calls, afterSave, afterRefusal, toasts: document.getElementById("toast-layer").textContent }));
""")
    assert [c["method"] for c in out["calls"]] == ["GET", "PUT", "PUT"]
    assert out["calls"][1] == {"url": "/api/music-model", "method": "PUT", "body": {"generator": "ace_step_15"}}
    assert out["afterSave"] == ["ace_step_15"] and out["afterRefusal"] == ["ace_step_15"]
    assert "Song generator saved" in out["toasts"] and "not installed" in out["toasts"]


@needs_node
def test_not_configured_shows_a_note_and_no_select():
    out = run_node("""
const { renderMusicModelSettings } = await import("__JS__/components/music_model_settings.js");
const body = document.createElement("div");
await renderMusicModelSettings(body, { request: async () => ({ configured: false, current: null, generators: [] }) });
console.log(JSON.stringify({ selects: walk(body).filter((n) => n.tagName === "SELECT").length, text: body.textContent }));
""")
    assert out["selects"] == 0 and "not configured" in out["text"]


def test_syntax_labels_collected_and_owner_only_in_settings():
    if shutil.which("node"):
        result = subprocess.run(["node", "--check", str(JS / "components" / "music_model_settings.js")],
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
    from tests.support.script_folders import add_script_folders
    add_script_folders("i18n")
    import extract_i18n

    keys = set(extract_i18n.collect_keys())
    assert {"Song generator", "ACE-Step v1 3.5B (default: steadier vocals, slower)", "{name} (not installed)"} <= keys
    panel = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    owner_only = "if (owner && (on(\"media\") || on(\"voice\"))) mountLater(body, \"div.media-settings\""
    assert owner_only in panel
    media = (JS / "components" / "media_settings.js").read_text(encoding="utf-8")
    assert "if (on(\"media\")) {" in media and "renderMusicModelSettings(container, client)" in media   # + media (I217)
