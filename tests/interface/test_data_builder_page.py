"""
UNS-5: the Synthetic data page (interface/js/components/data_builder_page.js, data_builder_editor.js,
data_builder_results.js) in node with the fake DOM and engine client of test_artifacts_interface.py: its stylesheet is
fetched only when it opens; it polls the runs only while one is queued or running (paused while the page is hidden);
the editor sends the recipe it shows, a full run only after the page's own confirmation; "Send to Training" fills the
Training page's dataset field; nothing at start-up loads it (the index's static module graph, the start-up catalog).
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
const KINDS = [
  { kind: "category", group: "sampler", output: "text", fields: [{ name: "values", type: "values", required: true }] },
  { kind: "llm_text", group: "model", output: "text", fields: [{ name: "prompt", type: "template", required: true },
    { name: "temperature", type: "number", default: 0.7 }] }];
const RECIPE = { name: "weather", rows: 4, seed: 1, blocks: [{ id: "topic", kind: "category", values: ["rain", "sun"] },
  { id: "q", kind: "llm_text", prompt: "Ask about {{ topic }}" }], output: { format: "messages", user: "{{ q }}", assistant: "{{ q }}" } };
const CATALOG = { kinds: KINDS, recipes: [{ name: "weather", example: false }, { name: "casebook", example: true }],
  formats: ["messages", "alpaca", "prompt_response", "text"], defaults: { seed: 42, output: { format: "messages", validation_ratio: 0.1, dedupe: "near" } } };
const REPORT = { ok: true, problems: [], order: ["topic", "q"], blocks: [{ id: "topic", kind: "category", reads: [], read_by: ["q"] },
  { id: "q", kind: "llm_text", reads: ["topic"], read_by: [] }] };
const RUN = { id: "weather-1", status: "running", progress: { total: 4, done: 1, kept: 1, tokens: 30, eta_s: 30 } };
const calls = (client, path) => client.calls.filter((c) => c.path === path);
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_no_poll_without_an_active_run_and_the_style_loads_only_on_open():
    out = run_page("""
const client = fakeClient({ "/api/data-builder/catalog": CATALOG, "/api/data-builder/runs": { runs: [], active: false, queue_running: false } });
const before = head.children.length;
const { openDataBuilderPage } = await import("__JS__/components/data_builder_page.js");
const afterImport = head.children.length;
const page = await openDataBuilderPage(client, { pollMs: 10 });
await wait(80);
const styles = head.children.map((n) => n.attrs.href);
await openDataBuilderPage(client, { pollMs: 10 });
page.close();
console.log(JSON.stringify({ before, afterImport, styles, calls: client.calls.map((c) => c.path), open: document.body.classList.contains("data-builder-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/data_builder_page.css"]
    assert out["calls"] == ["/api/data-builder/catalog", "/api/data-builder/runs"] and out["open"] is False


@needs_node
def test_it_polls_while_a_run_is_active_and_pauses_while_hidden():
    out = run_page("""
let state = { runs: [RUN], active: true, queue_running: true };
const client = fakeClient({ "/api/data-builder/catalog": CATALOG, "/api/data-builder/runs": () => state });
const { openDataBuilderPage } = await import("__JS__/components/data_builder_page.js");
const page = await openDataBuilderPage(client, { pollMs: 10 });
await wait(80);
const running = calls(client, "/api/data-builder/runs").length;
document.hidden = true; document.dispatchEvent({ type: "visibilitychange" });
await wait(15); const hiddenStart = calls(client, "/api/data-builder/runs").length;
await wait(80); const hiddenEnd = calls(client, "/api/data-builder/runs").length;
document.hidden = false; document.dispatchEvent({ type: "visibilitychange" });
state = { runs: [{ ...RUN, status: "finished", dataset: { folder: "/d/weather-abc" } }], active: false, queue_running: false };
await wait(40); const doneAt = calls(client, "/api/data-builder/runs").length;
await wait(80); const doneEnd = calls(client, "/api/data-builder/runs").length;
const text = walk(document.body).map((n) => n.textContent).join(" ");
page.close();
console.log(JSON.stringify({ running, hiddenStart, hiddenEnd, doneAt, doneEnd, folder: text.includes("/d/weather-abc") }));
""")
    assert out["running"] >= 3 and out["hiddenEnd"] == out["hiddenStart"]
    assert out["doneEnd"] == out["doneAt"] and out["folder"]


@needs_node
def test_the_editor_sends_its_recipe_and_a_run_waits_for_the_confirmation():
    out = run_page("""
const client = fakeClient({ "/api/data-builder/catalog": CATALOG, "/api/data-builder/runs": { runs: [], active: false },
  "/api/data-builder/recipes/weather": { name: "weather", recipe: RECIPE, text: "name: weather", example: false },
  "/api/data-builder/validate": { report: REPORT, recipe: RECIPE, text: "" },
  "/api/data-builder/preview": { report: REPORT, status: "finished", rows: [{ i: 0, kept: true, values: { topic: "rain", q: "why" },
    record: { messages: [{ role: "user", content: "why" }] } }], estimate: { rows: 4, tokens: 120, seconds: 40, kept_share: 1, model_calls_per_row: 1, overhead_ms_per_row: 0.2 } } });
const { openDataBuilderPage } = await import("__JS__/components/data_builder_page.js");
const page = await openDataBuilderPage(client, { pollMs: 10 });
const root = walk(document.body).find((n) => n.className.includes("data-builder-page"));
const picker = walk(root).find((n) => n.tagName === "select" && n.children.some((o) => o.value === "own:weather"));
picker.value = "own:weather"; await picker.dispatch("change"); await tick();
await buttonsNamed(root, "Validate")[0].click(); await tick();
const validated = calls(client, "/api/data-builder/validate").map((c) => c.body.recipe.blocks.map((b) => b.id));
const reads = walk(root).map((n) => n.textContent).join(" ").includes("reads topic");
await buttonsNamed(root, "Preview rows")[0].click(); await tick(); await tick();
const previewed = calls(client, "/api/data-builder/preview").map((c) => [c.body.rows, c.body.recipe.name]);
buttonsNamed(root, "Run in full")[0].click(); await tick(); await tick(); await tick();
const beforeConfirm = calls(client, "/api/data-builder/runs").filter((c) => c.method === "POST").length;
const dialog = layer.lastElementChild;
const asked = dialog.textContent.includes("about 120 tokens");
await buttonsNamed(dialog, "Start the run").at(-1).click(); await tick(); await tick();
const sent = calls(client, "/api/data-builder/runs").filter((c) => c.method === "POST").map((c) => c.body);
page.close();
console.log(JSON.stringify({ validated, reads, previewed, beforeConfirm, asked, sent }));
""")
    assert out["validated"] == [["topic", "q"]] and out["reads"]
    assert out["previewed"] == [[5, "weather"]]
    assert out["beforeConfirm"] == 0 and out["asked"]
    assert len(out["sent"]) == 1 and out["sent"][0]["confirm"] is True and out["sent"][0]["recipe"]["name"] == "weather"


@needs_node
def test_send_to_training_fills_the_training_pages_dataset_field():
    out = run_page("""
const training = new FakeNode("section"); training.id = "training-page";
const other = new FakeNode("input"); other.setAttribute("name", "base_model");
const data = new FakeNode("input"); data.setAttribute("name", "data");
training.append(other, data);
const entry = new FakeNode("button");
let opened = 0;
entry.addEventListener("click", () => { opened += 1; byId["training-page"] = training; });
byId["open-training"] = entry;
const { sendToTraining } = await import("__JS__/components/data_builder_api.js");
const done = await sendToTraining("/d/weather-abc", { timeoutMs: 500 });
console.log(JSON.stringify({ done, opened, value: data.value, other: other.value }));
""")
    assert out == {"done": True, "opened": 1, "value": "/d/weather-abc", "other": ""}


def test_the_training_page_still_names_its_dataset_field_data():
    form = (ROOT / "interface" / "js" / "components" / "training_form.js").read_text(encoding="utf-8")
    assert 'folderInput("data", ' in form                           # what sendToTraining fills


def test_nothing_of_the_page_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "data_builder_" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "data_builder_page" not in html and 'id="open-data-builder" data-feature="finetuning"' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "data_builder" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and start_up["Synthetic data"]
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./data_builder_page\.js"\)', shell)


DONE_RUN = """
const DONE = { runs: [{ ...RUN, status: "finished", dataset: { folder: "/t/datasets/weather-abc" } }], active: false, queue_running: false };
"""


@needs_node
def test_publish_appears_only_with_the_upload_token_and_opens_the_dataset_window():
    """FEAT-4: "Publish to Hugging Face…" beside a dataset made here, only while the token is on and stored (asked
    once); it opens the Model Hub's publish window with kind dataset, private by default, its stylesheet loaded."""
    out = run_page(DONE_RUN + """
const shown = async (token) => {
  const client = fakeClient({ "/api/data-builder/catalog": CATALOG, "/api/data-builder/runs": DONE, "/api/model-hub/token": token,
    "/api/model-hub/publish/plan": { files: [{ name: "train.jsonl", size: 10 }], total: 10, url: "https://huggingface.co/datasets/me/weather-abc",
      private: true, card: "x", personal_data: [], token: { enabled: true, stored: true } } });
  const { openDataBuilderPage } = await import("__JS__/components/data_builder_page.js");
  const page = await openDataBuilderPage(client, { pollMs: 10 });
  await wait(30);
  const root = walk(document.body).find((n) => n.className.includes("data-builder-page"));
  return { client, page, root, buttons: buttonsNamed(root, "Publish to Hugging Face…") };
};
const off = await shown({ enabled: true, stored: false });
const offButtons = off.buttons.length, offAsked = calls(off.client, "/api/model-hub/token").length;
off.page.close();
const on = await shown({ enabled: true, stored: true });
const onButtons = on.buttons.length;
await on.buttons[0].click(); await wait(30);
const dialog = layer.lastElementChild;
const repo = walk(dialog).find((n) => n.tagName === "input" && n.attrs.placeholder === "user-or-organisation/name");
repo.value = "me/weather-abc";
await buttonsNamed(dialog, "Check")[0].click(); await wait(30);
const planned = calls(on.client, "/api/model-hub/publish/plan").map((c) => c.body);
const text = dialog.textContent;
const style = head.children.map((n) => n.attrs.href).includes("css/model_hub_page.css");
const sent = calls(on.client, "/api/model-hub/publish").filter((c) => c.path === "/api/model-hub/publish").length;
on.page.close();
console.log(JSON.stringify({ offButtons, offAsked, onButtons, planned, datasetCard: text.includes("short dataset card"), style, sent,
  asked: calls(on.client, "/api/model-hub/token").length }));
""")
    assert out["offButtons"] == 0 and out["offAsked"] == 1 and out["onButtons"] == 1
    assert out["planned"] == [{"source": "/t/datasets/weather-abc", "repo_id": "me/weather-abc", "kind": "dataset",
                               "private": True, "base_model": "", "method": "", "adapter": False}]
    assert out["datasetCard"] and out["style"] and out["sent"] == 0 and out["asked"] == 1


def test_the_publish_api_takes_a_dataset():
    """The route the button calls accepts kind dataset (engine/api/routes/system/model_hub.py PublishBody)."""
    from engine.api.routes.system.model_hub import PublishBody
    from engine.domains.science.mlresearch.model_hub import publish

    assert "dataset" in publish.KINDS and PublishBody(source="/x", repo_id="me/d", kind="dataset").private is True
