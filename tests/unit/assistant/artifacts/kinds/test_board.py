"""The board kind (kinds/kanban.py, kanban_text.py, assets/kanban_state.js): the forgiving lines, the default columns,
the JSON a model or artifact_data writes, the page (a readable board without the script), the exports, and the state
the page keeps (merge by card id, typed cards, moves)."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import kanban
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.kanban_text import card, normalize, parse, signature, to_markdown
from tests.support.kind_pages import whole

SOURCE = """# Launch
Spring plan

## To do
- Write the press release #words @2027-03-01
- Book the venue #events
## In progress
- Design the page #web
## Done
- Pick the name
"""


def _cards(data):
    return [[item["text"] for item in column["cards"]] for column in data["columns"]]


def test_the_simple_lines():
    data = parse(SOURCE)
    assert data["title"] == "Launch" and data["subtitle"] == "Spring plan"
    assert [column["id"] for column in data["columns"]] == ["todo", "doing", "done"]
    assert _cards(data) == [["Write the press release", "Book the venue"], ["Design the page"], ["Pick the name"]]
    first = data["columns"][0]["cards"][0]
    assert first["tags"] == ["words"] and first["due"] == "2027-03-01" and first["id"].startswith("s")
    assert parse(to_markdown(data)) == data


def test_sloppy_lines_are_forgiven():
    text = """  # Trasloco
  Da fare:
    1. scatoloni   #casa   @15 gennaio 2027
    * chiamare il notaio @15/01/2027
  disdire il gas
  **Fatto**
  + [x] contratto firmato
  - contratto firmato
"""
    data = parse(text)
    assert [column["title"] for column in data["columns"]] == ["Da fare", "Fatto"]
    assert _cards(data) == [["scatoloni", "chiamare il notaio", "disdire il gas"], ["contratto firmato"] * 2]
    assert data["columns"][0]["cards"][0]["due"] == "2027-01-15" and data["columns"][0]["cards"][1]["due"] == "2027-01-15"
    ids = [item["id"] for item in data["columns"][1]["cards"]]
    assert ids[1] == ids[0] + "-2"                                               # the same text twice: two ids


def test_no_columns_gives_the_default_three():
    data = parse("- [ ] buy milk\n- [x] call the bank\n- fix the bike @friday")
    assert [column["title"] for column in data["columns"]] == ["To do", "In progress", "Done"]
    assert _cards(data) == [["buy milk", "fix the bike"], [], ["call the bank"]]
    assert data["columns"][0]["cards"][1]["due"] == "friday"
    assert _cards(parse("")) == [[], [], []] and parse("# Empty")["title"] == "Empty"
    assert [column["title"] for column in parse("columns: Backlog, Doing | Shipped")["columns"]] == \
        ["Backlog", "Doing", "Shipped"]


def test_card_lines():
    assert card("Call the bank #Home #home @2027-1-5") == {"text": "Call the bank", "tags": ["home"], "due": "2027-01-05"}
    assert card("Fix C# code issue #dev") == {"text": "Fix C# code issue", "tags": ["dev"], "due": ""}
    assert card("Mail team@example.org") == {"text": "Mail team@example.org", "tags": [], "due": ""}


def test_json_is_read_forgivingly_and_kept_as_markdown():
    value = {"title": "Sprint", "columns": [{"name": "Backlog", "cards": ["a #x", {"title": "b", "tags": ["#Y"],
                                                                                    "due": "1 marzo 2027"}]},
                                            {"title": "Done", "items": [{"text": "c"}]}]}
    data = normalize(value)
    assert _cards(data) == [["a", "b"], ["c"]] and data["columns"][0]["cards"][1] == {
        "id": data["columns"][0]["cards"][1]["id"], "text": "b", "tags": ["y"], "due": "2027-03-01"}
    assert _cards(normalize({"To do": ["x"], "Done": ["y"]})) == [["x"], ["y"]]
    files = kinds.render("board", {"kanban.md": json.dumps(value)})
    assert parse(files["kanban.md"].decode()) == data
    state = normalize(json.loads(kinds.export("board", "json", {"kanban.md": SOURCE}).content))   # its own JSON
    assert state == parse(SOURCE)


def test_the_page_draws_the_board_escaped(parse_html):
    source = {"kanban.md": "# <b>B</b>\n## Col <i>\n- card <script>x</script> #t\n"}
    html = whole(kinds.render("board", source))       # its kind code inline
    page = parse_html(html)
    assert page.self_contained() and "<b>B" not in html and "<script>x" not in html and "&lt;i&gt;" in html
    assert page.count("section", **{"class": "kb-col kb-c1"}) == 1 and page.count("li", **{"class": "kb-card"}) == 1
    payload = json.loads(html.split('id="kb-data">')[1].split("</script>")[0].replace("\\u003c", "<")
                         .replace("\\u003e", ">").replace("\\u0026", "&"))
    assert payload["sig"] == signature(parse(source["kanban.md"])) and payload["columns"][0]["cards"][0]["tags"] == ["t"]
    assert "eval(" not in html and "innerHTML" not in html


def test_validate_blank_exports_and_capability():
    assert "needs kanban.md" in kanban.validate({})[0]
    assert kanban.validate({"kanban.md": SOURCE}) == []
    assert _cards(parse(kanban.blank("Plan")["kanban.md"])) == [[], [], []]
    rows = list(csv.reader(io.StringIO(kinds.export("board", "csv", {"kanban.md": SOURCE}).content.decode())))
    assert rows[0] == ["column", "card", "tags", "due", "description", "checklist", "comments", "archived"]
    assert rows[1] == ["To do", "Write the press release", "words", "2027-03-01", "", "", "", ""]
    assert kinds.export("board", "md", {"kanban.md": SOURCE}).content.decode() == to_markdown(parse(SOURCE))
    assert kinds.kind("board").capabilities == {"db": True} and kinds.kind("board").entry == "kanban.md"
    assert kinds.kind("whiteboard").entry != "kanban.md"


STATE = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "kanban_state.js"), "utf8"), context);
const B = context.CarlEgidBoard;
const source = JSON.parse(process.argv[2]);
const out = {};
const names = (state) => state.columns.map((c) => c.cards.map((k) => k.text));
// no stored state, the same sig, no sig (written by artifact_data): shown as given
out.fresh = names(B.merge(null, source));
const mine = B.copy(source); B.move(mine, mine.columns[0].cards[0].id, 2, 0);
out.same = names(B.merge(mine, source));
const plain = {columns: [{id: "x", title: "Mine", cards: ["one", {text: "two", tags: ["a"]}]}]};
out.nosig = names(B.merge(plain, source)); out.nosigKept = B.merge(plain, source).sig === undefined;
// a new source: the card moved stays moved, a card removed from the source goes, a new one comes, a user card stays
const next = B.copy(source);
next.sig = "new"; next.columns[1].cards = [{id: "s-new", text: "New task", tags: [], due: ""}];
mine.columns[1].cards.push({id: "u1", text: "Mine", tags: [], due: ""});
mine.gone = [];
out.merged = names(B.merge(mine, next));
// a deleted source card does not come back
const deleted = B.copy(source); deleted.gone = [deleted.columns[0].cards[1].id]; deleted.columns[0].cards.splice(1, 1);
out.gone = names(B.merge(deleted, Object.assign(B.copy(source), {sig: "other"})));
out.card = B.card("Ship it  #Release #release @15/01/2027 now");
out.card2 = B.card("Plain card");
const moving = B.copy(source); const id = moving.columns[0].cards[0].id;
out.move = [B.move(moving, id, 0, 5), B.move(moving, id, 0, 1), B.move(moving, id, 0, 0), B.move(moving, id, 9, 0)];
out.due = [B.due("2027-01-01", "2027-01-10"), B.due("2027-01-12", "2027-01-10"), B.due("2027-02-01", "2027-01-10"), B.due("friday", "2027-01-10")];
const dirty = B.clean({columns: [{id: "a", title: 5, cards: [null, "", {text: "x".repeat(400), tags: "no"}, {id: "dup", text: "1"}, {id: "dup", text: "2"}]}, "bad"], sig: 3});
out.clean = {n: dirty.columns.length, len: dirty.columns[0].cards[0].text.length, tags: dirty.columns[0].cards[0].tags,
             ids: new Set(dirty.columns[0].cards.map((k) => k.id)).size, sig: dirty.sig === undefined, title: dirty.columns[0].title};
out.id = /^u[0-9a-z]+$/.test(B.newId());
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_state_merges_by_card_id():
    data = parse(SOURCE)
    state = {"columns": data["columns"], "sig": signature(data)}
    done = subprocess.run(["node", "-e", STATE, str(ASSETS), json.dumps(state)], capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["fresh"] == _cards(data)
    assert out["same"] == [["Book the venue"], ["Design the page"], ["Write the press release", "Pick the name"]]
    assert out["nosig"] == [["one", "two"]] and out["nosigKept"] is True
    assert out["merged"] == [["Book the venue"], ["Mine", "New task"], ["Write the press release", "Pick the name"],
                             ] or out["merged"] == [["Book the venue"], ["New task", "Mine"],
                                                    ["Write the press release", "Pick the name"]]
    assert out["gone"] == [["Write the press release"], ["Design the page"], ["Pick the name"]]
    assert out["card"] == {"text": "Ship it now", "tags": ["release"], "due": "2027-01-15"}
    assert out["card2"] == {"text": "Plain card", "tags": [], "due": ""}
    assert out["move"] == [True, False, True, False]                           # to the end, already there, back, no column
    assert out["due"] == ["late", "soon", "", ""]
    assert out["clean"] == {"n": 1, "len": 280, "tags": [], "ids": 3, "sig": True, "title": "5"}   # 3 cards, 3 ids
    assert out["id"] is True


COLUMNS = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "kanban_state.js"), "utf8"), context);
const cases = JSON.parse(process.argv[2]);
console.log(JSON.stringify(cases.map(([stored, source]) => context.CarlEgidBoard.merge(stored, source))));
"""


def _column_cases():
    data = parse(SOURCE)
    old = {"columns": data["columns"], "sig": signature(data)}
    newer = json.loads(json.dumps(old))
    newer["sig"] = "next"
    newer["columns"].insert(2, {"id": "review", "title": "Review", "cards": [{"id": "s-r", "text": "Check it",
                                                                            "tags": [], "due": ""}]})
    newer["columns"][3]["cards"].append({"id": "s-late", "text": "Late card", "tags": [], "due": ""})
    renamed = json.loads(json.dumps(old))                     # renamed and deleted on the page, not rearranged
    renamed["columns"][1].update(title="Working", renamed=True)
    renamed["goneCols"] = ["done"]
    del renamed["columns"][2]
    arranged = json.loads(json.dumps(old))                    # a column added and the order changed on the page
    arranged["columns"] = [arranged["columns"][2], arranged["columns"][0],
                           {"id": "u-ideas", "title": "Ideas", "renamed": True,
                            "cards": [{"id": "u-1", "text": "An idea", "tags": [], "due": ""}]}, arranged["columns"][1]]
    arranged["arranged"] = True
    return [[renamed, newer], [arranged, newer], [renamed, old]]


def _shape(state):
    return [(column["id"], column["title"], [item["text"] for item in column["cards"]]) for column in state["columns"]]


def test_columns_changed_on_the_page_survive_a_new_source():
    from engine.assistant.artifacts.kinds.kanban_text import merge

    cases = _column_cases()
    mine = [merge(stored, source) for stored, source in cases]
    assert _shape(mine[0]) == [("todo", "To do", ["Write the press release", "Book the venue"]),
                               ("doing", "Working", ["Design the page"]), ("review", "Review", ["Check it"])]
    assert mine[0]["goneCols"] == ["done"]
    assert _shape(mine[1]) == [("done", "Done", ["Pick the name", "Late card"]),
                               ("todo", "To do", ["Write the press release", "Book the venue"]),
                               ("review", "Review", ["Check it"]), ("u-ideas", "Ideas", ["An idea"]),
                               ("doing", "In progress", ["Design the page"])]
    assert _shape(mine[2]) == _shape(cases[2][0])                                   # the same sig: as stored
    if shutil.which("node"):                                                        # the page merges the same way
        done = subprocess.run(["node", "-e", COLUMNS, str(ASSETS), json.dumps(cases)], capture_output=True,
                              text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        assert [_shape(state) for state in json.loads(done.stdout)] == [_shape(state) for state in mine]


def test_exports_read_the_board_as_its_viewers_left_it():
    data = parse(SOURCE)
    state = {"columns": json.loads(json.dumps(data["columns"])), "sig": signature(data), "goneCols": ["done"]}
    state["columns"][1].update(title="Working", renamed=True)
    state["columns"][1]["cards"].append({"id": "u-9", "text": "Added on the page", "tags": ["web"], "due": ""})
    del state["columns"][2]
    source = {"kanban.md": SOURCE, kanban.LIVE: json.dumps(state)}
    rows = list(csv.reader(io.StringIO(kinds.export("board", "csv", source).content.decode())))
    assert [row[:4] for row in rows[1:]] == [["To do", "Write the press release", "words", "2027-03-01"],
                                             ["To do", "Book the venue", "events", ""], ["Working", "Design the page", "web", ""],
                                             ["Working", "Added on the page", "web", ""]]
    text = kinds.export("board", "md", source).content.decode()
    assert "## Working\n- Design the page #web\n- Added on the page #web" in text and "Done" not in text
    assert [column["title"] for column in json.loads(kinds.export("board", "json", source).content)["columns"]] == \
        ["To do", "Working"]
    assert "Added on the page" in kinds.export("board", "html", source).content.decode()
    broken = {"kanban.md": SOURCE, kanban.LIVE: "{not json"}                         # a bad state: the source
    assert kinds.export("board", "md", broken).content.decode() == to_markdown(data)


DETAILED = """# Plan

## To do
- Book the venue #events
  > Ask for **two** quotes
  > and compare them
  - [x] Call the hall
  - [ ] Call the hotel
- Plain card
"""
CLEAN = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "kanban_state.js"), "utf8"), context);
console.log(JSON.stringify(context.CarlEgidBoard.clean(JSON.parse(process.argv[2]))));
"""


def test_card_details_wip_and_archive_are_kept_and_exported():
    from engine.assistant.artifacts.kinds.kanban_text import clean

    data = parse(DETAILED)
    venue = data["columns"][0]["cards"][0]
    assert venue["desc"] == "Ask for **two** quotes\nand compare them"
    assert venue["checklist"] == [{"text": "Call the hall", "done": True}, {"text": "Call the hotel", "done": False}]
    assert "desc" not in data["columns"][0]["cards"][1]
    assert parse(to_markdown(data)) == data                                          # kanban.md keeps them
    state = {"columns": json.loads(json.dumps(data["columns"])), "sig": signature(data)}
    state["columns"][0]["wip"] = 1
    state["columns"][0]["cards"][0]["comments"] = [{"text": "Hall booked", "at": "2027-01-02T10:00:00Z"},
                                                   {"text": " ", "at": ""}, "junk"]
    state["columns"][0]["cards"][1]["archived"] = True
    state["columns"][0]["cards"][1]["checklist"] = [{"text": "x" * 500, "done": "yes"}] * 80
    kept = clean(state)
    first = kept["columns"][0]
    assert first["wip"] == 1 and first["cards"][0]["comments"] == [{"text": "Hall booked", "at": "2027-01-02T10:00:00Z"}]
    assert first["cards"][1]["archived"] is True and len(first["cards"][1]["checklist"]) == 50
    assert first["cards"][1]["checklist"][0] == {"text": "x" * 200, "done": False}
    if shutil.which("node"):                                                         # the page cleans the same way
        done = subprocess.run(["node", "-e", CLEAN, str(ASSETS), json.dumps(state)], capture_output=True, text=True,
                              timeout=60)
        assert done.returncode == 0, done.stderr
        page = json.loads(done.stdout)
        assert [[{k: v for k, v in c.items() if k != "id"} for c in col["cards"]] for col in page["columns"]] == \
            [[{k: v for k, v in c.items() if k != "id"} for c in col["cards"]] for col in kept["columns"]]
        assert page["columns"][0]["wip"] == 1
    source = {"kanban.md": DETAILED, kanban.LIVE: json.dumps(state)}
    rows = list(csv.reader(io.StringIO(kinds.export("board", "csv", source).content.decode())))
    assert rows[1][4:] == ["Ask for **two** quotes\nand compare them", "[x] Call the hall; [ ] Call the hotel",
                           "2027-01-02T10:00:00Z Hall booked", ""]
    assert rows[2][7] == "yes"
    text = kinds.export("board", "md", source).content.decode()
    assert "  > Ask for **two** quotes" in text and "Plain card" not in text        # archived: not in kanban.md
    exported = json.loads(kinds.export("board", "json", source).content)
    assert exported["columns"][0]["cards"][1]["archived"] is True and exported["columns"][0]["wip"] == 1
    html = kinds.export("board", "html", source).content.decode()
    assert '<span class="kb-badge kb-check">✓ 1/2</span>' in html and "kb-comments" in html
    assert 'data-id="' + kept["columns"][0]["cards"][1]["id"] + '" hidden' in html
