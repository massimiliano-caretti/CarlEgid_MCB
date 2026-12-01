"""
The artifacts page's + menu for the owner (interface/js/components/artifacts_page.js): "What is left in CarlEgid"
asks the engine to refresh his one list artifact from TODO_LIST.md (POST /api/artifact-todo with the interface
language), says whether the list changed, and opens it; another account's menu has no such entry. "List" is among
the kinds a blank can be made of.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_artifacts_page import run_page

MENU = r"""
const { openArtifactsPage, closeArtifactsPage } = await import("__JS__/components/artifacts_page.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ config: { access: { owner: OWNER } } });
const record = { id: "todo1", title: "What is left in CarlEgid", kind: "tracker", current_version: 2, versions: [],
  frame_url: "/a/todo1/@key/" };
const client = fakeClient({ "/api/artifacts/examples": { examples: [] }, "/api/artifacts/kinds": { kinds: ["page", "tracker"] },
  "/api/artifacts": () => ({ artifacts: [] }), "/api/artifacts/todo1": record, "/api/artifacts/todo1/files": { files: [] },
  "/api/artifact-todo": { artifact: record, changed: true, created: false, items: 340 } });
openArtifactsPage(client);
await tick(); await tick();
await byClass(pageRoot, "plus-toggle")[0].click(); await tick();
const labels = walk(lastMenu()).filter((n) => n.tagName === "button").map((n) => n.attrs.title);
const entry = buttonsNamed(lastMenu(), "What is left in CarlEgid")[0];
if (entry) { await entry.click(); await tick(); await tick(); }
const said = walk(toasts).map((n) => n.textContent);
closeArtifactsPage();
console.log(JSON.stringify({ labels, calls: client.calls.map((c) => [c.method, c.path, c.body || null]), toasts: said }));
"""


@needs_node
def test_the_owner_opens_what_is_left():
    out = run_page("const OWNER = true;" + MENU)
    assert "What is left in CarlEgid" in out["labels"] and "List" in out["labels"]
    assert ["POST", "/api/artifact-todo", {"language": "en"}] in out["calls"]
    assert any("The list is up to date: 340 items" in text for text in out["toasts"])


@needs_node
def test_another_account_has_no_such_entry():
    out = run_page("const OWNER = false;" + MENU)
    assert "What is left in CarlEgid" not in out["labels"] and "List" in out["labels"]
    assert not any(path == "/api/artifact-todo" for _, path, _ in out["calls"])
