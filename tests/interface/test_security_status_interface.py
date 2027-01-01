"""
SR26-38 in the interface (node with the small fake DOM of test_review_interface.py): Settings' "Security" section
(components/security_status.js, GET /api/system/security):

  - one line per item, the problems first (failed, unknown, not available, off, OK), each with its state as
    data-state, a pill with an icon hidden from screen readers AND a word, the plain reason and, where there is one,
    the fix; the summary counts each state;
  - the sandbox line shows its four checks and what is configured / available; "Run the test now" posts and redraws
    only that line;
  - private files: the fix is never applied by a click alone: the preview dialog lists every change with the command
    that undoes it, and only "Make private" posts the preview's token;
  - the audit log's finding offers "Accept the log as it is now" behind a confirmation;
  - an error of the request is shown in the section; Settings mounts the section for the owner only, loaded when it
    opens, and the chat composer is not touched; every new or changed script parses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

CHANGED_JS = ["components/security_status.js", "components/settings_panel.js"]

STATUS = """
const line = (id, state, reason = "", data = {}) => ({ id, state, reason, data });
const status = { checked_at: 1797600000, counts: { ok: 2, off: 1, unavailable: 1, unknown: 1, failed: 2 }, lines: [
  line("sandbox", "ok", "", { configured: { profile: "task", backend: "bubblewrap", seccomp: true },
    available: { bubblewrap: true, namespaces: true }, result: { checked_at: 1797600000, duration_ms: 78,
    checks: { network: { state: "pass", detail: "loopback only" }, resolver: { state: "pass", detail: "3 hidden" },
              ipc: { state: "pass", detail: "12 hidden" }, abstract: { state: "pass", detail: "Landlock scope" },
              seccomp: { state: "pass", detail: "seccomp mode 2" },
              home: { state: "pass", detail: "" } } } }),
  line("seal", "off", "off", { enabled: false, key_path: "/k/secrets.key" }),
  line("disk", "unknown", "device_unreadable", { method: "", device: "/dev/x" }),
  line("trap", "unavailable", "no_namespaces", { available: false }),
  line("private_files", "failed", "readable_by_others", { token: "tok1", entries_open: 3,
    open: [{ path: "/d/data", kind: "data_dir", mode: "0775" }, { path: "/d/data/x.json", kind: "entry", mode: "0644" }],
    changes: [{ path: "/d/data", mode: "0775", target: "0700", rollback: "chmod 0775 '/d/data'" }] }),
  line("audit", "failed", "older_copy", { lines: 4, unchained: 2, problems: [], checkpoint: { lines: 9, written_at: 1797500000 } }),
  line("web", "ok", "blocked", { blocked: true, refused: 0 }),
]};
"""

SCRIPT = STATUS + """
const { renderSecurityStatus } = await import("__JS__/components/security_status.js");
const posts = [];
const client = { request: async (path, options = {}) => {
  if (options.method === "POST") { posts.push([path, options.body || null]);
    if (path.endsWith("sandbox-test")) return { ...status.lines[0], state: "failed",
      data: { ...status.lines[0].data, result: { ...status.lines[0].data.result,
        checks: { ...status.lines[0].data.result.checks, home: { state: "fail", detail: "2 entries" } } } } };
    if (path.endsWith("private-files")) return { changed: [{ path: "/d/data" }], failed: [] };
    return { lines: 9, written_at: 1 }; }
  return status; } };
const place = document.createElement("div");
renderSecurityStatus(place, client);
await tick(); await tick(); await tick();
const view = place.children[2].children[0];
const summary = view.children[0];
const lines = view.children[1].children;
const byId = (id) => lines.find((n) => n.getAttribute("data-id") === id);
const sandbox = byId("sandbox");
const pill = sandbox.children[0].children[0];
const out = {
  title: place.children[0].textContent, busy: place.children[2].getAttribute("aria-busy"),
  order: lines.map((n) => n.getAttribute("data-state")), ids: lines.map((n) => n.getAttribute("data-id")),
  summary: summary.children.map((n) => n.textContent), iconHidden: pill.children[0].getAttribute("aria-hidden"),
  pill: pill.textContent, sandboxText: sandbox.children[1].textContent,
  checks: walk(sandbox).filter((n) => n._cls.has("security-check")).map((n) => [n.getAttribute("data-state"), n.textContent]),
  sealFix: walk(byId("seal")).filter((n) => n._cls.has("security-fix")).map((n) => n.textContent),
  privateText: byId("private_files").textContent,
  stylesheet: document.head.children.some((n) => n.getAttribute("href") === "css/security_status.css"),
};
buttonWithText(sandbox, "Run the test now").click();
await tick(); await tick();
out.afterTest = [byId("sandbox").getAttribute("data-state"),
  walk(byId("sandbox")).filter((n) => n._cls.has("security-check") && n.getAttribute("data-state") === "fail").length];
buttonWithText(byId("private_files"), "Make private…").click();
const layer = document.getElementById("dialog-layer");
out.previewPosts = posts.length;
out.preview = layer.textContent;
buttonWithText(layer, "Make private").click();
await tick(); await tick();
buttonWithText(byId("audit"), "Accept the log as it is now").click();
out.confirmText = layer.textContent;
buttonWithText(layer, "Accept").click();
await tick(); await tick();
out.posts = posts;
const failed = document.createElement("div");
renderSecurityStatus(failed, { request: async () => { throw new Error("owner only"); } });
await tick(); await tick(); await tick();
out.failed = failed.children[2].children[0].textContent;
console.log(JSON.stringify(out));
"""


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_settings_mounts_the_section_for_the_owner_and_leaves_the_composer_alone():
    settings = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert 'if (owner) mountLater(body, "div.security-settings", () => import("./security_status.js")' in settings
    for name in ("composer.js",):
        assert "security" not in (JS / "components" / name).read_text(encoding="utf-8").lower()


@needs_node
def test_the_section_tells_each_state_apart_and_fixes_only_after_a_preview():
    out = run_node(SCRIPT)
    assert out["title"] == "Security" and out["busy"] is None and out["stylesheet"] is True
    assert out["order"] == ["failed", "failed", "unknown", "unavailable", "off", "ok", "ok"]
    assert out["ids"][:2] == ["private_files", "audit"]
    assert out["summary"] == ["✕2 failed", "?1 unknown", "–1 not available here", "○1 off", "✓2 OK"]
    assert out["iconHidden"] == "true" and out["pill"] == "✓OK"
    assert out["sandboxText"].startswith("Tested ") and "(78 ms)" in out["sandboxText"]
    assert out["checks"] == [["pass", "✓No network inside"], ["pass", "✓Resolver sockets hidden"],
                             ["pass", "✓Host sockets hidden"], ["pass", "✓Host abstract sockets unreachable"],
                             ["pass", "✓Seccomp filter loaded"],
                             ["pass", "✓HOME hidden"]]
    assert out["sealFix"] and "/k/secrets.key" in out["sealFix"][0]
    assert "/d/data" in out["privateText"] and "3 more entries inside the data folder" in out["privateText"]
    assert out["afterTest"] == ["failed", 1]
    assert out["previewPosts"] == 1                                  # the dialog alone posts nothing
    assert "0775 → 0700" in out["preview"] and "chmod 0775 '/d/data'" in out["preview"]
    assert "becomes its new checkpoint" in out["confirmText"]
    assert out["posts"] == [["/api/system/security/sandbox-test", None],
                            ["/api/system/security/private-files", {"token": "tok1"}],
                            ["/api/system/security/audit-checkpoint", {"accept": True}]]
    assert out["failed"] == "owner only"
