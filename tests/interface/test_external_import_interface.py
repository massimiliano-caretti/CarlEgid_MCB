"""
Settings > Import from Claude Code / Cursor (interface/js/components/external_import.js): nothing is read before the
button; the preview shows every group with its items' states, where a group would be written, the problems and what
is not imported; only a writable group has "Import this group", which sends that group's digest and draws the
answer's preview; a refused confirmation shows the new preview; an imported connector still disabled has "Enable".
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node

VIEW = """
const preview = { problems: ["~/.claude.json: broken: not an object"],
  not_done: ["Claude Code chat history (3 transcripts): not imported"],
  groups: [
    { id: "permissions", action: "apply", target: "/cfg/settings.local.yaml", new: 1, digest: "d-perm", items: [
      { label: "allow: Bash(npm test:*)", detail: "", state: "new" }, { label: "deny: Read(.env)", detail: "", state: "present" }] },
    { id: "mcp", action: "shown", target: "data/mcp_servers.json", new: 0, digest: "", items: [
      { label: "github", detail: "github: npx -y gh (~/.claude.json)", state: "present", enable: true }] },
    { id: "instructions", action: "shown", target: "INSTRUCTIONS.md", new: 0, digest: "", items: [] },
    { id: "hooks", action: "shown", target: "", new: 0, digest: "", items: [
      { label: "before_tool (run_shell)", detail: "./guard.sh", state: "shown" }] },
    { id: "listed", action: "shown", target: "", new: 0, digest: "", items: [] },
  ] };
const after = { ...preview, groups: preview.groups.map((g) => g.id === "permissions"
  ? { ...g, action: "shown", new: 0, digest: "", items: g.items.map((i) => ({ ...i, state: "present" })) } : g) };
const calls = [];
let refuse = false;
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (url === "/api/import/external/apply") {
    if (refuse) throw new Error("The files changed since the preview");
    return { group: "permissions", written: ["allow: Bash(npm test:*)"], preview: after };
  }
  if (url.endsWith("/enable")) return { name: "github", enabled: true };
  return refuse ? after : preview;
} };
const buttons = (root) => walk(root).filter((n) => n.tagName === "BUTTON").map((n) => n.textContent);
"""


@needs_node
def test_nothing_is_read_before_the_button_and_the_preview_shows_every_group():
    out = run_node(VIEW + """
const { renderExternalImport } = await import("__JS__/components/external_import.js");
const body = document.createElement("div");
renderExternalImport(body, client);
const before = calls.length;
buttonWithText(body, "Show what would be imported").click();
await tick(); await tick();
console.log(JSON.stringify({ before, text: body.textContent, buttons: buttons(body), calls }));
""")
    assert out["before"] == 0 and out["calls"] == [{"url": "/api/import/external", "method": "GET", "body": None}]
    text = out["text"]
    for part in ("Permission rules (~/.claude/settings.json) · 2", "allow: Bash(npm test:*)", "already there",
                 "Written to /cfg/settings.local.yaml", "Hooks (~/.claude/settings.json)", "./guard.sh", "shown only",
                 "CarlEgid never enables them", "Added disabled", "Left out", "broken: not an object",
                 "3 transcripts", "Nothing found."):
        assert part in text, part
    assert out["buttons"] == ["Show what would be imported", "Import this group (1 new)", "Enable",
                              "Show the chat sessions"]                    # the history: external_history.js


@needs_node
def test_a_group_is_written_with_its_digest_and_the_answer_is_drawn():
    out = run_node(VIEW + """
const { renderExternalImport } = await import("__JS__/components/external_import.js");
const body = document.createElement("div");
renderExternalImport(body, client);
buttonWithText(body, "Show what would be imported").click();
await tick(); await tick();
buttonWithText(body, "Import this group (1 new)").click();
await tick(); await tick();
const afterApply = buttons(body);
buttonWithText(body, "Enable").click();
await tick(); await tick();
console.log(JSON.stringify({ afterApply, calls: calls.slice(1) }));
""")
    assert out["calls"][0] == {"url": "/api/import/external/apply", "method": "POST",
                               "body": {"group": "permissions", "digest": "d-perm"}}
    assert "Import this group (1 new)" not in out["afterApply"]
    assert out["calls"][1] == {"url": "/api/import/external/mcp/github/enable", "method": "POST", "body": None}
    assert out["calls"][2]["url"] == "/api/import/external"                     # redrawn from a fresh preview


@needs_node
def test_a_refused_confirmation_shows_the_new_preview():
    out = run_node(VIEW + """
const { renderExternalImport } = await import("__JS__/components/external_import.js");
const body = document.createElement("div");
renderExternalImport(body, client);
buttonWithText(body, "Show what would be imported").click();
await tick(); await tick();
refuse = true;
buttonWithText(body, "Import this group (1 new)").click();
await tick(); await tick(); await tick();
console.log(JSON.stringify({ buttons: buttons(body), toast: document.getElementById("toast-layer").textContent,
  urls: calls.map((c) => c.url) }));
""")
    assert out["urls"] == ["/api/import/external", "/api/import/external/apply", "/api/import/external"]
    assert "Import this group (1 new)" not in out["buttons"]
    assert "The files changed since the preview" in out["toast"]
