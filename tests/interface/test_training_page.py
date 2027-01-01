"""
UNS-1: the Training page (interface/js/components/training_page.js, training_form.js, training_runs.js) in node with
the fake DOM and engine client of test_artifacts_interface.py: its stylesheet is fetched only when it opens; it never
polls while no run is active, polls while one is (paused while the page is hidden); a start sends only the fields the
owner set, and only after the page's own confirmation; nothing at start-up loads it (the index's static module graph,
the start-up catalog).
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
const CATALOG = { models: [{ path: "/m/qwen", name: "qwen", model_type: "qwen2", size_gb: 1 }],
  datasets: [{ path: "/d/set", name: "set", train: 12, validation: 3 }], configs: [],
  fields: [{ name: "learning_rate", kind: "number", summary: "Peak learning rate", default: "2e-4", min: 1e-7, max: 0.01 },
           { name: "use_dora", kind: "boolean", summary: "DoRA", default: "off" }],
  defaults: { rank: 16, epochs: 2, max_seq: 0, seed: 42 } };
const RUN = { handle: "qwen-1", status: "running", step: 5, total_steps: 50, loss: 1.5, eta_s: 600, checkpoints: [], resumable: false };
const states = (n) => client.calls.filter((c) => c.path === "/api/training/state").length;
const inputNamed = (root, name) => walk(root).find((n) => n.attrs.name === name);
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_no_poll_without_an_active_run_and_the_style_loads_only_on_open():
    out = run_page("""
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": { runs: [], active: "", queue: [], queue_running: false } });
const before = head.children.length;
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const afterImport = head.children.length;
const page = await openTrainingPage(client, { pollMs: 10 });
await wait(80);
const styles = head.children.map((n) => n.attrs.href);
await openTrainingPage(client, { pollMs: 10 });                       // already open: nothing again
page.close();
console.log(JSON.stringify({ before, afterImport, styles, states: states(client), open: document.body.classList.contains("training-page-open"),
  calls: client.calls.map((c) => c.path) }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/training_page.css"]
    assert out["states"] == 1
    assert out["calls"] == ["/api/training/catalog", "/api/training/state", "/api/training/gates"]
    assert out["open"] is False


@needs_node
def test_it_polls_while_a_run_is_active_and_pauses_while_hidden():
    out = run_page("""
let state = { runs: [RUN], active: "qwen-1", queue: [], queue_running: false };
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": () => state });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
await wait(80);
const active = states(client);
document.hidden = true; document.dispatchEvent({ type: "visibilitychange" });
await wait(15); const hiddenStart = states(client); await wait(80); const hiddenEnd = states(client);
document.hidden = false; document.dispatchEvent({ type: "visibilitychange" });
await wait(40); const visible = states(client);
state = { runs: [{ ...RUN, status: "finished" }], active: "", queue: [], queue_running: false };
await wait(40); const doneAt = states(client); await wait(80); const doneEnd = states(client);
const text = walk(document.body).map((n) => n.textContent).join(" ");
page.close();
console.log(JSON.stringify({ active, hiddenStart, hiddenEnd, visible, doneAt, doneEnd, progress: text.includes("step 5/50") && text.includes("loss 1.500") }));
""")
    assert out["active"] >= 3                                         # followed while the run is active
    assert out["hiddenEnd"] == out["hiddenStart"]                     # nothing while the page is hidden
    assert out["visible"] > out["hiddenEnd"]
    assert out["doneEnd"] == out["doneAt"]                            # no poll once nothing is active
    assert out["progress"]


@needs_node
def test_a_start_sends_only_the_set_fields_after_the_confirmation():
    out = run_page("""
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": { runs: [], active: "", queue: [] },
  "/api/training/start": { started: { handle: "qwen-2" } } });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
await buttonsNamed(root, "Start")[0].click(); await tick();
const withoutFolders = client.calls.filter((c) => c.path === "/api/training/start").length;
inputNamed(root, "base_model").value = "/m/qwen"; inputNamed(root, "data").value = "/d/set";
inputNamed(root, "learning_rate").value = "0.0001"; inputNamed(root, "use_dora").value = "true";
buttonsNamed(root, "Start")[0].click(); await tick();
const asked = client.calls.filter((c) => c.path === "/api/training/start").length;
const dialog = layer.lastElementChild;
await buttonsNamed(dialog, "Start").at(-1).click(); await tick(); await tick();
const sent = client.calls.filter((c) => c.path === "/api/training/start").map((c) => c.body);
page.close();
console.log(JSON.stringify({ withoutFolders, asked, sent }));
""")
    assert out["withoutFolders"] == 0 and out["asked"] == 0
    assert out["sent"] == [{"args": {"base_model": "/m/qwen", "data": "/d/set", "learning_rate": 0.0001, "use_dora": True},
                            "confirm": True}]


def test_nothing_of_the_page_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")      # what index.html preloads at start-up
    assert not [name for name in graph if "training_" in name or name.endswith("page_catalog.js")]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "training_page" not in html and 'id="open-training"' in html and 'data-feature="finetuning"' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "training" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)                    # the page's own strings stay out of it
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./training_page\.js"\)', shell)     # loaded on demand only
