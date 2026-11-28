"""
Settings > Plugins (interface/js/components/plugin_settings.js): the installed list shows every hook's exact command
and each server's command line, the hooks / MCP groups offer "Approve" only after a dialog that repeats them (and send
the digest); a folder preview lists the contents and "Install" repeats the preview's digest; a git URL is downloaded
only after the owner confirms (declined: no request at all); the section is listed among the owner's integrations.
"""

from __future__ import annotations

import shutil
import subprocess

from tests.interface.test_review_interface import JS, needs_node, run_node

DATA = """
const contents = {
  commands: [{ name: "tools:review", description: "Review the change", problem: "" }],
  agents: [{ name: "tools:critic", description: "A strict reviewer", problem: "" }],
  skills: [], hooks: [{ event: "PreToolUse", matcher: "Bash", command: "./guard.sh --strict", timeout: 9 }],
  mcp_servers: [{ name: "db", transport: "stdio", command: "uvx", args: ["db-server"], url: "", env: ["DB_TOKEN"], headers: [] }],
};
const installed = { plugins: [{ name: "tools", version: "1.0", description: "Team tools", source: { kind: "folder", location: "/src/tools" },
  enabled: true, status: "active", digest: "d1", hooks_approved: false, mcp_approved: false, problem: "", ...contents }] };
const preview = { preview_id: "p1", preview: { name: "fresh", version: "2.0", description: "New", author: "", digest: "d2",
  problems: [], installed: null, ...contents } };
function fakeClient(calls) {
  return { request: async (url, options) => {
    calls.push({ url, method: options?.method || "GET", body: options?.body || null });
    if (url === "/api/plugins/preview") return preview;
    return installed;
  } };
}
"""


@needs_node
def test_installed_list_groups_need_a_dialog_and_send_the_digest():
    out = run_node(DATA + """
const { renderPluginSettings } = await import("__JS__/components/plugin_settings.js");
const calls = [], asked = [];
const confirm = async (title, message) => { asked.push(message); return true; };
const body = document.createElement("div");
await renderPluginSettings(body, fakeClient(calls), { confirm });
const text = body.textContent;
buttonWithText(body, "Approve hooks").click();
await tick(); await tick();
buttonWithText(body, "Approve MCP servers").click();
await tick(); await tick();
console.log(JSON.stringify({ calls, asked, text }));
""")
    assert out["calls"][0] == {"url": "/api/plugins", "method": "GET", "body": None}
    assert "[PreToolUse Bash] $ ./guard.sh --strict" in out["text"] and "db: $ uvx db-server (variables: DB_TOKEN)" in out["text"]
    assert "/tools:review" in out["text"] and "tools:critic" in out["text"]
    assert "./guard.sh --strict" in out["asked"][0] and "uvx db-server" in out["asked"][1]
    consents = [c for c in out["calls"] if c["url"] == "/api/plugins/tools/consent"]
    assert [c["body"] for c in consents] == [{"group": "hooks", "digest": "d1", "approved": True},
                                             {"group": "mcp", "digest": "d1", "approved": True}]


@needs_node
def test_folder_preview_then_install_with_its_digest_and_git_needs_confirmation():
    out = run_node(DATA + """
const { renderPluginSettings } = await import("__JS__/components/plugin_settings.js");
const calls = [];
let allow = false;
const confirm = async () => allow;
const body = document.createElement("div");
await renderPluginSettings(body, fakeClient(calls), { confirm });
const input = walk(body).find((n) => n.tagName === "INPUT");
const select = walk(body).find((n) => n.tagName === "SELECT");
input.value = "/src/fresh";
buttonWithText(body, "Preview").click();
await tick(); await tick();
const previewText = body.textContent;
buttonWithText(body, "Install").click();
await tick(); await tick();
const before = calls.length;
select.value = "git"; input.value = "https://git.example.org/p.git";
buttonWithText(body, "Preview").click();
await tick(); await tick();
const declined = calls.length - before;
allow = true;
buttonWithText(body, "Preview").click();
await tick(); await tick();
console.log(JSON.stringify({ calls, previewText, declined }));
""")
    calls = out["calls"]
    assert calls[1] == {"url": "/api/plugins/preview", "method": "POST",
                        "body": {"kind": "folder", "location": "/src/fresh", "entry": "", "confirmed": False}}
    assert "fresh 2.0" in out["previewText"] and "Digest: d2" in out["previewText"] and "./guard.sh --strict" in out["previewText"]
    assert calls[2] == {"url": "/api/plugins/install", "method": "POST", "body": {"preview_id": "p1", "digest": "d2"}}
    assert out["declined"] == 0
    assert calls[-1]["body"] == {"kind": "git", "location": "https://git.example.org/p.git", "entry": "", "confirmed": True}


def test_syntax_labels_collected_and_listed_among_the_owners_sections():
    if shutil.which("node"):
        result = subprocess.run(["node", "--check", str(JS / "components" / "plugin_settings.js")],
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
    from tests.support.script_folders import add_script_folders
    add_script_folders("i18n")
    import extract_i18n

    keys = set(extract_i18n.collect_keys())
    assert {"Plugins", "Approve hooks", "Local folder", "changed on disk: review it again"} <= keys
    sections = (JS / "components" / "settings_integrations.js").read_text(encoding="utf-8")
    assert '["coding", renderPluginSettings]' in sections
