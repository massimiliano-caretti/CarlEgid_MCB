"""
FEAT-21 by group: More > Statistics (interface/js/components/stats_panel.js) in node with the fake DOM of
test_artifacts_interface.py. For the owner's "All users" view: the group filter lists every group and asks the engine
again with the chosen one, the Groups table marks the members also in other groups, the accounts show their groups;
"My usage" hides the filter and never sends a group.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

SCRIPT = r"""
// utils/dom.js clear() empties a node child by child
Object.defineProperty(FakeNode.prototype, "firstChild", { get() { return this.children[0] || null; } });
FakeNode.prototype.removeChild = function (node) { node.remove(); return node; };
const { appState } = await import("__JS__/state/app_state.js");
appState.set?.("config", { access: { owner: true } });
const ALL = { days: 30, group: null, groups: [{ id: "g1", name: "lab" }, { id: "g2", name: "office" }],
  totals: { turns: 5, seconds: 10, tool_calls: 0, tool_errors: 0, coding_turns: 0, prompt_tokens: 100, output_tokens: 10, cost: null },
  per_day: [{ day: "2026-12-01", turns: 5, seconds: 10 }], per_model: [{ model: "m", turns: 5, avg_seconds: 2, prompt_tokens: 100, output_tokens: 10, cost: null }],
  per_user: [{ user_id: "u2", name: "Account 2", turns: 3, chats: 2, prompt_tokens: 60, output_tokens: 6, cost: null, groups: ["lab", "office"] }],
  per_group: [{ group_id: "g1", name: "lab", members: 2, shared_members: 1, active_accounts: 2, chats: 2, turns: 3, prompt_tokens: 60, output_tokens: 6, cost: null },
              { group_id: "g2", name: "office", members: 2, shared_members: 1, active_accounts: 1, chats: 1, turns: 2, prompt_tokens: 40, output_tokens: 4, cost: null }],
  tools: [], per_agent: [], benchmark: [] };
const asked = [];
const client = { stats: async (days, scope, group = "") => { asked.push([days, scope, group]);
  if (scope !== "all") return { ...ALL, groups: [], per_group: [], per_user: [] };
  return group ? { ...ALL, group, per_group: ALL.per_group.filter((g) => g.group_id === group) } : ALL; } };
const { openStatsPanel } = await import("__JS__/components/stats_panel.js");
openStatsPanel(client);
await tick(); await tick();
const dialog = layer.lastElementChild;
const selects = walk(dialog).filter((n) => n.tagName === "select");
const [period, scope, group] = selects;
const mineHidden = group.hidden;
period.value = "30"; scope.value = "all"; await scope.dispatch("change"); await tick(); await tick();
const options = group.children.map((n) => n.attrs.value ?? n.value);
const shownForAll = !group.hidden;
const tables = walk(dialog).filter((n) => n.tagName === "table").map((n) => n.children[0].textContent);
const textAll = dialog.textContent;
group.value = "g2"; await group.dispatch("change"); await tick(); await tick();
const groupRows = walk(dialog).filter((n) => n.tagName === "table")[1].children[1].children.length;
console.log(JSON.stringify({ asked, mineHidden, shownForAll, options, tables, groupRows,
  marked: textAll.includes("2 (1 also in other groups)"), note: textAll.includes("counted in each of them"),
  accountGroups: textAll.includes("lab, office"), period: period.value }));
"""


@needs_node
def test_the_group_filter_and_the_groups_table():
    out = run_node(SCRIPT)
    assert out["asked"][0][2] == ""                # the first load (the fake select has no value yet): no group
    assert out["asked"][1:] == [[30, "all", ""], [30, "all", "g2"]]
    assert out["mineHidden"] is True and out["shownForAll"] is True
    assert out["options"] == ["", "g1", "g2"]
    assert [head[:5] for head in out["tables"]] == ["Model", "Group", "Accou"]   # models, groups, accounts
    assert out["marked"] and out["note"] and out["accountGroups"]
    assert out["groupRows"] == 1                   # the filter keeps the chosen group only


PRICES = r"""
const { pricesSection } = await import("__JS__/components/stats_panel.js");
const asked = []; let reloads = 0;
const client = { usagePrices: async () => { asked.push(["get"]); return { models: { "claude-*": [3, 15] } }; },
  saveUsagePrices: async (models) => { asked.push(["put", models]);
    if (models.bad) throw new Error("The prices of bad must be two numbers");
    return { models }; } };
const section = pricesSection(client, () => { reloads += 1; });
const rows = () => walk(section).filter((n) => n.tagName === "div" && n.children.length === 4 && n.children[0].tagName === "input");
const before = rows().length;
section.open = true; await section.dispatch("toggle"); await tick();
await section.dispatch("toggle"); await tick();              // opened again: not asked again
const loaded = rows().map((r) => r.children.slice(0, 3).map((i) => i.value));
await buttonsNamed(section, "Add a model")[0].click();
const [name, input, output] = rows()[1].children;
name.value = " gpt-5* "; input.value = "1.25"; output.value = "10";
await buttonsNamed(section, "Add a model")[0].click();        // an empty line: left out
await buttonsNamed(section, "Save prices")[0].click(); await tick();
const status = walk(section).find((n) => n.attrs.role === "status").textContent;
await buttonsNamed(rows()[0], "Remove")[0].click();
rows()[0].children[0].value = "bad";
await buttonsNamed(section, "Save prices")[0].click(); await tick();
const error = walk(section).find((n) => n.attrs.role === "status").textContent;
console.log(JSON.stringify({ before, asked, loaded, status, error, reloads }));
"""


@needs_node
def test_the_owner_edits_the_prices_of_remote_models():
    out = run_node(PRICES)
    assert out["before"] == 0                       # nothing asked before the section is opened
    assert out["loaded"] == [["claude-*", "3", "15"]]
    assert [a[0] for a in out["asked"]] == ["get", "put", "put"]
    assert out["asked"][1][1] == {"claude-*": [3, 15], "gpt-5*": [1.25, 10]}
    assert out["status"] == "Prices saved" and out["reloads"] == 1
    assert out["asked"][2][1] == {"bad": [1.25, 10]} and "two numbers" in out["error"]
