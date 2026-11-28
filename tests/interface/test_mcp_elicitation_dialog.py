"""
The permission dialog when a connected MCP server asks the user (elicitation, engine/integrations/
mcp_client_features.py), in headless Chrome: a form built from the fields the engine sends (text, number, yes/no, one
choice, several choices), required fields checked by the browser before anything is sent, the values sent with the
decision; Decline sends a refusal without values; the URL mode shows the address and opens it only on the click.
"""

from __future__ import annotations

import html
import json
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.interface.test_interface_hardening import INTERFACE

CHROME = next((shutil.which(name) for name in ("google-chrome", "chromium", "chromium-browser")
               if shutil.which(name)), None)

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"></head><body>
<div class="dialog-layer" id="dialog-layer"></div>
<div class="toast-layer" id="toast-layer"></div>
<pre id="result"></pre>
<script type="module">
const { PermissionDialog } = await import("./interface/js/components/permission_dialog.js");
const out = {};
const sent = [];
const opened = [];
window.open = (url, target, features) => { opened.push([url, target, features]); return null; };
const dialogs = new PermissionDialog({ resolvePermission: async (...args) => { sent.push(args); } });
const layer = document.getElementById("dialog-layer");
const fields = [
  { name: "name", type: "string", title: "Your name", description: "As on the badge", required: true, enum: [], items: [] },
  { name: "age", type: "integer", title: "age", description: "", required: false, enum: [], items: [] },
  { name: "news", type: "boolean", title: "news", description: "", required: false, enum: [], items: [], default: true },
  { name: "color", type: "string", title: "color", description: "", required: false, enum: ["red", "blue"], items: [] },
  { name: "tags", type: "array", title: "tags", description: "", required: false, enum: [], items: ["a", "b"] },
];
dialogs.show({ request_id: "e1", tool: "mcp__store__elicitation", summary: "s", warning: "",
  elicitation: { mode: "form", server: "store", message: "Who are you?", fields } });
const form = layer.querySelector(".elicitation-form");
out.title = layer.querySelector(".dialog-title, h2")?.textContent || "";
out.message = layer.querySelector(".elicitation-message")?.textContent;
out.labels = [...form.querySelectorAll(".elicitation-label")].map((node) => node.textContent);
out.kinds = [...form.querySelectorAll("label.elicitation-field")].map((label) => {
  const input = label.querySelector("input, select");
  return input.tagName === "SELECT" ? "select" : input.type;
});
out.declineFocused = document.activeElement?.textContent;
const send = [...layer.querySelectorAll(".dialog-footer button")].find((b) => b.classList.contains("accent"));
send.click();                                          // the required name is empty: nothing is sent
await new Promise((r) => setTimeout(r, 20));
out.sentWithoutName = sent.length;
form.querySelector("input[type=text]").value = "Ada";
form.querySelector("input[type=number]").value = "36";
form.querySelector("select").value = "blue";
form.querySelector(".elicitation-choices input[value=b]").checked = true;
send.click();
await new Promise((r) => setTimeout(r, 20));
out.sent = sent.slice();
out.closed = layer.childElementCount;
// Decline: a refusal, no values
dialogs.show({ request_id: "e2", tool: "t", summary: "s", warning: "",
  elicitation: { mode: "form", server: "store", message: "?", fields: fields.slice(1) } });
[...layer.querySelectorAll(".dialog-footer button")].find((b) => !b.classList.contains("accent")).click();
await new Promise((r) => setTimeout(r, 20));
out.declined = sent[sent.length - 1];
// URL mode: the address, opened only on the click
dialogs.show({ request_id: "e3", tool: "t", summary: "s", warning: "",
  elicitation: { mode: "url", server: "store", message: "Sign in", url: "https://example.com/sign-in" } });
out.url = layer.querySelector(".elicitation-url")?.textContent;
out.openedBefore = opened.length;
layer.querySelector(".dialog-footer .button.accent").click();
await new Promise((r) => setTimeout(r, 20));
out.opened = opened;
out.urlSent = sent[sent.length - 1];
document.getElementById("result").textContent = JSON.stringify(out);
</script></body></html>
"""


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_the_form_the_decline_and_the_address_of_an_mcp_question(tmp_path):
    (tmp_path / "interface").symlink_to(INTERFACE, target_is_directory=True)
    (tmp_path / "page.html").write_text(PAGE, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/page.html"
        result = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                                 f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=10000",
                                 "--dump-dom", url], capture_output=True, text=True, timeout=120)
    finally:
        server.shutdown()
    marker = '<pre id="result">'
    assert marker in result.stdout, result.stderr[-2000:]
    out = json.loads(html.unescape(result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]))
    assert out["message"] == "Who are you?"
    assert out["labels"] == ["Your name *", "age", "news", "color", "tags"]
    assert out["kinds"] == ["text", "number", "checkbox", "select", "checkbox"]
    assert out["declineFocused"] == "Decline"
    assert out["sentWithoutName"] == 0
    assert out["sent"] == [["e1", "allow_once", {"name": "Ada", "age": "36", "news": True, "color": "blue",
                                                 "tags": ["b"]}]]
    assert out["closed"] == 0
    assert out["declined"] == ["e2", "deny", None]
    assert out["url"] == "https://example.com/sign-in" and out["openedBefore"] == 0
    assert out["opened"] == [["https://example.com/sign-in", "_blank", "noopener,noreferrer"]]
    assert out["urlSent"] == ["e3", "allow_once", None]
