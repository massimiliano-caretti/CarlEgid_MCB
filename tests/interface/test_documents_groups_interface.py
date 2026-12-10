"""
PC-4.3: the "Shared with groups" section of a collection (interface/js/components/documents_groups.js, opened from
the Documents panel's collection editor). Nothing of it loads at start-up (a dynamic import, its own stylesheet and
page catalog); the total of people reached is shown and follows every change; one row per group says its access
with a coloured class, real radio buttons and a badge of the people it reaches (and of those their groups' limit
keeps out); the owning group's row is locked on write; opening the collection to more people runs the
sensitive-data check first (refused: nothing is sent and the row goes back), narrowing it never asks.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.interface.test_review_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]

VIEW = """
const view = { collection_id: "c1", owner_group: "g-ed", people: 4, member_accounts: 0, groups: [
  { id: "g-ed", name: "Editors", access: "owner", members: 1, reach: 1, limited: 0 },
  { id: "g-sales", name: "Sales", access: "read", members: 3, reach: 3, limited: 0 },
  { id: "g-vend", name: "Vendors", access: "", members: 2, reach: 1, limited: 1 } ] };
const calls = [];
let checks = 0;
let allow = true;
const client = { request: async (url, options) => {
    if (!options) return view;
    const body = options.body;
    calls.push({ url, method: options.method, body });
    const access = Object.fromEntries(body.grants.map((g) => [g.group_id, g.access]));
    if (body.owner_group) access[body.owner_group] = "owner";
    const groups = view.groups.map((g) => ({ ...g, access: access[g.id] || "" }));
    return { ...view, owner_group: body.owner_group, groups,
      people: groups.filter((g) => g.access).reduce((n, g) => n + g.reach, 0) };
  } };
const beforeShare = async () => { checks += 1; return allow; };
const render = async () => {
  const { renderGroupSharing } = await import("__JS__/components/documents_groups.js");
  const box = document.createElement("section");
  await renderGroupSharing(client, { id: "c1", name: "Handbook" }, box, { beforeShare });
  return box;
};
const rows = (box) => walk(box).filter((n) => n.attrs.role === "listitem");
const radio = (row, value) => walk(row)
  .find((n) => n.tagName === "INPUT" && n.attrs.type === "radio" && n.value === value);
const pick = async (row, value) => {
  const input = radio(row, value);
  input.checked = true;
  input.dispatchEvent({ type: "change" });
  await tick(); await tick();
};
const state = (box) => rows(box)
  .map((row) => row.className + "|" + walk(row).find((n) => n._cls.has("dg-badge")).textContent);
const total = (box) => walk(box).find((n) => n._cls?.has("dg-total-number")).textContent;
const status = (box) => walk(box).find((n) => n._cls?.has("dg-status")).textContent;
"""


def test_nothing_loads_at_start_up_and_the_catalog_is_complete():
    panel = (ROOT / "interface" / "js" / "components" / "documents_panel.js").read_text(encoding="utf-8")
    assert 'import("./documents_groups.js")' in panel and 'from "./documents_groups.js"' not in panel
    keys = json.loads((ROOT / "interface" / "i18n" / "keys.json").read_text(encoding="utf-8"))
    assert "Shared with groups" in keys and "Can write" in keys
    for path in sorted((ROOT / "interface" / "i18n").glob("??.json")):
        start_up = json.loads(path.read_text(encoding="utf-8"))
        page = json.loads((ROOT / "interface" / "i18n" / "pages" / "collection_groups" / path.name)
                          .read_text(encoding="utf-8"))
        assert not set(page) & set(start_up), path.name
        assert page["Shared with groups"] and page["Can read"] and page["reaches {count} people"], path.name
        assert start_up["shared with you: you can edit"], path.name
    css = (ROOT / "interface" / "css" / "documents_groups.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css and '[data-motion="reduce"]' in css


@needs_node
def test_rows_badges_and_the_owning_group():
    out = run_node(VIEW + """
const box = await render();
const [editors, sales, vendors] = rows(box);
const groups = walk(box).filter((n) => n.attrs.role === "radiogroup").map((n) => n.attrs["aria-labelledby"]);
console.log(JSON.stringify({
  state: state(box), total: total(box), text: box.textContent,
  ownerLocked: ["", "read", "write"].map((v) => radio(editors, v).disabled),
  ownerWrites: radio(editors, "write").checked,
  salesRead: radio(sales, "read").checked, vendorsNone: radio(vendors, "").checked,
  labelled: groups.every((id) => walk(box).some((n) => n.id === id)),
  styles: walk(document.head).map((n) => n.attrs?.href).filter(Boolean) }));
""")
    assert out["state"] == ["dg-row level-owner|reaches 1 people",
                            "dg-row level-read|reaches 3 people",
                            "dg-row level-none|2 people in the group · 1 kept out by their groups' limits"]
    assert out["total"] == "4" and "Shared with groups" in out["text"] and "Owning group" in out["text"]
    assert out["ownerLocked"] == [True, True, True] and out["ownerWrites"]
    assert out["salesRead"] and out["vendorsNone"] and out["labelled"]
    assert out["styles"] == ["css/documents_groups.css"]


@needs_node
def test_widening_runs_the_check_and_narrowing_does_not():
    out = run_node(VIEW + """
const box = await render();
allow = false;
await pick(rows(box)[2], "write");                        // refused by the sensitive-data check
const refused = { calls: calls.length, checks, state: state(box)[2], none: radio(rows(box)[2], "").checked };
allow = true;
await pick(rows(box)[2], "write");
const widened = { body: calls[calls.length - 1].body, checks, total: total(box), status: status(box),
  call: calls[calls.length - 1].method + " " + calls[calls.length - 1].url,
  state: state(box)[2] };
await pick(rows(box)[1], "");                             // Sales back to no access: no check
const narrowed = { body: calls[calls.length - 1].body, checks, total: total(box), state: state(box)[1] };
console.log(JSON.stringify({ refused, widened, narrowed }));
""")
    refused, widened, narrowed = out["refused"], out["widened"], out["narrowed"]
    assert refused == {"calls": 0, "checks": 1, "none": True,
                       "state": "dg-row level-none|2 people in the group · 1 kept out by their groups' limits"}
    assert widened["checks"] == 2 and widened["status"] == "Saved"
    assert widened["call"] == "PUT /api/knowledge/collections/c1/groups"
    assert widened["body"] == {"owner_group": "g-ed", "grants": [{"group_id": "g-sales", "access": "read"},
                                                                 {"group_id": "g-vend", "access": "write"}]}
    assert widened["total"] == "5" and widened["state"].startswith("dg-row level-write|reaches 1 people")
    assert narrowed["checks"] == 2 and narrowed["total"] == "2"
    assert narrowed["body"]["grants"] == [{"group_id": "g-vend", "access": "write"}]
    assert narrowed["state"] == "dg-row level-none|3 people in the group"
