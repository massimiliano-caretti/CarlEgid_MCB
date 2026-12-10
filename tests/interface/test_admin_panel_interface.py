"""
PC-4.4: the admin panel (interface/js/components/admin_*.js). Nothing of it loads at start-up (app_shell imports it
at the first click or on #/admin; its own stylesheet and page catalog), the entry in More > System starts hidden
(owner only), the stylesheet respects reduced motion and forced colours; the shared table searches, sorts on a
column click with aria-sort, and says how many rows match; the People tab locks the owner's and your own role.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_review_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ROOT / "interface" / "js" / "components"


def test_nothing_loads_at_start_up():
    admin_files = sorted(path.name for path in COMPONENTS.glob("admin_*.js"))
    assert admin_files == ["admin_audit.js", "admin_collections.js", "admin_panel.js", "admin_people.js",
                           "admin_quotas.js", "admin_table.js", "admin_usage.js"]
    static_import = re.compile(r'from\s+"\./admin_')
    for path in sorted((ROOT / "interface" / "js").rglob("*.js")):
        if path.name.startswith("admin_"):
            continue
        assert not static_import.search(path.read_text(encoding="utf-8")), path
    shell = (COMPONENTS / "app_shell.js").read_text(encoding="utf-8")
    assert 'import("./admin_panel.js")' in shell and "#\\/admin" in shell
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    entry = re.search(r'<button[^>]*id="open-admin"[^>]*>', html)
    assert entry and " hidden" in entry.group(0)
    css = (ROOT / "interface" / "css" / "admin_panel.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css and '[data-motion="reduce"]' in css and "forced-colors" in css
    assert css.count("{") == css.count("}")


def test_the_page_catalog_is_complete_and_apart_from_the_start_up_one():
    keys = json.loads((ROOT / "interface" / "i18n" / "keys.json").read_text(encoding="utf-8"))
    assert "Admin panel" in keys
    for path in sorted((ROOT / "interface" / "i18n").glob("??.json")):
        if path.name == "en.json":
            continue
        start_up = json.loads(path.read_text(encoding="utf-8"))
        page = json.loads((ROOT / "interface" / "i18n" / "pages" / "admin" / path.name).read_text(encoding="utf-8"))
        assert not set(page) & set(start_up), path.name
        assert page["Quotas"] and page["Messages / tokens a day"] and page["Signs in with"], path.name
        assert start_up["Admin panel"], path.name


@needs_node
def test_the_table_searches_and_sorts():
    out = run_node("""
const { dataTable } = await import("__JS__/components/admin_table.js");
const table = dataTable({ label: "People", search: (row) => row.name, sort: { key: "name" },
  columns: [{ key: "name", label: "Person" }, { key: "turns", label: "Messages", numeric: true }] });
table.update([{ name: "Bruno", turns: 3 }, { name: "anna", turns: 10 }, { name: "Carla", turns: 1 }]);
const cells = () => walk(table.node).filter((n) => n.tagName === "TD").map((n) => n.textContent);
const heads = () => walk(table.node).filter((n) => n.tagName === "TH").map((n) => n.getAttribute("aria-sort"));
const count = () => walk(table.node).find((n) => n._cls.has("ad-count")).textContent;
const byName = cells();
const sortButtons = walk(table.node).filter((n) => n._cls.has("ad-sort"));
sortButtons[1].click();
const byTurns = cells(); const headsTurns = heads();
sortButtons[1].click();
const byTurnsUp = cells();
const input = walk(table.node).find((n) => n.tagName === "INPUT");
input.value = "ar"; input.dispatchEvent({ type: "input" });
const found = cells(); const foundCount = count();
input.value = "zzz"; input.dispatchEvent({ type: "input" });
console.log(JSON.stringify({ byName, byTurns, headsTurns, byTurnsUp, found, foundCount, none: cells() }));
""")
    assert out["byName"] == ["anna", "10", "Bruno", "3", "Carla", "1"]
    assert out["byTurns"] == ["anna", "10", "Bruno", "3", "Carla", "1"]
    assert out["headsTurns"] == ["none", "descending"]
    assert out["byTurnsUp"] == ["Carla", "1", "Bruno", "3", "anna", "10"]
    assert out["found"] == ["Carla", "1"] and out["foundCount"] == "1 of 3"
    assert out["none"] == ["No match."]


@needs_node
def test_people_lock_the_owner_and_yourself():
    out = run_node("""
const view = { you: "u1", people: [
  { id: "u1", name: "Boss", username: "boss", role: "admin", owner: true, disabled: false, groups: [], source: "local" },
  { id: "u2", name: "Dana", username: "dana", role: "user", owner: false, disabled: false,
    groups: [{ id: "g1", name: "Sales" }], source: "sso" } ] };
const client = { request: async () => view };
const { renderPeople } = await import("__JS__/components/admin_people.js");
const box = document.createElement("section");
await renderPeople(box, client);
const rows = walk(box).filter((n) => n.tagName === "TR").slice(1);
const selects = rows.map((row) => walk(row).find((n) => n.tagName === "SELECT").disabled);
const switches = rows.map((row) => walk(row).find((n) => n._cls.has("ad-switch")).disabled);
console.log(JSON.stringify({ selects, switches, text: box.textContent }));
""")
    assert out["selects"] == [True, False] and out["switches"] == [True, False]
    assert "Company sign-in" in out["text"] and "Sales" in out["text"]
