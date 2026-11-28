"""
Settings > Integrations: the mail account's OAuth2 sign-in (interface/js/components/mail_signin.js, owner
2026-10-29, CN-8): nothing for a password account; for an oauth2 account the state, the redirect address to
register, the client id / secret fields and "Sign in with Microsoft"; the client secret is cleared from the page
once sent; the flow is remembered for main.js and the browser goes to the provider; the completion posts the state
and the code to /api/email/oauth/complete.
"""

from __future__ import annotations

import subprocess

import pytest

from tests.interface.test_review_interface import JS, needs_node, run_node

SETUP = """
const calls = [];
let status = { auth: "oauth2", state: "missing", provider: "microsoft", label: "Microsoft", tenant: "common" };
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (url === "/api/email/oauth/start") return { authorization_url: "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?state=s", redirect_uri: "http://localhost:8771/" };
  return status;
} };
globalThis.location = { origin: "http://localhost:8771", search: "", assign() {} };
const stored = {};
globalThis.sessionStorage = { setItem: (k, v) => { stored[k] = v; }, getItem: (k) => stored[k] ?? null, removeItem: (k) => { delete stored[k]; } };
// the app's own yes/no dialog (askConfirm) answered "yes", as the user would (it replaced window.confirm)
setInterval(() => {
  const layer = document.getElementById("dialog-layer");
  const question = layer && walk(layer).find((n) => n.classList?.contains("confirm-dialog"));
  const yes = question && walk(question).filter((n) => n.tagName === "BUTTON" && (n.classList.contains("primary") || n.classList.contains("danger"))).pop();
  if (yes) yes.click();
}, 0);                                   // the harness ends with process.exit(0)
"""


@needs_node
def test_a_password_account_shows_nothing():
    out = run_node(SETUP + """
status = { auth: "password", state: "password", provider: "", label: "", tenant: "" };
const { renderMailSignIn } = await import("__JS__/components/mail_signin.js");
const body = document.createElement("div");
await renderMailSignIn(body, client);
console.log(JSON.stringify({ text: body.textContent, calls }));
""")
    assert out["text"] == ""
    assert out["calls"] == [{"url": "/api/email/oauth", "method": "GET", "body": None}]


@needs_node
def test_the_sign_in_card_sends_the_client_and_goes_to_microsoft():
    out = run_node(SETUP + """
const { renderMailSignIn, completeMailSignIn, MAIL_OAUTH_PENDING } = await import("__JS__/components/mail_signin.js");
const body = document.createElement("div");
await renderMailSignIn(body, client);
const text = body.textContent;
const inputs = walk(body).filter((n) => n.tagName === "INPUT");
const [clientId, secret] = inputs;
clientId.value = " app-id "; secret.value = "s3cret";
const assigned = [];
globalThis.window.location.assign = (url) => assigned.push(url);
buttonWithText(body, "Sign in with Microsoft").click();
await tick(); await tick();
await completeMailSignIn(client, new URLSearchParams("state=s1&code=c1"));
console.log(JSON.stringify({ text, left: secret.value, secretType: secret.attrs.type, stored, key: MAIL_OAUTH_PENDING,
  calls: calls.slice(1) }));
""")
    assert "Mail account sign-in" in out["text"] and "Not signed in" in out["text"]
    assert "http://localhost:8771/" in out["text"] and "Mobile and desktop applications" in out["text"]
    assert out["secretType"] == "password" and out["left"] == ""                    # never kept in the page
    assert out["stored"] == {out["key"]: "1"}
    assert out["calls"] == [
        {"url": "/api/email/oauth/start", "method": "POST",
         "body": {"origin": "http://localhost:8771", "client_id": "app-id", "client_secret": "s3cret"}},
        {"url": "/api/email/oauth/complete", "method": "POST", "body": {"state": "s1", "code": "c1", "error": ""}}]


@needs_node
def test_a_signed_in_account_can_sign_out():
    out = run_node(SETUP + """
status = { ...status, state: "signed_in" };
const { renderMailSignIn } = await import("__JS__/components/mail_signin.js");
const body = document.createElement("div");
await renderMailSignIn(body, client);
const text = body.textContent;
buttonWithText(body, "Sign out").click();
await tick(); await tick();
console.log(JSON.stringify({ text, calls }));
""")
    assert "Signed in" in out["text"]
    assert {"url": "/api/email/oauth", "method": "DELETE", "body": None} in out["calls"]


@needs_node
@pytest.mark.parametrize("name", ["components/mail_signin.js", "components/channel_settings.js"])
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
