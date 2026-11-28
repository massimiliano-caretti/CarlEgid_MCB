"""
Settings > Native connectors (interface/js/components/connectors_settings.js, connectors_dialog.js; CN-9, owner
2026-10-29): the catalogue by area with each connector's state and secret source, the archived MCP entries with their
successor; the dialog offers writes only when the entry can write (never for a read-only one), the reads' permission
(ask / trusted reads), a secret field that is sent once and cleared, and the OAuth sign-in that remembers the
connector for main.js and sends the browser to the provider.
"""

from __future__ import annotations

import subprocess

import pytest

from tests.interface.test_review_interface import JS, needs_node, run_node

VIEW = """
const base = { status: "native", self_hosted: false, default_url: "", has_writes: true, read_only: false, auth: "bearer",
  oauth: false, needs_secret: true, secret_hint: "API token", account_hint: "", notes: "", options_known: [],
  defaults: {}, choices: {}, enabled: false, url: "", account: "", writes: false, permission: "ask", verify_tls: true,
  options: {}, secret: "none", secret_env: "CARLEGID_CONNECTOR_X", problem: "", tool: "", summary: "a service" };
const view = { groups: ["documents", "work", "commerce"], archived_mcp: [
    { id: "github", name: "GitHub", replaced_by: "github-remote", replaced_by_name: "GitHub (official server)" }],
  connectors: [
    { ...base, name: "todoist", label: "Todoist", group: "work", enabled: true, permission: "auto", secret: "file", tool: "connector_todoist" },
    { ...base, name: "stripe", label: "Stripe", group: "commerce", has_writes: false, read_only: true },
    { ...base, name: "google", label: "Google Workspace", group: "documents", auth: "oauth2", oauth: true },
  ] };
const calls = [];
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (url === "/api/connectors") return view;
  if (url.endsWith("/oauth/start")) return { authorization_url: "https://accounts.google.com/o/oauth2/v2/auth?state=s", redirect_uri: "http://localhost:8781/" };
  return { ...view.connectors[0], secret: "file" };
} };
globalThis.location = { origin: "http://localhost:8781", search: "", assign() {} };
const dialog = () => document.getElementById("dialog-layer");
const byTag = (root, tag) => walk(root).filter((n) => n.tagName === tag);
"""


@needs_node
def test_the_list_groups_the_catalogue_and_names_the_mcp_successors():
    out = run_node(VIEW + """
const { renderNativeConnectors } = await import("__JS__/components/connectors_settings.js");
const body = document.createElement("div");
await renderNativeConnectors(body, client);
console.log(JSON.stringify({ text: body.textContent, summaries: byTag(body, "SUMMARY").map((n) => n.textContent), calls }));
""")
    assert out["calls"] == [{"url": "/api/connectors", "method": "GET", "body": None}]
    assert out["summaries"] == ["Documents and knowledge · 0 on of 1", "Work and projects · 1 on of 1",
                                "CRM and commerce · 0 on of 1"]
    assert "trusted reads" in out["text"] and "secret saved" in out["text"] and "no secret" in out["text"]
    assert "GitHub: no longer maintained, use GitHub (official server) instead" in out["text"]


@needs_node
def test_a_read_only_entry_offers_no_writes_and_a_change_is_sent_as_typed():
    out = run_node(VIEW + """
const { renderNativeConnectors } = await import("__JS__/components/connectors_settings.js");
const body = document.createElement("div");
await renderNativeConnectors(body, client);
buttonWithText(body, "Edit").click();                                      // Google (the first group)
const first = dialog().textContent;
dialog().replaceChildren();
const stripeEdit = walk(body).filter((n) => n.tagName === "BUTTON" && n.textContent === "Edit")[2];
stripeEdit.click();
const stripe = dialog().textContent;
const stripeCheckboxes = byTag(dialog(), "INPUT").filter((n) => n.attrs.type === "checkbox").length;
dialog().replaceChildren();
walk(body).filter((n) => n.tagName === "BUTTON" && n.textContent === "Edit")[1].click();   // Todoist
const inputs = byTag(dialog(), "INPUT");
const [enabled, writes] = inputs.filter((n) => n.attrs.type === "checkbox");
enabled.checked = true; writes.checked = true;
byTag(dialog(), "SELECT")[0].value = "auto";
buttonWithText(dialog(), "Save").click();
await tick(); await tick();
const secret = inputs.find((n) => n.attrs.type === "password");
console.log(JSON.stringify({ first, stripe, stripeCheckboxes, put: calls.find((c) => c.method === "PUT"),
  secretType: secret && secret.attrs.type }));
""")
    assert "Sign in with Google Workspace" in out["first"] and "register this redirect address" in out["first"]
    assert "Read-only in CarlEgid" in out["stripe"] and "Allow its writes" not in out["stripe"]
    assert out["stripeCheckboxes"] == 1                                        # on / off only
    assert out["put"] == {"url": "/api/connectors/todoist", "method": "PUT",
                          "body": {"enabled": True, "permission": "auto", "options": {}, "writes": True}}
    assert out["secretType"] == "password"


@needs_node
def test_the_secret_is_sent_once_and_cleared_from_the_page():
    out = run_node(VIEW + """
const { renderNativeConnectors } = await import("__JS__/components/connectors_settings.js");
const body = document.createElement("div");
await renderNativeConnectors(body, client);
walk(body).filter((n) => n.tagName === "BUTTON" && n.textContent === "Edit")[1].click();   // Todoist
const secret = byTag(dialog(), "INPUT").find((n) => n.attrs.type === "password");
secret.value = "  tok-123  ";
buttonWithText(dialog(), "Save the secret").click();
await tick(); await tick();
console.log(JSON.stringify({ sent: calls.filter((c) => c.url.endsWith("/secret")), left: secret.value,
  remove: Boolean(buttonWithText(dialog(), "Remove the secret")) }));
""")
    assert out["sent"] == [{"url": "/api/connectors/todoist/secret", "method": "PUT", "body": {"secret": "tok-123"}}]
    assert out["left"] == "" and out["remove"] is True


@needs_node
def test_the_sign_in_remembers_the_connector_and_goes_to_the_provider():
    out = run_node(VIEW + """
const stored = {};
globalThis.sessionStorage = { setItem: (k, v) => { stored[k] = v; }, getItem: (k) => stored[k] ?? null, removeItem: (k) => { delete stored[k]; } };
// the app's own yes/no dialog (askConfirm) answered "yes", as the user would (it replaced window.confirm)
setInterval(() => {
  const layer = document.getElementById("dialog-layer");
  const question = layer && walk(layer).find((n) => n.classList?.contains("confirm-dialog"));
  const yes = question && walk(question).filter((n) => n.tagName === "BUTTON" && (n.classList.contains("primary") || n.classList.contains("danger"))).pop();
  if (yes) yes.click();
}, 0);                                   // the harness ends with process.exit(0)
const { startConnectorSignIn, completeConnectorSignIn, CONNECTOR_OAUTH_PENDING } = await import("__JS__/components/connectors_dialog.js");
const assigned = [];
const location = { origin: "http://localhost:8781", assign: (url) => assigned.push(url) };
await startConnectorSignIn(view.connectors[2], client, "cid", "", location);
await completeConnectorSignIn(client, new URLSearchParams("state=s1&code=c1"));
console.log(JSON.stringify({ stored, key: CONNECTOR_OAUTH_PENDING, assigned, calls: calls.slice(-2) }));
""")
    assert out["stored"] == {out["key"]: "google"}
    assert out["assigned"] == ["https://accounts.google.com/o/oauth2/v2/auth?state=s"]
    assert out["calls"] == [
        {"url": "/api/connectors/google/oauth/start", "method": "POST",
         "body": {"origin": "http://localhost:8781", "client_id": "cid", "client_secret": ""}},
        {"url": "/api/connectors/oauth/complete", "method": "POST", "body": {"state": "s1", "code": "c1", "error": ""}}]


@needs_node
def test_the_s3_profiles_are_listed_read_only_with_their_trust_and_secret():
    out = run_node(VIEW + """
const { openConnectorDialog } = await import("__JS__/components/connectors_dialog.js");
openConnectorDialog({ ...base, name: "s3", label: "S3", has_writes: false, read_only: true, profiles: {
  aws: { permission: "ask", secret: "env", secret_env: "CARLEGID_CONNECTOR_S3_AWS" },
  minio: { permission: "auto", secret: "none", secret_env: "CARLEGID_CONNECTOR_S3_MINIO" } } }, client, () => {});
const text = dialog().textContent;
dialog().replaceChildren();
openConnectorDialog({ ...base, name: "todoist", label: "Todoist" }, client, () => {});
console.log(JSON.stringify({ text, plain: dialog().textContent }));
""")
    assert "aws: Ask before each read, set in the environment (CARLEGID_CONNECTOR_S3_AWS)" in out["text"]
    assert "minio: Trusted reads: no dialog, no secret (CARLEGID_CONNECTOR_S3_MINIO)" in out["text"]
    assert "Profiles" in out["text"] and "Profiles" not in out["plain"]


@needs_node
@pytest.mark.parametrize("name", ["components/connectors_settings.js", "components/connectors_dialog.js", "main.js",
                                  "components/settings_integrations.js", "components/settings_panel.js"])
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
