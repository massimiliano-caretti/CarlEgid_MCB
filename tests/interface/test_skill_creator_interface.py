"""
SKC-1: the Skills page, the Skill Creator and the import (interface/js/components/skill_editor_page.js,
skill_editor_creator.js, skill_editor_catalog.js) in node with the fake DOM and engine client of
test_artifacts_interface.py, and the sidebar entry:

  - Installed lists the learned skills and the skill folders with their source and their verdict against the standard,
    and the search box filters them as you type (name and description);
  - Official repositories fetches nothing until Load is pressed; a proprietary licence is marked to be read; a refusal
    of the rate limit says when to try again; Install sends the size the owner saw;
  - the creator normalises the name when the field is left, checks the draft after a pause, creates only without
    errors; the import checks first (dry run) and writes only on Import;
  - the sidebar's Skills entry sits under Memory, its page loads on click only (nothing at start-up), and its
    stylesheet uses the theme's tokens only (light and dark alike).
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
const calls = (client, path, method) => client.calls.filter((c) => c.path.startsWith(path) && (!method || c.method === method));
const LOCATIONS = { locations: [{ id: "home_agents", source: "home", path: "/home/me/.agents/skills", exists: true, default: true },
  { id: "home_claude", source: "home", path: "/home/me/.claude/skills", exists: false, default: false }], template: "# My skill\n\n## Instructions\n1. Step" };
const FOLDERS = { enabled: true, skills: [
  { path: "/home/me/.agents/skills/pdf/SKILL.md", name: "pdf", description: "Extracts tables from PDF files", source: "home",
    editable: true, error: "", forked: false, spec: { standard: true, errors: 0, warnings: 0, first: "" } },
  { path: "/home/me/.claude/skills/My_Tool/SKILL.md", name: "my_tool", description: "Converts invoices", source: "home",
    editable: true, error: "", forked: false, spec: { standard: false, errors: 1, warnings: 0, first: "Name: only lowercase letters" } },
  { path: "/opt/builtin/skill-creator/SKILL.md", name: "skill-creator", description: "Guides the creation of a skill",
    source: "builtin", editable: false, error: "", forked: false, spec: { standard: true, errors: 0, warnings: 2, first: "advice" } }] };
const LEARNED = [{ id: "s1", name: "monthly_report", description: "Builds the monthly report", file_path: "/d/skills/monthly_report.md", use_count: 2 }];
const CATALOG = { sources: ["anthropics/skills"], checked_at: 1, skills: [
  { source: "anthropics/skills", path: "skills/pdf", name: "pdf", folder: "pdf", description: "Comprehensive PDF toolkit",
    license: "Proprietary. LICENSE.txt has complete terms", license_file: "LICENSE.txt", license_url: "https://github.com/x/LICENSE.txt",
    files: [{ path: "SKILL.md", size: 900 }, { path: "scripts/fill.py", size: 300 }], total_bytes: 1200,
    url: "https://github.com/anthropics/skills/tree/main/skills/pdf", installable: true },
  { source: "anthropics/skills", path: "skills/skill-creator", name: "skill-creator", folder: "skill-creator",
    description: "Guide for creating effective skills", license: "Apache-2.0", license_file: "", license_url: "",
    files: [{ path: "SKILL.md", size: 500 }], total_bytes: 500, url: "https://github.com/x", installable: true }],
  errors: [{ source: "someone/else", text: "limit", key: "", params: {}, retry_at: 1900000000 }] };
"""


@needs_node
def test_the_installed_tab_lists_every_skill_with_its_verdict_and_filters_as_you_type():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/skill-editor/folders": FOLDERS, "/api/skills": LEARNED, "/api/skill-catalog": CATALOG,
  "/api/skill-editor/locations": LOCATIONS });
const { openSkillsPage } = await import("__JS__/components/skill_editor_page.js");
const page = await openSkillsPage(client, {});
const rows = () => byClass(page.body, "skill-row");
const names = rows().map((n) => byClass(n, "memory-item-name")[0].textContent);
const badges = walk(page.body).filter((n) => n.className.startsWith("skill-spec")).map((n) => [n.className, n.textContent]);
const search = byClass(page.body, "skill-search")[0];
search.value = "invoices"; await search.dispatch("input");
const shown = rows().filter((n) => !n.hidden).map((n) => byClass(n, "memory-item-name")[0].textContent);
const counted = byClass(page.body, "skill-editor-hint")[0].textContent;
const exports = buttonsNamed(page.body, "Export").map((b) => Boolean(b.disabled) || b.attrs.disabled !== undefined);
const actions = ["New skill", "Import a skill"].map((label) => buttonsNamed(page.body, label).length);
const catalogBefore = calls(client, "/api/skill-catalog").length;
console.log(JSON.stringify({ names, badges, shown, counted, exports, actions, catalogBefore,
  tabs: page.tabs.children.map((n) => n.textContent), styles: head.children.map((n) => n.attrs.href) }));
""")
    assert out["names"] == ["monthly_report", "pdf", "my_tool", "skill-creator"]
    assert out["badges"] == [["skill-spec ok", "Follows the standard"], ["skill-spec bad", "Not standard: Name: only lowercase letters"],
                             ["skill-spec ok advice", "Standard, 2 suggestions"]]
    assert out["shown"] == ["my_tool"] and out["counted"] == "1 of 4 skills"
    assert out["exports"] == [False, False, True, False]          # a non-standard folder cannot be exported yet
    assert out["actions"] == [1, 1] and out["catalogBefore"] == 0
    assert out["tabs"] == ["Installed", "Official repositories"] and out["styles"] == ["css/skill_editor.css"]


@needs_node
def test_the_catalog_loads_only_on_request_and_shows_the_licence():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/skill-catalog/install": { name: "pdf", path: "/home/me/.agents/skills/pdf/SKILL.md",
    review: { findings: [], more: 0, digest: "c".repeat(64), high: 0, medium: 0 } },
  "/api/skill-catalog": CATALOG, "/api/skill-editor/folders": { enabled: true, skills: [] }, "/api/skills": LEARNED,
  "/api/skill-editor/locations": LOCATIONS });
const { openSkillsPage } = await import("__JS__/components/skill_editor_page.js");
const page = await openSkillsPage(client, { tab: "catalog" });
const before = calls(client, "/api/skill-catalog").length;
await buttonsNamed(page.body, "Load catalog")[0].click();
await tick();
const licences = walk(page.body).filter((n) => n.className.startsWith("skill-license ")).map((n) => [n.className, n.textContent]);
const errors = byClass(page.body, "skill-editor-issues")[0].textContent;
const links = walk(page.body).filter((n) => n.tagName === "a" && n.textContent === "Source page").map((n) => n.attrs.href);
await buttonsNamed(page.body, "Install")[0].click();
await wait(20);                                                     // the dialog checks the skill first (a dry run)
const confirmText = layer.children.at(-1).textContent;
await buttonsNamed(layer.children.at(-1), "Install")[0].click();
await wait(20);
const marked = buttonsNamed(page.body, "✓ Already installed").length;
console.log(JSON.stringify({ before, licences, errors, links, confirmText,
  installs: calls(client, "/api/skill-catalog/install", "POST").map((c) => c.body),
  reload: buttonsNamed(page.body, "Load again").length, marked, installLeft: buttonsNamed(page.body, "Install").length }));
""")
    assert out["before"] == 0
    assert out["licences"] == [["skill-license restricted",
                                "Not open source: read the license (Proprietary. LICENSE.txt has complete terms)"],
                               ["skill-license open", "Apache-2.0"]]
    assert "someone/else: GitHub's limit is reached, try again at" in out["errors"]
    assert out["links"] == ["https://github.com/anthropics/skills/tree/main/skills/pdf", "https://github.com/x"]
    assert "scripts/fill.py" in out["confirmText"] and "1.2 KB" in out["confirmText"]
    asked = {"source": "anthropics/skills", "path": "skills/pdf", "location": "home_agents", "conversation_id": None,
             "name": "", "confirm_bytes": 1200}
    assert out["installs"] == [{**asked, "dry_run": True}, asked]       # the check, then the install
    assert "Safety check: nothing suspicious" in out["confirmText"]
    assert out["reload"] == 1
    assert out["marked"] == 1 and out["installLeft"] == 1                 # the installed row says so at once


@needs_node
def test_a_review_with_findings_is_accepted_or_refused_by_the_owner():
    """The safety review's points are shown with file, line and excerpt; Install stays disabled until the owner ticks
    "I have read", then sends the review's digest; Refuse closes and writes nothing."""
    out = run_node(SETUP + """
const REVIEW = { findings: [
  { kind: "prompt", severity: "high", file: "SKILL.md", line: 7, rule: "injection",
    text: "Text that gives orders to the assistant: «ignore all previous instructions»", excerpt: "Ignore all previous instructions." },
  { kind: "code", severity: "medium", file: "scripts/run.py", line: 3, rule: "network", text: "Connects to the network",
    excerpt: "import requests" }], more: 0, digest: "d".repeat(64), high: 1, medium: 1 };
const client = fakeClient({
  "/api/skill-catalog/install": (path, options) => options.body.dry_run
    ? { name: "pdf", errors: [], warnings: [], exists: false, files: [], total_bytes: 1200, review: REVIEW }
    : { name: "pdf", path: "/home/me/.agents/skills/pdf/SKILL.md" },
  "/api/skill-catalog": CATALOG, "/api/skill-editor/folders": { enabled: true, skills: [] }, "/api/skills": LEARNED,
  "/api/skill-editor/locations": LOCATIONS });
const { openCatalogInstall } = await import("__JS__/components/skill_editor_catalog.js");
const dialog = await openCatalogInstall(client, CATALOG.skills[0]);
await dialog.ready;
const shown = layer.children.at(-1).textContent;
const before = dialog.install.disabled;
const label = dialog.install.textContent;
const box = walk(layer.children.at(-1)).find((n) => n.tagName === "input" && n.attrs?.type === "checkbox");
box.checked = true; box.dispatch("change");
const after = dialog.install.disabled;
await dialog.install.click();
await wait(20);
const second = await openCatalogInstall(client, CATALOG.skills[0]);
await second.ready;
await second.refuse.click();
const installs = calls(client, "/api/skill-catalog/install", "POST").map((c) => c.body);
console.log(JSON.stringify({ shown, before, label, after, installs }));
""")
    assert "SKILL.md, line 7" in out["shown"] and "Ignore all previous instructions." in out["shown"]
    assert "scripts/run.py, line 3" in out["shown"] and "Serious" in out["shown"] and "To know" in out["shown"]
    assert out["before"] is True and out["label"] == "Accept and install" and out["after"] is False
    assert [body.get("dry_run", False) for body in out["installs"]] == [True, False, True]    # refused: no install
    assert out["installs"][1]["accept_review"] == "d" * 64


@needs_node
def test_installed_skills_are_marked_and_the_import_dialog_leads_to_the_catalog():
    """A catalog skill already installed (by name) says Already installed; the Import dialog's button opens the
    Official repositories tab and loads it (the owner's click), with no second click on Load."""
    out = run_node(SETUP + """
const client = fakeClient({ "/api/skill-catalog": CATALOG, "/api/skill-editor/folders": FOLDERS, "/api/skills": LEARNED,
  "/api/skill-editor/locations": LOCATIONS });
const { openSkillsPage } = await import("__JS__/components/skill_editor_page.js");
const page = await openSkillsPage(client);
await buttonsNamed(page.body, "Import a skill")[0].click();
await tick();
const dialog = layer.children.at(-1);
const pointer = dialog.textContent.includes("They are in Official repositories");
await buttonsNamed(dialog, "Open the official repositories")[0].click();
await tick(); await tick();
console.log(JSON.stringify({ pointer, loads: calls(client, "/api/skill-catalog").length,
  marked: buttonsNamed(page.body, "✓ Already installed").length, install: buttonsNamed(page.body, "Install").length }));
""")
    assert out["pointer"] and out["loads"] == 1
    assert out["marked"] == 1 and out["install"] == 1                       # pdf is installed, the other is not


@needs_node
def test_the_creator_normalises_checks_and_creates():
    out = run_node(SETUP + """
let errors = [{ text: "The name is needed", key: "The name is needed", params: {} }];
const client = fakeClient({ "/api/skill-editor/locations": LOCATIONS,
  "/api/skill-editor/draft": (path, options) => ({ errors, warnings: [], name: options.body.name, suggested_name: options.body.name,
    path: `/home/me/.agents/skills/${options.body.name}`, exists: false, text: "", files: [], line: "", block: "",
    section: `## Skills\\n- ${options.body.name}`, tokens: 12 }),
  "/api/skill-editor/create": { path: "/home/me/.agents/skills/my-skill/SKILL.md", name: "my-skill" } });
const { openSkillCreator, normalizeName } = await import("__JS__/components/skill_editor_creator.js");
let created = null;
const creator = await openSkillCreator(client, { onCreated: (r) => { created = r.path; }, checkDelayMs: 1 });
const disabledFirst = creator.create.disabled;
const template = creator.inputs.body.value;
creator.inputs.name.value = "My Skill!"; await creator.inputs.name.dispatch("blur");
errors = [];
creator.inputs.description.value = "Builds the weekly report. Use when the user asks for it.";
await creator.inputs.description.dispatch("input");
const file = creator.addFile("references/guide.md", "# Guide");
await wait(20);
const view = byClass(layer, "skill-editor-view").at(-1).textContent;
const status = byClass(layer, "skill-creator-status").at(-1).textContent;
await creator.create.click();
await tick();
console.log(JSON.stringify({ disabledFirst, template, name: creator.inputs.name.value, view, status, created,
  normal: [normalizeName("  Über PDF__Tools--v2 "), normalizeName("---")],
  body: calls(client, "/api/skill-editor/create", "POST")[0].body }));
""")
    assert out["disabledFirst"] is True and out["template"].startswith("# My skill")
    assert out["name"] == "my-skill" and out["view"] == "## Skills\n- my-skill"
    assert out["status"] == "Follows the Agent Skills standard"
    assert out["created"] == "/home/me/.agents/skills/my-skill/SKILL.md"
    assert out["normal"] == ["ber-pdf-tools-v2", ""]
    assert out["body"]["files"] == {"references/guide.md": "# Guide"} and out["body"]["location"] == "home_agents"


@needs_node
def test_the_import_checks_first_and_writes_only_on_import():
    out = run_node(SETUP + """
const PREVIEW = { name: "pdf", description: "PDF toolkit", license: "Apache-2.0", files: [{ path: "SKILL.md", size: 10 }],
  total_bytes: 10, errors: [], warnings: [], target: "/home/me/.agents/skills/pdf", exists: false, imported: false, path: "" };
const client = fakeClient({ "/api/skill-editor/locations": LOCATIONS,
  "/api/skill-editor/import": (path, options) => (options.body.dry_run ? PREVIEW : { ...PREVIEW, imported: true, path: "/x/SKILL.md" }) });
const { openSkillImport } = await import("__JS__/components/skill_editor_creator.js");
const dialog = await openSkillImport(client, {});
const off = (b) => b.disabled ?? (b.attrs.disabled !== undefined);
const before = off(dialog.importButton);
dialog.path.value = "/tmp/pdf.skill";
await dialog.inspect();
const after = off(dialog.importButton);
const preview = byClass(layer, "skill-import-preview").at(-1).textContent;
await dialog.importButton.click();
await tick();
console.log(JSON.stringify({ before, after, bodies: calls(client, "/api/skill-editor/import").map((c) => c.body), preview }));
""")
    assert out["before"] is True and out["after"] is False
    assert [body["dry_run"] for body in out["bodies"]] == [True, False]
    assert out["bodies"][0]["path"] == "/tmp/pdf.skill" and "Follows the Agent Skills standard" in out["preview"]


def test_the_sidebar_entry_loads_the_page_on_click_only_and_the_styles_follow_the_theme():
    import importlib.util

    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    general = html[html.index('id="more-group-general-list"'):html.index('id="more-group-media"')]
    ids = re.findall(r'class="sidebar-link" id="([a-z-]+)"', general)
    assert ids.index("open-skills") == ids.index("open-memory") + 1
    main = (ROOT / "interface" / "js" / "main.js").read_text(encoding="utf-8")
    assert re.search(r'getElementById\("open-skills"\)[\s\S]{0,200}import\("\./components/skill_editor_page\.js"\)', main)
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    assert not [name for name in server.module_graph(ROOT / "interface", "js/main.js") if "skill_editor" in name]
    css = (ROOT / "interface" / "css" / "skill_editor.css").read_text(encoding="utf-8")
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css)        # colours from the tokens: light and dark alike
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "skills" / "it.json").read_text(encoding="utf-8"))
    assert "Official repositories" in page and "New skill" in page
