"""
UNS-9 / UNS-23: the Model Hub page (interface/js/components/model_hub_*.js) in node with the fake DOM and engine client
of test_artifacts_interface.py. Opening it asks the engine for the overview and the jobs only (never the Hub); a search
goes out only when Search is pressed; a repository shows its quantisations with the estimate; a download asks the
file's consent first and starts nothing when it is refused; the downloads' stream opens only while a transfer is
queued or running; the consent dialog needs the extra tick for a pickle file; Settings > Hugging Face token (UNS-D1)
is shown disabled while it is switched off and, on, sends the token once and never shows it; nothing of the page
loads at start-up.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
PAGE_SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const OVERVIEW = { machine: { gpu_mb: 8192, gpu: true, ram_mb: 32000, vram_reserve_mb: 900 }, models_dir: "/m",
  datasets_dir: "/d", network_blocked: false, token: false };
const IDLE = { jobs: [], running: false, queued: 0 };
const FIT = { verdict: "gpu", num_ctx: 16384, gpu_layers: 37, total_layers: 37 };
const REPO = { info: { repo: "acme/tiny-GGUF", kind: "model", sha: "a".repeat(40), licence: "apache-2.0", downloads: 1200 },
  files: [{ name: "tiny-Q4_K_M.gguf", size: 5e9, sha256: "x" }], custom_code: { auto_map: { AutoModel: "m.M" }, python_files: ["m.py"] },
  pickle_files: [], choices: [{ label: "Q4_K_M", files: ["tiny-Q4_K_M.gguf"], size: 5e9, bits: 4.9, parts: 1, complete: true,
  estimate: { here: FIT, gpus: [{ gb: 4, verdict: "split", gpu_layers: 10, total_layers: 37 }], contexts: [{ context: 8192, total_mb: 6000 }], shape_known: true } }],
  projectors: [], weights: { files: [] }, machine: OVERVIEW.machine, header_needed: false, shape_from: "config.json of acme/tiny" };
const follows = [];
const follow = (client, onJobs, signal) => new Promise((resolve) => {
  const entry = { onJobs, signal, ended: false };
  follows.push(entry);
  signal.addEventListener("abort", () => { entry.ended = true; resolve(); });
});
const text = (root) => walk(root).map((n) => n.textContent).join(" ");
const pageRoot = () => walk(document.body).find((n) => n.className.includes("model-hub-page"));
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_opening_asks_nothing_of_the_hub_and_search_waits_for_the_press():
    out = run_page("""
const client = fakeClient({ "/api/model-hub/overview": OVERVIEW, "/api/model-hub/downloads": IDLE,
  "/api/model-hub/search": { kind: "model", results: [{ id: "acme/tiny-GGUF", kind: "model", downloads: 1200, likes: 3, gguf: true }], next: "" },
  "/api/model-hub/repo": REPO });
const before = head.children.length;
const { openModelHubPage } = await import("__JS__/components/model_hub_page.js");
const afterImport = head.children.length;
const page = await openModelHubPage(client, { follow });
const opened = client.calls.map((c) => c.path);
const root = pageRoot();
const note = text(root).includes("Nothing is asked before you press Search");
const input = walk(root).find((n) => n.tagName === "input" && n.attrs.type === "search");
input.value = "tiny";
const form = walk(root).find((n) => n.tagName === "form");
await form.dispatch("submit"); await wait(5);
const searched = client.calls.filter((c) => c.path === "/api/model-hub/search").map((c) => c.body.query);
await walk(root).find((n) => n.className.includes("model-hub-result-open")).click(); await wait(5);
const repoText = text(root);
page.close();
console.log(JSON.stringify({ before, afterImport, styles: head.children.map((n) => n.attrs.href), opened, note, searched,
  follows: follows.length, repo: client.calls.filter((c) => c.path === "/api/model-hub/repo").map((c) => c.body),
  verdict: repoText.includes("Whole on the GPU, up to 16k tokens"), split: repoText.includes("Split: 10 of 37 layers on the GPU"),
  code: repoText.includes("This model brings its own code") && repoText.includes("AutoModel: m.M"),
  open: document.body.classList.contains("model-hub-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/model_hub_page.css"]
    assert out["opened"] == ["/api/model-hub/overview", "/api/model-hub/downloads"] and out["note"]
    assert out["searched"] == ["tiny"] and out["follows"] == 0                 # idle: no stream open
    assert out["repo"] == [{"repo": "acme/tiny-GGUF", "kind": "model"}]
    assert out["verdict"] and out["split"] and out["code"] and out["open"] is False


@needs_node
def test_a_download_asks_the_files_consent_first_and_follows_only_while_busy():
    out = run_page("""
const client = fakeClient({ "/api/model-hub/overview": OVERVIEW, "/api/model-hub/downloads/prepare": { token: "T1", repo: "acme/tiny-GGUF",
  file: "tiny-Q4_K_M.gguf", size: 5e9, destination: "/m/tiny-GGUF/tiny-Q4_K_M.gguf", licence: "apache-2.0", pickle: false },
  "/api/model-hub/downloads/start": { id: "j1", state: "queued", file: "tiny-Q4_K_M.gguf", repo: "acme/tiny-GGUF", size: 5e9, done: 0 },
  "/api/model-hub/downloads": IDLE, "/api/model-hub/repo": REPO });
const answers = [{ ok: false, allowPickle: false }, { ok: true, allowPickle: false }];
const asked = [];
const ask = async (consent) => { asked.push(consent.token); return answers.shift(); };
const { openModelHubPage } = await import("__JS__/components/model_hub_page.js");
const page = await openModelHubPage(client, { follow, ask });
const root = pageRoot();
const input = walk(root).find((n) => n.tagName === "input" && n.attrs.type === "search");
input.value = "acme/tiny-GGUF";
await walk(root).find((n) => n.tagName === "form").dispatch("submit"); await wait(5);
const download = () => buttonsNamed(root, "Download").find((b) => b.attrs.title === "tiny-Q4_K_M.gguf");
await download().click(); await wait(5);
const refusedStarts = client.calls.filter((c) => c.path === "/api/model-hub/downloads/start").length;
const followsAfterRefusal = follows.length;
await download().click(); await wait(5);
const starts = client.calls.filter((c) => c.path === "/api/model-hub/downloads/start").map((c) => c.body);
const followed = follows.length;
follows[0].onJobs({ jobs: [{ id: "j1", state: "done", file: "tiny-Q4_K_M.gguf", repo: "acme/tiny-GGUF", size: 5e9, done: 5e9,
  destination: "/m/tiny-GGUF/tiny-Q4_K_M.gguf", checksum: "sha256", scan: { verdict: "safe", note: "tensors only" } }], running: false, queued: 0 });
const endedWhenIdle = follows[0].ended;
const jobsText = text(root);
page.close();
console.log(JSON.stringify({ asked, refusedStarts, followsAfterRefusal, starts, followed, endedWhenIdle,
  done: jobsText.includes("sha256 verified") && jobsText.includes("Scan: safe") }));
""")
    assert out["asked"] == ["T1", "T1"] and out["refusedStarts"] == 0 and out["followsAfterRefusal"] == 0
    assert out["starts"] == [{"token": "T1", "confirm": True, "allow_pickle": False}]
    assert out["followed"] == 1 and out["endedWhenIdle"] and out["done"]


@needs_node
def test_the_consent_dialog_needs_the_extra_tick_for_a_pickle_file():
    out = run_page("""
const { askConsent } = await import("__JS__/components/model_hub_downloads.js");
let answer = null;
askConsent({ token: "T", repo: "acme/x", revision: "b".repeat(40), file: "pytorch_model.bin", size: 900, licence: "mit",
  licence_check: { class: "permissive", summary: "free use" }, destination: "/m/x/pytorch_model.bin", checksum: "sha256",
  disk_free: 1e12, disk_ok: true, pickle: true }).then((a) => { answer = a; });
await wait(1);
const dialog = layer.children[layer.children.length - 1];
const dialogText = text(dialog);
const confirm = buttonsNamed(dialog, "Download")[0];
await confirm.click(); await wait(1);
const withoutTick = answer;
walk(dialog).find((n) => n.tagName === "input" && n.attrs.type === "checkbox").checked = true;
await confirm.click(); await wait(1);
console.log(JSON.stringify({ withoutTick, answer, facts: dialogText.includes("/m/x/pytorch_model.bin") && dialogText.includes("mit (permissive)")
  && dialogText.includes("pickle file") && dialogText.includes("900 B") }));
""")
    assert out["withoutTick"] is None and out["answer"] == {"ok": True, "allowPickle": True} and out["facts"]


@needs_node
def test_the_token_field_is_disabled_while_off_and_never_shows_the_token():
    out = run_node(PAGE_SETUP + """
const { renderHubTokenSettings } = await import("__JS__/components/hub_token_settings.js");
let view = { enabled: false, stored: false };
const client = fakeClient({ "/api/model-hub/token": (path, options) => {
  if (options.method === "PUT") view = { enabled: true, stored: true };
  if (options.method === "DELETE") view = { ...view, stored: false };
  return view; } });
const place = new FakeNode("div"); document.body.append(place);
await renderHubTokenSettings(place, client);
const input = () => walk(place).find((n) => n.tagName === "input");
const off = { input: input().disabled, save: buttonsNamed(place, "Save")[0].disabled, remove: buttonsNamed(place, "Remove")[0].disabled,
  note: place.textContent.includes("switched off"), dim: place.classList.contains("is-off") };
view = { enabled: true, stored: false };
const on = new FakeNode("div"); document.body.append(on);
await renderHubTokenSettings(on, client);
const field = walk(on).find((n) => n.tagName === "input");
field.value = "hf_abcdefghijklmnop";
await buttonsNamed(on, "Save")[0].click(); await tick();
const afterSave = { value: field.value, stored: on.textContent.includes("A token is stored"), shown: on.textContent.includes("hf_abcdefghijklmnop"),
  type: field.attrs.type };
await buttonsNamed(on, "Remove")[0].click(); await tick();
console.log(JSON.stringify({ off, afterSave, calls: client.calls.map((c) => [c.method, c.body]) }));
""")
    assert out["off"] == {"input": True, "save": True, "remove": True, "note": True, "dim": True}
    assert out["afterSave"] == {"value": "", "stored": True, "shown": False, "type": "password"}
    assert out["calls"] == [["GET", None], ["GET", None], ["PUT", {"token": "hf_abcdefghijklmnop"}], ["DELETE", None]]


def test_nothing_of_the_page_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "model_hub_" in name or "hub_token" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "model_hub_page" not in html and 'id="open-model-hub" hidden' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "model_hub" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and start_up["Model Hub"]
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./model_hub_page\.js"\)', shell)
    for other in ("training", "model_arena", "api_monitor", "data_builder", "gallery", "media_studio"):
        source = (ROOT / "interface" / "js" / "components" / f"{other}_page.js").read_text(encoding="utf-8")
        assert "#open-model-hub" in source, other                     # every full page closes for this one
