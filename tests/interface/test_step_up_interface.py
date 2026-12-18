"""
SR26-06 in the interface (interface/js/api/step_up.js, components/step_up_dialog.js, EngineClient.request), in node
with the fake DOM of test_artifacts_interface.py:

  - a 403 with X-CarlEgid-Step-Up opens "Confirm it's you"; the password goes to POST /api/auth/verify and the refused
    change is sent once more; a wrong password stays in the dialog with its reason; Cancel leaves the change undone
    and its error is the engine's as before;
  - a 403 without the header (an ordinary refusal) opens nothing;
  - the dialog is not loaded at start-up, and nothing of it is in the chat bar.
"""

from __future__ import annotations

from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_pronunciation_editor import module_graph

ROOT = Path(__file__).resolve().parents[2]

SETUP = r"""
// What field_error.js needs beyond the shared fake DOM
Node.prototype.after = function (node) { const parent = this.parentNode; node.parentNode = parent;
  parent.children.splice(parent.children.indexOf(this) + 1, 0, node); };
Node.prototype.removeAttribute = function (name) { delete this.attrs[name]; };
const { EngineClient } = await import("__JS__/api/engine_client.js");
const sent = [];
let verifyAnswers = [];
let changeAnswers = [];
const reply = (status, body, stepUp = false) => ({ ok: status < 400, status, statusText: String(status),
  headers: { get: (name) => (name.toLowerCase() === "content-type" ? "application/json"
                               : name.toLowerCase() === "x-carlegid-step-up" && stepUp ? "required" : null) },
  json: async () => body });
globalThis.fetch = async (url, options) => {
  const path = url.replace("http://engine", "");
  sent.push({ path, body: options.body ? JSON.parse(options.body) : null });
  if (path === "/api/auth/verify") return verifyAnswers.shift();
  return changeAnswers.shift();
};
const client = new EngineClient("http://engine");
const dialogOpen = () => byClass(layer, "step-up-dialog")[0];
const waitFor = async (check) => { for (let i = 0; i < 50 && !check(); i += 1) await tick(); return check(); };
"""


@needs_node
def test_a_refused_change_asks_the_password_and_is_sent_again():
    out = run_node(SETUP + r"""
changeAnswers = [reply(403, { detail: "This change needs a recent sign-in: enter your password again" }, true),
                 reply(200, { id: "u2", username: "anna" })];
verifyAnswers = [reply(400, { detail: "Wrong password" }), reply(200, { verified: true, valid_until: "x" })];
const result = client.request("/api/auth/users", { method: "POST", body: { username: "anna", password: "p" } });
await waitFor(dialogOpen);
const dialog = dialogOpen();
const input = walk(dialog).find((n) => n.tagName === "input");
input.value = "not it";
await buttonsNamed(dialog, "Confirm")[0].click();
await tick();
const wrongShown = walk(layer).some((n) => n.className.includes("field-error") && n.textContent.includes("Wrong password"));
const stillOpen = Boolean(dialogOpen());
input.value = "the right password";
await buttonsNamed(dialog, "Confirm")[0].click();
const answer = await result;
console.log(JSON.stringify({ answer, wrongShown, stillOpen, closed: !dialogOpen(),
  paths: sent.map((s) => s.path), verify: sent.filter((s) => s.path === "/api/auth/verify").map((s) => s.body.password),
  type: input.attrs.type, autocomplete: input.attrs.autocomplete }));
""")
    assert out["answer"] == {"id": "u2", "username": "anna"}
    assert out["wrongShown"] and out["stillOpen"] and out["closed"]
    assert out["paths"] == ["/api/auth/users", "/api/auth/verify", "/api/auth/verify", "/api/auth/users"]
    assert out["verify"] == ["not it", "the right password"]
    assert out["type"] == "password" and out["autocomplete"] == "current-password"


@needs_node
def test_cancel_leaves_the_change_undone_and_an_ordinary_403_asks_nothing():
    out = run_node(SETUP + r"""
changeAnswers = [reply(403, { detail: "This change needs a recent sign-in: enter your password again" }, true)];
const first = client.request("/api/api-keys", { method: "POST", body: { name: "k" } }).catch((e) => ({ error: e.message, status: e.status }));
await waitFor(dialogOpen);
await buttonsNamed(dialogOpen(), "Cancel")[0].click();
const cancelled = await first;
changeAnswers = [reply(403, { detail: "This feature is reserved for the owner of CarlEgid" })];
const plain = await client.request("/api/backups", { method: "POST" }).catch((e) => ({ error: e.message, status: e.status }));
console.log(JSON.stringify({ cancelled, plain, opened: Boolean(dialogOpen()), paths: sent.map((s) => s.path) }));
""")
    assert out["cancelled"] == {"error": "This change needs a recent sign-in: enter your password again", "status": 403}
    assert out["plain"]["status"] == 403 and not out["opened"]
    assert out["paths"] == ["/api/api-keys", "/api/backups"]                     # nothing verified, nothing repeated


def test_the_dialog_loads_only_when_asked_and_stays_out_of_the_chat_bar():
    graph = module_graph()
    assert not [name for name in graph if "step_up_dialog" in name]
    step_up = (ROOT / "interface" / "js" / "api" / "step_up.js").read_text(encoding="utf-8")
    assert 'import("../components/step_up_dialog.js")' in step_up
    composer = (ROOT / "interface" / "js" / "components" / "composer.js").read_text(encoding="utf-8")
    assert "step_up" not in composer
