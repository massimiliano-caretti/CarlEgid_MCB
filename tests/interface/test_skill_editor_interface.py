"""
UNS-15: the skills editor (interface/js/components/skill_editor*.js) in node with the fake DOM and engine client of
test_artifacts_interface.py: its stylesheet loads only when it opens; the model's view is checked once per pause in
the typing and an older answer never replaces a newer one; a learned skill saves without a question, a file only
after the owner's confirmation (confirm: true sent then, nothing sent on Cancel); the test shows the verdict; nothing
of the editor loads at start-up and its strings stay out of the start-up catalogue.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const LEARNED = { kind: "learned", id: "s1", path: "/d/skills/report.py", source: "carlegid", name: "report",
  description: "builds the report", trigger: "", body: "print(1)", language: "python", editable: true, in_place: false,
  base_hash: "h1", forked: false, model_invocable: true, error: "" };
const FILE = { ...LEARNED, kind: "file", id: "", path: "/home/me/.claude/skills/pdf/SKILL.md", source: "home",
  name: "pdf", language: "agent_skill", in_place: true, base_hash: "h2" };
const VIEW = { errors: [], warnings: [], line: "- report", block: "### Best match", section: "## Skills\n- report", tokens: 9 };
const inputs = (root) => walk(root).filter((n) => n.tagName === "input" || n.tagName === "textarea");
const calls = (client, path, method) => client.calls.filter((c) => c.path.startsWith(path) && (!method || c.method === method));
"""


@needs_node
def test_the_view_is_checked_after_a_pause_and_an_older_answer_is_dropped():
    out = run_node(SETUP + """
let answered = 0;
const client = fakeClient({ "/api/skill-editor/skill": LEARNED, "/api/skill-editor/check": async (path, options) => {
  answered += 1;
  const mine = answered;
  await wait(mine === 2 ? 60 : 1);                       // the 2nd answer comes back after the 3rd
  return { ...VIEW, section: `view of ${options.body.description}` };
} });
const before = head.children.length;
const { openSkillEditor } = await import("__JS__/components/skill_editor.js");
const afterImport = head.children.length;
const editor = await openSkillEditor(client, { kind: "learned", id: "s1" }, { checkDelayMs: 5 });
const description = editor.inputs.description;
description.value = "first"; await description.dispatch("input");
description.value = "second"; await description.dispatch("input");
await wait(20);                                          // one check for the two keystrokes
description.value = "third"; await description.dispatch("input");
await wait(120);
const view = byClass(layer, "skill-editor-view")[0].textContent;
console.log(JSON.stringify({ before, afterImport, styles: head.children.map((n) => n.attrs.href),
  checks: calls(client, "/api/skill-editor/check").map((c) => c.body.description), view }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/skill_editor.css"]
    assert out["checks"] == ["builds the report", "second", "third"]
    assert out["view"] == "view of third"


@needs_node
def test_a_learned_skill_saves_at_once_and_a_file_only_after_the_confirmation():
    out = run_node(SETUP + """
const { openSkillEditor } = await import("__JS__/components/skill_editor.js");
const learnedClient = fakeClient({ "/api/skill-editor/skill": LEARNED, "/api/skill-editor/check": VIEW });
await openSkillEditor(learnedClient, { kind: "learned", id: "s1" }, { checkDelayMs: 1 });
await buttonsNamed(layer, "Save").at(-1).click();
await tick();
const learnedSaves = calls(learnedClient, "/api/skill-editor/skill", "PUT").map((c) => c.body);
layer.children = [];
const fileClient = fakeClient({ "/api/skill-editor/skill": FILE, "/api/skill-editor/check": VIEW });
await openSkillEditor(fileClient, { kind: "file", path: FILE.path }, { checkDelayMs: 1 });
buttonsNamed(layer, "Save the file")[0].click();                     // waits for the confirmation
await tick();
const asked = buttonsNamed(layer, "Save the file").length;           // the editor's and the confirmation's
await buttonsNamed(layer, "Cancel").at(-1).click();
await tick();
const afterCancel = calls(fileClient, "/api/skill-editor/skill", "PUT").length;
buttonsNamed(layer, "Save the file")[0].click();
await tick();
await buttonsNamed(layer, "Save the file").at(-1).click();
await tick(); await tick();
console.log(JSON.stringify({ learnedSaves, asked, afterCancel,
  fileSaves: calls(fileClient, "/api/skill-editor/skill", "PUT").map((c) => c.body) }));
""")
    assert len(out["learnedSaves"]) == 1 and out["learnedSaves"][0]["confirm"] is False
    assert out["learnedSaves"][0] == {"kind": "learned", "id": "s1", "name": "report", "description": "builds the report",
                                      "trigger": "", "body": "print(1)", "base_hash": "h1", "confirm": False}
    assert out["asked"] == 2 and out["afterCancel"] == 0
    assert len(out["fileSaves"]) == 1 and out["fileSaves"][0]["confirm"] is True
    assert out["fileSaves"][0]["path"] == "/home/me/.claude/skills/pdf/SKILL.md" and out["fileSaves"][0]["base_hash"] == "h2"


@needs_node
def test_the_test_shows_whether_the_request_selects_the_skill():
    out = run_node(SETUP + """
const { verdictOf } = await import("__JS__/components/skill_editor_test.js");
const root = new FakeNode("div");
root.append(...verdictOf({ selected: true, rank: 1, score: 0.81, inlined: true, inline_similarity: 0.72, min_similarity: 0.55,
  candidates: [{ name: "report", score: 0.81, target: true }, { name: "other", score: 0.6, target: false }], notes: ["no_embeddings"] }));
const missed = new FakeNode("div");
missed.append(...verdictOf({ selected: false, rank: null, score: 0.3, inlined: false, inline_similarity: 0.72, min_similarity: 0.55,
  candidates: [], notes: [] }));
console.log(JSON.stringify({ text: root.textContent, targets: byClass(root, "target").length, missed: missed.textContent }));
""")
    assert "Selected: place 1 of 2, similarity 0.81" in out["text"] and "best match above 0.72" in out["text"]
    assert "The embedding model is not available now" in out["text"] and out["targets"] == 1
    assert "Not selected: similarity 0.30, the turn needs 0.55" in out["missed"]


def test_nothing_of_the_editor_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")      # what index.html preloads at start-up
    assert not [name for name in graph if "skill_editor" in name]
    assert "skill_editor" not in (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "skills" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)                    # the editor's own strings stay out of it
    panel = (ROOT / "interface" / "js" / "components" / "memory_panel.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./skill_editor\.js"\)', panel) and re.search(r'import\("\./skill_editor_folders\.js"\)', panel)
    for kept in ('text: t("Code")', 't("Export as a SKILL.md folder (zip)")', "this.client.deleteSkill(skill.id)"):
        assert kept in panel                                           # the existing controls stay
