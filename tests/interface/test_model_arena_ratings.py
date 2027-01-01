"""
The Model Arena's leaderboard (interface/js/components/model_arena_ratings.js) in node with the fake DOM of
test_artifacts_interface.py: an accessible table per comparison group (caption, header cells with their scope, numbers
right-aligned, the interval as "±N" with its full range for a screen reader), the models not rated yet named with the
votes they miss; below the gate, the votes still needed and no table; the page asks for it once it is drawn and again
after a vote, and the "Votes counted" choice asks the engine for blind votes only or all of them.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_model_arena_page import run_page

READY = """{ ready: true, votes: 14, votes_needed: 0, blind_only: true, auto: true, blind_votes: 14, all_votes: 20,
  min_votes: 10, min_votes_per_model: 3, resamples: 200, method: "bradley-terry", models: [
  { name: "beta:8b", group: 0, votes: 12, wins: 8, losses: 3, ties: 1, votes_needed: 0, rating: 1088, ci: 61, ci_low: 1030, ci_high: 1152 },
  { name: "alpha:4b", group: 0, votes: 10, wins: 3, losses: 6, ties: 1, votes_needed: 0, rating: 912, ci: 70, ci_low: 845, ci_high: 985 },
  { name: "gamma:1b", group: 0, votes: 1, wins: 0, losses: 1, ties: 0, votes_needed: 2, rating: null, ci: null, ci_low: null, ci_high: null },
  { name: "delta:2b", group: 1, votes: 3, wins: 2, losses: 1, ties: 0, votes_needed: 0, rating: 1035, ci: 120, ci_low: 900, ci_high: 1140 },
  { name: "eps:3b", group: 1, votes: 3, wins: 1, losses: 2, ties: 0, votes_needed: 0, rating: 965, ci: 118, ci_low: 860, ci_high: 1100 }] }"""


@needs_node
def test_the_leaderboard_is_an_accessible_table_per_group():
    out = run_page(f"""
const {{ ratingsView }} = await import("__JS__/components/model_arena_ratings.js");
const view = ratingsView({READY});
const tables = byClass(view, "arena-ratings-table");
const first = tables[0];
const cells = (tag) => walk(first).filter((n) => n.tagName === tag);
const hidden = byClass(first, "visually-hidden").map((n) => n.textContent);
const plusMinus = walk(first).filter((n) => n.attrs["aria-hidden"] === "true").map((n) => n.textContent);
console.log(JSON.stringify({{ tables: tables.length, captions: tables.map((t) => walk(t).find((n) => n.tagName === "caption")?.textContent || ""),
  colScopes: cells("th").filter((n) => n.attrs.scope === "col").length, rowHeads: cells("th").filter((n) => n.attrs.scope === "row").map((n) => n.textContent),
  numeric: cells("td").filter((n) => n.className.includes("num")).length, tds: cells("td").length, hidden, plusMinus,
  text: view.textContent }}));
""")
    assert out["tables"] == 2 and all(out["captions"]) and "Bradley-Terry" in out["captions"][0]
    assert "never compared" in out["captions"][1]
    assert out["colScopes"] == 5 and out["rowHeads"] == ["beta:8b", "alpha:4b"] and out["numeric"] == out["tds"] == 8
    assert out["plusMinus"] == ["±61", "±70"] and out["hidden"] == ["from 1030 to 1152", "from 845 to 985"]
    assert "gamma:1b (2 more votes)" in out["text"] and "the 14 blind votes" in out["text"]
    assert "200 resamples" in out["text"]


@needs_node
def test_below_the_gate_it_says_how_many_votes_are_missing():
    out = run_page("""
const { ratingsView } = await import("__JS__/components/model_arena_ratings.js");
const view = ratingsView({ ready: false, votes: 7, votes_needed: 3, blind_only: false, auto: true, blind_votes: 2, all_votes: 7,
  min_votes: 10, min_votes_per_model: 3, resamples: 200, models: [{ name: "x", group: 0, votes: 7, rating: null }] });
console.log(JSON.stringify({ tables: byClass(view, "arena-ratings-table").length, text: view.textContent }));
""")
    assert out["tables"] == 0 and "need 3 more votes" in out["text"] and "at least 10 votes" in out["text"]
    assert "the 2 blind votes are not enough" in out["text"]


@needs_node
def test_the_page_asks_once_drawn_after_a_vote_and_for_the_votes_chosen():
    out = run_page(f"""
const client = withStream(fakeClient({{ "/api/model-arena/catalog": CATALOG, "/api/model-arena/ratings": {READY},
  "/api/model-arena/runs/r1/vote": {{ run_id: "r1", vote: "a", blind: false, models: {{ a: "alpha:4b", b: "beta:8b" }}, metrics: {{}},
    wins: {{ pairs: [], models: [] }} }} }}));
stream([{{ type: "start", run_id: "r1", blind: false, together: false, models: {{ a: "alpha:4b", b: "beta:8b" }} }},
  {{ type: "done", run_id: "r1", votable: true, restored: {{}} }}]);
const {{ openModelArenaPage }} = await import("__JS__/components/model_arena_page.js");
const page = await openModelArenaPage(client);
await tick();
const root = pageRoot();
const drawn = byClass(root, "arena-ratings-table").length;
inputNamed(root, "prompt").value = "hi";
inputNamed(root, "model_a").value = "alpha:4b"; inputNamed(root, "model_b").value = "beta:8b";
await buttonsNamed(root, "Compare")[0].click(); await tick(); await tick();
await buttonsNamed(root, "A is better")[0].click(); await tick();
const picker = inputNamed(root, "ratings_votes");
picker.value = "blind"; await picker.dispatch("change");
picker.value = "all"; await picker.dispatch("change");
page.close();
console.log(JSON.stringify({{ drawn, ratings: client.calls.map((c) => c.path).filter((p) => p.includes("ratings")) }}));
""")
    assert out["drawn"] == 2
    assert out["ratings"] == ["/api/model-arena/ratings", "/api/model-arena/ratings",
                              "/api/model-arena/ratings?blind_only=true", "/api/model-arena/ratings?blind_only=false"]
