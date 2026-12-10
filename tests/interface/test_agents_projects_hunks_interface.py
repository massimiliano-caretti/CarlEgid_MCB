"""
PC-8.13 on the agents board (interface/js/components/agents_map_hunks.js through agents_map_patch.js): "Choose
hunks…" shows each file's hunks with a box each; a part of a verified patch is applied only after the confirmation
that says it is unverified ({confirm, unverified: true, hunks}); an applied patch with a restore point offers
"Undo…", which posts only after its confirmation; the line under a patch applied in part says how much of it.
"""

from __future__ import annotations

from tests.interface.test_agents_projects_interface import run
from tests.interface.test_artifacts_interface import needs_node


@needs_node
def test_choose_hunks_applies_a_part_only_as_unverified_and_undo_asks_first():
    out = run("""
const { ProjectsPanel } = await import("__JS__/components/agents_map_projects.js");
const FILES = [{ path: "src/a.py", status: "modified", hunks: [
  { id: "h1", old_start: 2, removed: ["x = 1\\n"], added: ["x = 2\\n"] },
  { id: "h2", old_start: 9, removed: [], added: ["strict = True\\n"] }] }];
const client = fakeClient({ "/api/projects/agents/p1/patch": { files: FILES }, "/api/projects/agents/p1": DETAIL,
  "/api/projects/agents": { projects: [PROJECT] } });
const panel = new ProjectsPanel(client);
panel.expanded.add("p1");
await panel.load();
let section = panel.view();
await buttonsNamed(section, "Choose hunks…")[0].click();
const chooser = layer.lastElementChild;
const boxes = walk(chooser).filter((n) => n.tagName === "input");
const shown = chooser.textContent;
boxes[1].checked = false;
const applying = buttonsNamed(chooser, "Apply the chosen hunks…")[0].click();
await tick();
const confirm = layer.lastElementChild;
const question = confirm.textContent;
await buttonsNamed(confirm, "Apply unverified").at(-1).click(); await applying;
const applied = { ...DETAIL, integration: { status: "applied", checkpoint: 12, written: ["src/a.py"],
  partial: { hunks: 1, of: 2, files: ["src/a.py"] } } };
panel.details.set("p1", applied);
section = panel.view();
const partial = byClass(section, "agp-partial")[0].textContent;
const undoing = buttonsNamed(section, "Undo…")[0].click();
await tick();
const undoQuestion = layer.lastElementChild.textContent;
await buttonsNamed(layer.lastElementChild, "Undo").at(-1).click(); await undoing;
console.log(JSON.stringify({ boxes: boxes.length, shown, question, partial, undoQuestion,
  posts: client.calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]) }));
""")
    assert out["boxes"] == 2 and "+strict = True" in out["shown"] and "-x = 1" in out["shown"]
    assert "not on this part" in out["question"] and "1 of 2 hunks" in out["question"]
    assert out["partial"] == "Applied in part: 1 of 2 hunks (unverified)"
    assert "restore point #12" in out["undoQuestion"] and "src/a.py" in out["undoQuestion"]
    assert out["posts"] == [
        ["/api/projects/agents/p1/apply", {"confirm": True, "unverified": True, "hunks": {"src/a.py": ["h1"]}}],
        ["/api/projects/agents/p1/undo", {"confirm": True}]]
