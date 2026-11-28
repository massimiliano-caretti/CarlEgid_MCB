"""
UNS-10: the training logs on the Training page (interface/js/components/training_logs.js) in node with the fake DOM:
the form's "Training logs" choice (empty = none, sent only when chosen), the plan's line naming the library to
install, and "Open logs" with the folder and the tensorboard command, or the note that the run wrote none.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_training_page import run_page

OPEN = """
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
const text = (node) => walk(node).map((n) => n.textContent).join(" ");
"""


@needs_node
def test_the_choice_is_sent_only_when_made_and_the_plan_names_what_to_install():
    out = run_page("""
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": { runs: [], active: "", queue: [] },
  "/api/training/plan": { operation: "plan", plan: { ok: true, method: "lora", device: "cuda", dtype: "bf16" },
    logging: { to: "both", missing: ["tensorboard"], install: "/env/bin/python -m pip install tensorboard" } },
  "/api/training/start": { started: { handle: "qwen-2" } } });
""" + OPEN + """
const select = inputNamed(root, "log_to");
const options = select.children.map((n) => [n.value ?? n.attrs.value, n.textContent]);
inputNamed(root, "base_model").value = "/m/qwen"; inputNamed(root, "data").value = "/d/set";
select.value = "both";
await buttonsNamed(root, "Check the plan")[0].click(); await tick(); await tick();
const plan = text(root);
buttonsNamed(root, "Start")[0].click(); await tick();
await buttonsNamed(layer.lastElementChild, "Start").at(-1).click(); await tick(); await tick();
const sent = client.calls.filter((c) => c.path === "/api/training/start").map((c) => c.body.args);
page.close();
console.log(JSON.stringify({ options, sent, install: plan.includes("pip install tensorboard"), warned: plan.includes("need tensorboard") }));
""")
    assert out["options"] == [["", "None"], ["tensorboard", "TensorBoard"], ["wandb_offline", "W&B offline"],
                              ["both", "TensorBoard and W&B offline"]]
    assert out["sent"] == [{"base_model": "/m/qwen", "data": "/d/set", "log_to": "both"}]
    assert out["install"] and out["warned"]


@needs_node
def test_open_logs_shows_the_folder_and_the_command_or_that_there_are_none():
    out = run_page("""
let answer = { folder: "/runs/qwen-1/logs", tensorboard: "/runs/qwen-1/logs/tensorboard", wandb: "",
  commands: ['tensorboard --logdir "/runs/qwen-1/logs/tensorboard"'] };
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/runs/qwen-1/logs": () => answer,
  "/api/training/state": { runs: [{ ...RUN, status: "finished" }], active: "", queue: [] } });
""" + OPEN + """
await tick(); await tick();
await buttonsNamed(root, "Open logs")[0].click(); await tick(); await tick();
const shown = text(layer.lastElementChild);
buttonsNamed(layer.lastElementChild, "Close").at(-1).click();
answer = { folder: "", tensorboard: "", wandb: "", commands: [] };
await buttonsNamed(root, "Open logs")[0].click(); await tick(); await tick();
const none = text(layer.lastElementChild);
page.close();
console.log(JSON.stringify({ command: shown.includes('tensorboard --logdir "/runs/qwen-1/logs/tensorboard"'),
  folder: shown.includes("/runs/qwen-1/logs"), none: none.includes("This run wrote no training logs"),
  asked: client.calls.filter((c) => c.path.endsWith("/logs")).length }));
""")
    assert out == {"command": True, "folder": True, "none": True, "asked": 2}
