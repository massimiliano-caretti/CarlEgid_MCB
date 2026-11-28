"""
The owner's artifact decisions of 2026-11-16 in the interface, in node with the fake DOM:
  - "Allow / Always allow": a page's first call of a capability the engine names in `consent` asks once per opening;
    "Always allow" is saved (PUT .../runtime/grants/{capability}), Cancel refuses the call, other capabilities and
    CarlEgid's kinds (no `consent`) never ask (artifact_consent.js through artifact_bridge.js);
  - Settings > Artifacts lists what is always allowed and revokes it (artifact_settings.js renderGrants);
  - "Add a person": the known accounts in the list, any other found by its exact name (artifact_share_people.js);
  - the artifact chat pane's turns carry self_note: false (artifact_chat_pane.js turnPayload).
"""

from __future__ import annotations

from tests.interface.test_artifact_bridge import SETUP
from tests.interface.test_artifacts_interface import needs_node as needs_node_dom, run_node as run_dom
from tests.interface.test_review_interface import needs_node as needs_node_settings, run_node as run_settings
from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_a_page_asks_before_its_first_use_and_always_allow_is_saved():
    out = run_node(SETUP + r"""
const calls = [];
const viewer = { async request(path, options = {}) {
  calls.push([options.method || "GET", path, options.body || null]);
  if (path.endsWith("/capabilities")) return { artifact_id: "art7", declared: ["db", "storage"], ask_permission: "unset",
    viewer: { user_id: "u1", display_name: "Ada", is_owner: true }, consent: ["db"], always: [] };
  if (path.includes("/grants/")) return { capability: "db", always: true };
  if (path.includes("/db/") || path.includes("/storage")) return { id: "v1", version: 1, keys: [] };
  throw new Error("unexpected " + path);
} };
let asked = [], answer = "";
const make = () => { const made = new ArtifactBridge({ frame, artifactId: "art7", client: viewer, title: "Votes",
  confirmConsent: async (title, capability) => { asked.push(`${title}:${capability}`); return answer; } });
  made.frameSource("/a/art7/"); return made; };
const page = make();
const outcome = async (bridge, method, params) => { try { await bridge.dispatch(method, params); return "ok"; } catch (e) { return `${e.status} ${e.message}`; } };
const refused = await outcome(page, "db.get", { collection: "votes", id: "v1" });
answer = "once";
const both = await Promise.all([outcome(page, "db.get", { collection: "votes", id: "v1" }), outcome(page, "db.list", { collection: "votes" })]);
const again = await outcome(page, "db.get", { collection: "votes", id: "v1" });
const storage = await outcome(page, "storage.keys", {});
const askedOnce = asked.length;
answer = "always";
const next = make();
const always = await outcome(next, "db.get", { collection: "votes", id: "v1" });
console.log(JSON.stringify({ refused, both, again, storage, askedOnce, asked, always,
  saved: calls.filter((c) => c[1].includes("/grants/")) }));
""")
    assert out["refused"].startswith("403 Not allowed: its shared data")
    assert out["both"] == ["ok", "ok"] and out["again"] == "ok" and out["storage"] == "ok"
    assert out["askedOnce"] == 2                                   # the refused one, then one for the two calls at once
    assert out["asked"] == ["Votes:db", "Votes:db", "Votes:db"] and out["always"] == "ok"
    assert out["saved"] == [["PUT", "/api/artifacts/art7/runtime/grants/db", {"always": True}]]


@needs_node_settings
def test_settings_lists_the_always_allowed_and_revokes_them():
    out = run_settings("""
const { renderArtifactSettings } = await import("__JS__/components/artifact_settings.js");
const calls = [];
let grants = [{ artifact_id: "a1", title: "Votes", kind: "page", capability: "db", granted_at: "2026-11-16" }];
const client = { request: async (url, options) => {
  calls.push([options?.method || "GET", url]);
  if (url.startsWith("/api/artifact-grants")) {
    if (options?.method === "DELETE") grants = [];
    return { grants };
  }
  return { ask: "ask", connectors: "ask", choices: ["ask", "never"] };
} };
const body = document.createElement("div");
await renderArtifactSettings(body, client);
const rows = () => walk(body).filter((n) => (n.className || "").includes("artifact-grant") && n.tagName === "LI").map((n) => n.textContent);
const before = rows();
const revoke = walk(body).find((n) => n.tagName === "BUTTON" && n.textContent === "Revoke");
await revoke.click(); await tick(); await tick();
console.log(JSON.stringify({ before, after: rows(), calls, empty: body.textContent.includes("No artifact is always allowed") }));
""")
    assert out["before"] == ["Votes · its shared dataRevoke"] and out["after"] == [] and out["empty"]
    assert ["DELETE", "/api/artifact-grants/a1/db"] in out["calls"]


@needs_node_dom
def test_add_a_person_offers_the_known_and_finds_the_others_and_the_pane_turns_off_the_self():
    out = run_dom("""
const { renderPeople, offered } = await import("__JS__/components/artifact_share_people.js");
const { turnPayload } = await import("__JS__/components/artifact_chat_pane.js");
const client = fakeClient({ "/api/artifacts/a1/members": (path) => (path.includes("find=Eve")
  ? { members: [], candidates: [{ user_id: "u2", display_name: "Ada" }], found: [{ user_id: "u3", display_name: "Eve" }] }
  : { members: [], candidates: [{ user_id: "u2", display_name: "Ada" }], found: [] }) });
const section = document.createElement("section");
await renderPeople(section, { client, artifact: { id: "a1" } });
const options = () => walk(walk(section).find((n) => n.tagName === "select" && n.attrs["aria-label"] === "Person to add")).filter((n) => n.tagName === "option").map((n) => n.textContent);
const before = options();
const find = walk(section).find((n) => n.tagName === "input" && n.attrs["aria-label"] === "Find an account by its exact name or username");
find.value = "Eve";
await buttonsNamed(section, "Find")[0].click(); await tick();
console.log(JSON.stringify({ before, after: options(), paths: client.calls.map((c) => c.path),
  merged: offered([{ user_id: "u2" }], [{ user_id: "u2" }, { user_id: "u3" }]).map((p) => p.user_id),
  payload: turnPayload({ chatId: "c1", text: "x", attachmentIds: [], artifactId: "a1" }) }));
""")
    assert out["before"] == ["Choose a person…", "Ada"] and out["after"] == ["Choose a person…", "Eve", "Ada"]
    assert "/api/artifacts/a1/members?find=Eve" in out["paths"] and out["merged"] == ["u2", "u3"]
    assert out["payload"]["self_note"] is False and out["payload"]["artifact_id"] == "a1"
