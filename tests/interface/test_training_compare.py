"""
CA-7: "Compare runs" on the Training page (interface/js/components/training_compare.js) in node with the fake DOM: the
module loads only when the button is used; the two newest runs are chosen; only the differing fields are shown until
"Show every field"; "repeat with one change" posts the run, the setting and the value, then loads the new
configuration in the form (nothing starts).
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_training_page import run_page


@needs_node
def test_compare_two_runs_then_repeat_one_with_one_change():
    out = run_page("""
const COMPARED = { runs: [{ handle: "qwen-b", fields: { seed: 42, "params.learning_rate": 0.0001, tokens_per_s: 1500 } },
                          { handle: "qwen-a", fields: { seed: 42, "params.learning_rate": 0.0002, tokens_per_s: 1500 } }],
  fields: [{ name: "seed", group: "inputs" }, { name: "params.learning_rate", group: "params" },
           { name: "tokens_per_s", group: "measures" }],
  differing: ["params.learning_rate"], repeatable: ["seed", "params.learning_rate"] };
const runs = [{ ...RUN, handle: "qwen-b", status: "finished" }, { ...RUN, handle: "qwen-a", status: "finished" },
              { ...RUN, handle: "qwen-0", status: "finished" }];
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": { runs, active: "", queue: [] },
  "/api/training/runs/compare": COMPARED,
  "/api/training/runs/qwen-b/repeat": { name: "qwen-b-learning_rate", path: "/c/qwen-b-learning_rate.yaml", source: "qwen-b",
    field: "learning_rate", args: { base_model: "/m/qwen", data: "/d/set", learning_rate: 0.0003 } } });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
await tick(); await tick();
await buttonsNamed(root, "Compare runs")[0].click(); await tick(); await tick();
const dialog = layer.lastElementChild;
const boxes = walk(dialog).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox");
const chosen = boxes.filter((n) => n.checked).map((n) => n.value);
await buttonsNamed(dialog, "Compare")[0].click(); await tick(); await tick();
const asked = client.calls.filter((c) => c.path.startsWith("/api/training/runs/compare")).map((c) => c.path);
const rowNames = () => walk(dialog).filter((n) => n.tagName === "tbody").flatMap((b) => b.children.map((r) => r.children[0].textContent));
const onlyDiffering = rowNames();
const every = boxes.at(-1); every.checked = true; await every.dispatch("change");
const all = rowNames();
const setting = inputNamed(dialog, "repeat_field");
const value = inputNamed(dialog, "repeat_value");
const placeholder = value.placeholder;
value.value = "0.0003";
await buttonsNamed(dialog, "Save as a new configuration")[0].click(); await tick(); await tick();
const repeat = client.calls.filter((c) => c.path.endsWith("/repeat")).map((c) => [c.path, c.body]);
const filled = inputNamed(root, "learning_rate").value;
page.close();
console.log(JSON.stringify({ chosen, asked, onlyDiffering, all, field: setting.value, placeholder, repeat, filled,
  starts: client.calls.filter((c) => c.path === "/api/training/start").length }));
""")
    assert out["chosen"] == ["qwen-b", "qwen-a"]                                 # the two newest
    assert out["asked"] == ["/api/training/runs/compare?ids=qwen-b%2Cqwen-a"]
    assert out["onlyDiffering"] == ["params.learning_rate"]
    assert out["all"] == ["seed", "params.learning_rate", "tokens_per_s"]
    assert out["field"] == "params.learning_rate" and out["placeholder"] == "0.0001"
    assert out["repeat"] == [["/api/training/runs/qwen-b/repeat", {"field": "params.learning_rate", "value": "0.0003"}]]
    assert str(out["filled"]) == "0.0003" and out["starts"] == 0


@needs_node
def test_fewer_than_two_runs_are_not_compared():
    out = run_page("""
const client = fakeClient({ "/api/training/catalog": CATALOG,
  "/api/training/state": { runs: [{ ...RUN, status: "finished" }], active: "", queue: [] } });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
await tick(); await tick();
await buttonsNamed(root, "Compare runs")[0].click(); await tick(); await tick();
const dialog = layer.lastElementChild;
await buttonsNamed(dialog, "Compare")[0].click(); await tick();
const text = walk(dialog).map((n) => n.textContent).join(" ");
page.close();
console.log(JSON.stringify({ said: text.includes("Choose two or more runs to compare"),
  asked: client.calls.filter((c) => c.path.startsWith("/api/training/runs/compare")).length }));
""")
    assert out == {"said": True, "asked": 0}
