"""
PC-3.3 in the interface (node with the small fake DOM of test_review_interface.py):

  - components/remote_isolation_settings.js: what runs a remote host's commands in plain words (isolated with
    bubblewrap / firejail / a container, none found, refused, not checked, a probe error); Settings > Programming's
    "Remote workspaces (SSH)" lists only the allowed hosts, each with "Check now" (POST /api/remote/isolation with
    the host's name, the state replaced by the answer), and says so when no host is allowed;
  - the tool card's badge says which remote host ran the command (sandbox_badge.js);
  - every new or changed script parses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

CHANGED_JS = ["components/remote_isolation_settings.js", "components/remote_workspace.js",
              "components/sandbox_badge.js", "components/session_container_settings.js"]

IMPORTS = """
const { isolationText, renderRemoteIsolationSettings } =
  await import("__JS__/components/remote_isolation_settings.js");
const { sandboxText } = await import("__JS__/components/sandbox_badge.js");
"""


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


@needs_node
def test_the_state_of_a_remote_sandbox_in_plain_words():
    out = run_node(IMPORTS + """
    const say = (isolation) => isolationText(isolation);
    console.log(JSON.stringify({
      bwrap: say({ kind: "bubblewrap" }), container: say({ kind: "container", runtime: "podman", image: "py:3" }),
      none: say({ kind: "none" }), refused: say({ kind: "refused", image: "py:3" }), unknown: say(null),
      error: say({ kind: "bubblewrap", error: "ssh: timed out" }),
      badge: sandboxText({ kind: "bubblewrap", remote: "build" }),
    }));
    """)
    assert out["bwrap"] == {"icon": "🛡", "ready": True, "text": "Isolated with bubblewrap."}
    assert out["container"]["text"] == "Isolated in a podman container (py:3)."
    assert not out["none"]["ready"] and "without a sandbox, the secret variables removed" in out["none"]["text"]
    assert "refused" in out["refused"]["text"] and "py:3" in out["refused"]["text"]
    assert out["unknown"]["text"] == "Not checked yet."
    assert not out["error"]["ready"] and out["error"]["text"].endswith("Cannot be checked now: ssh: timed out")
    assert out["badge"]["text"] == "Bubblewrap · on build" and out["badge"]["kind"] == "bubblewrap"


@needs_node
def test_settings_list_the_allowed_hosts_and_check_one_again():
    out = run_node(IMPORTS + """
    const asked = [];
    const hosts = [{ name: "build", allowed: true, isolation: { kind: "none" } },
                   { name: "alias-only", allowed: false }];
    const client = { request: async (path, options) => { asked.push([path, options?.body || null]);
      if (path === "/api/remote/hosts") return { hosts };
      return { isolation: { kind: "bubblewrap" } }; } };
    const body = renderRemoteIsolationSettings(document.createElement("div"), client);
    await tick(); await tick();
    const list = body.children[2].children[0];
    const item = list.children[0];
    const before = { text: item.textContent, cls: item.className };
    item.children.find((n) => n.tagName === "BUTTON").click();
    await tick(); await tick();
    const empty = renderRemoteIsolationSettings(document.createElement("div"),
      { request: async () => ({ hosts: [{ name: "alias-only", allowed: false }] }) });
    await tick(); await tick();
    console.log(JSON.stringify({
      title: body.children[0].textContent, rows: list.children.length, before, asked,
      after: { text: item.textContent, cls: item.className }, empty: empty.children[2].children[0].textContent,
    }));
    """)
    assert out["title"] == "Remote workspaces (SSH)" and out["rows"] == 1
    assert out["before"]["text"].startswith("build") and "No isolation found there" in out["before"]["text"]
    assert out["before"]["cls"] == "session-project state-missing"
    assert out["asked"] == [["/api/remote/hosts", None], ["/api/remote/isolation", {"host": "build"}]]
    assert "Isolated with bubblewrap." in out["after"]["text"]
    assert out["after"]["cls"] == "session-project state-present"
    assert out["empty"].startswith("No SSH host allowed yet")
