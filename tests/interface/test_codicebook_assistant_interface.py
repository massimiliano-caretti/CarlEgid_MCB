"""
The CodiCEBook assistant on the interface's side, in node:
  - assist.complete (artifact_kernel_bridge.js) reaches POST /api/editor/complete only for the owner and only after the
    engine's kernel.state said `assistant`; otherwise it is refused before the engine is called; the answer comes back
    marked as the model's (from: "model");
  - a cell's code actions (refactor, tests, bugs, fix) pass the page's bridge and the interface's, while the selection
    button's own menu keeps its five actions; anything else is still a plain "ask";
  - the message box gets the action's short instruction with the quote (artifact_chat_chip.js actionText).
"""

from __future__ import annotations

import json

from engine.assistant.artifacts.runtime.bridge import BRIDGE_SOURCE, CODE_ACTIONS
from tests.interface.test_artifact_bridge import SETUP
from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_assist_complete_reaches_the_completion_route_only_for_the_owner_with_the_assistant_on():
    out = run_node(r"""
const { kernelCall } = await import("__JS__/components/artifact_kernel_bridge.js");
const calls = [];
let assistant = false;
const bridge = { artifactId: "nb1", nonce: "", call: async (path, options = {}) => {
  calls.push([options.method || "GET", path, options.body || null]);
  if (path.endsWith("/runtime/kernel")) return { enabled: false, is_owner: true, can_run: false, reason: "off", assistant };
  if (path === "/api/editor/complete") return { completion: "x * 2", model: "coder", reason: "fits", cached: false };
  throw new Error("unexpected " + path);
} };
const owner = { viewer: { is_owner: true } }, other = { viewer: { is_owner: false } };
const ask = (info) => kernelCall(bridge, info, "assist.complete", { prefix: "y = ", suffix: "", language: "python" })
  .then((answer) => answer, (error) => ({ refused: error.message, status: error.status }));
const before = await ask(owner);
await kernelCall(bridge, owner, "kernel.state", {});
const stillOff = await ask(owner);
assistant = true;
await kernelCall(bridge, owner, "kernel.state", {});
const on = await ask(owner);
const notOwner = await ask(other);
const long = await kernelCall(bridge, owner, "assist.complete", { prefix: "a".repeat(9000), suffix: "b".repeat(9000) });
console.log(JSON.stringify({ before, stillOff, on, notOwner, calls, long }));
""")
    assert out["before"]["status"] == 403 and "interface.notebook_assistant" in out["before"]["refused"]
    assert out["stillOff"]["status"] == 403 and out["notOwner"]["status"] == 403
    assert out["on"] == {"completion": "x * 2", "model": "coder", "reason": "fits", "from": "model"}
    posts = [call for call in out["calls"] if call[1] == "/api/editor/complete"]
    assert len(posts) == 2                                                 # the refused ones never reached the engine
    assert posts[0] == ["POST", "/api/editor/complete", {"prefix": "y = ", "suffix": "", "language": "python",
                                                         "path": "", "related": []}]
    assert len(posts[1][2]["prefix"]) == 8000 and len(posts[1][2]["suffix"]) == 8000


@needs_node
def test_a_cells_code_actions_pass_both_bridges_and_the_menu_keeps_its_five():
    page = json.dumps(BRIDGE_SOURCE)
    out = run_node(SETUP + f"const PAGE_SOURCE = {page};\n" + r"""
const notices = [];
const watched = new ArtifactBridge({ frame, artifactId: "art1", client, onNotice: (method, params) => notices.push(params) });
const address = watched.frameSource("/a/art1/");
const parentWindow = { postMessage(data) { watched.handle({ source: frameWindow, origin: "null", data }); } };
const pageWindow = { parent: parentWindow, addEventListener() {} };
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow,
  { hash: new URL(address, "http://x").hash, pathname: "/a/art1/", search: "" }, { replaceState() {} });
const api = pageWindow.carlegid;
for (const action of ["fix", "refactor", "tests", "bugs", "rm -rf"]) {
  api.selection(`code for ${action}`, { selector: ".nb-cell" }, action);
  await new Promise((resolve) => setTimeout(resolve, 320));
}
const { actionText, QUICK_ACTIONS } = await import("__JS__/components/artifact_chat_chip.js");
console.log(JSON.stringify({ notices: notices.map((n) => n.action), menu: api.askActions.map((a) => a.action),
  assist: typeof api.assist.complete, frozen: Object.isFrozen(api.assist), method: bridgeModule.METHODS["assist.complete"],
  texts: ["refactor", "tests", "bugs", "fix"].map((action) => actionText(action, "df.groupby('a')\n  .sum()")),
  quick: QUICK_ACTIONS }));
""")
    assert out["notices"] == ["fix", "refactor", "tests", "bugs", "ask"]
    assert out["menu"] == ["improve", "explain", "shorten", "translate", "ask"]
    assert out["assist"] == "function" and out["frozen"] is True and out["method"] == "kernel"
    assert out["texts"] == ["Refactor this notebook code, same behaviour: «df.groupby('a') .sum()»",
                            "Write tests for this notebook code: «df.groupby('a') .sum()»",
                            "Find the bugs in this notebook code: «df.groupby('a') .sum()»",
                            "Fix this error of a notebook cell: «df.groupby('a') .sum()»"]
    assert set(CODE_ACTIONS) <= set(out["quick"])
