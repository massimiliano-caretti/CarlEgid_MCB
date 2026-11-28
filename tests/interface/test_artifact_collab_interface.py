"""
Sharing and collaboration in the interface (artifact_share.js + _people.js + _embed.js, artifact_changes.js,
artifact_collab_menu.js, the viewer), in node with the fake DOM and engine client of test_artifacts_interface.py:
  - the line diff behind the "Changes" overlay and the "n lines changed" note;
  - the share dialog: people with role pickers (add, change, remove), the link's version, embedding off by default and only for named sites
    and its snippet once on;
  - the viewer of an artifact shared with the user as an editor: opaque frame, Restore offered, the Code view's
    "Changes" toggle (lit green: class on), Save a copy in "…";
  - the folder chips.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node


@needs_node
def test_the_line_diff_and_its_counts():
    out = run_node("""
const c = await import("__JS__/components/artifact_changes.js");
const ops = c.lineDiff("a\\nb\\nc\\nd", "a\\nB\\nc\\nd\\ne");
const view = c.renderChanges("<p>a</p>\\n<p>b</p>", "<p>a</p>\\n<p>c</p>\\n<p>d</p>", "index.html", { versions: "v1 → v2" });
const lines = walk(view).filter((n) => n.className.includes("artifact-code-line")).map((n) => n.className.split(" ")[1]);
console.log(JSON.stringify({ ops: ops.map((o) => o.op[0] + o.text), count: c.changeCount(ops),
  texts: [c.changeText({ added: 0, removed: 0 }), c.changeText({ added: 1, removed: 0 }), c.changeText({ added: 2, removed: 1 })],
  lines, struck: walk(view).filter((n) => n.tagName === "del").length, head: byClass(view, "artifact-code-path")[0].textContent,
  same: c.lineDiff("x", "x").map((o) => o.op), empty: c.lineDiff("", "y").map((o) => o.op) }));
""")
    assert out["ops"] == ["sa", "db", "aB", "sc", "sd", "ae"]
    assert out["count"] == {"added": 2, "removed": 1}
    assert out["texts"] == ["No line of the source changed", "1 line changed", "3 lines changed"]
    assert out["lines"] == ["change-same", "change-del", "change-add", "change-add"] and out["struck"] == 1
    assert "v1 → v2" in out["head"] and "+2" in out["head"] and "−1" in out["head"]
    assert out["same"] == ["same"] and out["empty"] == ["del", "add"]


@needs_node
def test_share_dialog_people_version_and_embed():
    out = run_node("""
const { openArtifactShareDialog } = await import("__JS__/components/artifact_share.js");
let members = [{ user_id: "u2", display_name: "Ada", role: "viewer" }];
const candidates = [{ user_id: "u3", display_name: "Eve" }];
const client = fakeClient({
  "/api/artifacts/a1/members/": (path, options) => { const id = path.split("/").pop();
    if (options.method === "DELETE") members = members.filter((m) => m.user_id !== id);
    else members = [...members.filter((m) => m.user_id !== id), { user_id: id, display_name: id === "u3" ? "Eve" : "Ada", role: options.body.role }];
    return { members, candidates: [] }; },
  "/api/artifacts/a1/members": () => ({ members, candidates }),
  "/api/artifacts/a1/link": (path, options) => ({ shared_version: options.body.shared_version ?? null, embed: Boolean(options.body.embed),
    embed_origins: options.body.embed_origins || [] }),
});
client.artifactsUrl = "http://pages:8772/";
const artifact = { id: "a1", title: "Plan", visibility: "shared", share_url: "/a/a1/@tokentokentokentoken/", current_version: 4 };
openArtifactShareDialog(client, artifact, null, { version: 3 });
await tick(); await tick();
const dialog = layer.lastElementChild;
const people = () => byClass(dialog, "artifact-person").map((n) => n.textContent);
const before = people();
const roleOfAda = walk(dialog).find((n) => n.tagName === "select" && n.attrs["aria-label"] === "Role of Ada");
roleOfAda.value = "editor"; await roleOfAda.dispatch("change"); await tick();
const pick = walk(dialog).find((n) => n.tagName === "select" && n.attrs["aria-label"] === "Person to add");
pick.value = "u3"; await pick.dispatch("change");
await buttonsNamed(dialog, "Add")[0].click(); await tick();
const afterAdd = members.map((m) => `${m.display_name}:${m.role}`);
await buttonsNamed(dialog, "Remove Eve")[0].click(); await tick();
const thisVersion = walk(dialog).find((n) => n.tagName === "input" && n.attrs.name === "artifact-link-version" && n.value === "3");
await thisVersion.dispatch("change"); await tick();
const embedOff = byClass(dialog, "artifact-switch")[0];
const offState = embedOff.attrs["aria-checked"];
await embedOff.click(); await tick();
const callsAfterSwitch = client.calls.filter((c) => c.path.endsWith("/link")).length;
const noSnippetYet = !walk(dialog).some((n) => n.tagName === "textarea");
await buttonsNamed(dialog, "Save")[0].click(); await tick();              // no site: refused in the dialog
const callsAfterEmpty = client.calls.filter((c) => c.path.endsWith("/link")).length;
const sites = walk(dialog).find((n) => n.tagName === "input" && n.attrs["aria-label"] === "Sites allowed to embed it");
sites.value = "https://blog.example.org, https://b.example.org";
await buttonsNamed(dialog, "Save")[0].click(); await tick();
const snippet = walk(dialog).find((n) => n.tagName === "textarea");
console.log(JSON.stringify({ before, afterAdd, finalMembers: members.map((m) => m.user_id),
  linkCalls: client.calls.filter((c) => c.path.endsWith("/link")).map((c) => c.body), callsAfterSwitch, callsAfterEmpty, noSnippetYet,
  offState, onClass: byClass(dialog, "artifact-switch")[0].className, snippet: snippet?.value || "" }));
""")
    assert out["before"] == ["AAdaCan viewCan commentCan edit"] or out["before"][0].startswith("AAda")
    assert out["afterAdd"] == ["Ada:editor", "Eve:viewer"] and out["finalMembers"] == ["u2"]
    assert out["callsAfterSwitch"] == 1 and out["noSnippetYet"] and out["callsAfterEmpty"] == 1   # never "any site"
    assert out["linkCalls"] == [{"shared_version": 3},
                                {"embed": True, "embed_origins": ["https://blog.example.org", "https://b.example.org"]}]
    assert out["offState"] == "false" and "on" in out["onClass"].split(" ")
    assert out["snippet"].startswith('<iframe src="http://pages:8772/a/a1/@tokentokentokentoken/"')
    assert 'sandbox="allow-scripts allow-popups"' in out["snippet"]


@needs_node
def test_an_editor_member_in_the_viewer_with_the_changes_overlay():
    out = run_node("""
const { openArtifactViewer } = await import("__JS__/components/artifact_viewer.js");
const record = JSON.parse(JSON.stringify(RECORD));
Object.assign(record.artifact, { is_owner: false, role: "editor", owner_name: "Ada", view_url: "/a/a1/@1.u2.sig/", frame_url: "/a/a1/@1.u2.sig/" });
const client = fakeClient({ "/api/artifacts/a1/source": (path) => ({ path: "index.html",
  content: path.includes("version=2") ? "<p>old</p>" : "<p>new</p>\\n<p>more</p>" }), "/api/artifacts/a1": record });
client.artifactsUrl = "http://pages:8772/";
const viewer = await openArtifactViewer(client, "a1");
const dialog = layer.lastElementChild;
const frame = walk(dialog).find((n) => n.tagName === "iframe");
viewer.showVersion(2); viewer.showVersion(null);
const banner = () => buttonsNamed(dialog, "Restore this version").length;
viewer.showVersion(2); const restoreOffered = banner(); viewer.showVersion(null);
viewer.setMode("code"); await tick(); await tick();
const toggle = byClass(dialog, "artifact-changes-toggle")[0];
await toggle.click(); await tick(); await tick();
const changes = byClass(dialog, "artifact-changes")[0];
await buttonsNamed(dialog, "More actions")[0].click();
const more = walk(lastMenu()).filter((n) => n.tagName === "button").map((n) => n.attrs.title);
console.log(JSON.stringify({ sandbox: frame.attrs.sandbox, subtitle: byClass(dialog, "artifact-subtitle")[0].textContent, restoreOffered,
  toggleOn: byClass(dialog, "artifact-changes-toggle")[0].className, changed: changes ? byClass(changes, "change-add").length : -1,
  removed: changes ? byClass(changes, "change-del").length : -1, more }));
""")
    assert out["sandbox"] == "allow-scripts"                        # another account's page: always opaque
    assert "Shared by Ada" in out["subtitle"] and "Can edit" in out["subtitle"]
    assert out["restoreOffered"] == 1
    assert "on" in out["toggleOn"].split(" ") and out["changed"] == 2 and out["removed"] == 1
    assert "Save a copy" in out["more"] and "Compare with the previous" in out["more"]
    assert "Move to a folder" not in out["more"] and "Delete" not in out["more"]


@needs_node
def test_folder_chips():
    out = run_node("""
const { folderBar } = await import("__JS__/components/artifact_collab_menu.js");
const picked = [];
const bar = folderBar([{ name: "Clienti", count: 2 }], "Clienti", (folder) => picked.push(folder));
for (const chip of walk(bar).filter((n) => n.tagName === "button")) await chip.click();
console.log(JSON.stringify({ none: folderBar([], null, () => {}), labels: walk(bar).filter((n) => n.tagName === "button").map((n) => n.textContent),
  on: walk(bar).filter((n) => n.className.includes(" on")).map((n) => n.textContent), picked }));
""")
    assert out["none"] is None
    assert out["labels"] == ["All folders", "Clienti2", "Not in a folder"] and out["on"] == ["Clienti2"]
    assert out["picked"] == [None, "Clienti", ""]
