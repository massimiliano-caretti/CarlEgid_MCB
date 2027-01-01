"""The concept map kind (kinds/conceptmap.py, conceptmap_text.py, conceptmap_layout.py and its JS twin): the forgiving
source, a layout with no overlaps in both modes, the page, the exports, and the page's layout equal to Python's."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import conceptmap
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.conceptmap_layout import choose, layout, overlaps, wrap
from engine.assistant.artifacts.kinds.conceptmap_text import MAX_NODES, count, normalize, parse, tints, to_markdown
from tests.support.kind_pages import whole

MAP = """# Renewable energy
layout: tree
- Solar
  - Photovoltaic
  - Solar thermal
- Wind
  - Onshore
  - Offshore
    - Floating
- Hydro
"""


def _texts(node: dict) -> list:
    return [node["text"], [_texts(child) for child in node["children"]]]


def test_the_simple_source_nests_by_indentation_and_reads_back():
    data = parse(MAP)
    assert data["title"] == "Renewable energy" and data["layout"] == "tree"
    assert _texts(data["root"]) == ["Renewable energy", [
        ["Solar", [["Photovoltaic", []], ["Solar thermal", []]]],
        ["Wind", [["Onshore", []], ["Offshore", [["Floating", []]]]]], ["Hydro", []]]]
    assert count(data["root"]) == 9
    assert parse(to_markdown(data)) == data


def test_sloppy_sources_are_forgiven():
    sloppy = ("```markdown\n#  **Il ciclo dell'acqua**  \n\n"
              "1. Evaporazione:\n\t* Il sole scalda il mare\n\t* Traspirazione\n"
              "2) Condensazione\n    + Nuvole\n        • Cumuli\n\n- Precipitazione   \n```")
    data = parse(sloppy.replace("```markdown\n", "").replace("\n```", ""))
    assert _texts(data["root"]) == ["Il ciclo dell'acqua", [
        ["Evaporazione", [["Il sole scalda il mare", []], ["Traspirazione", []]]],
        ["Condensazione", [["Nuvole", [["Cumuli", []]]]]], ["Precipitazione", []]]]
    headings = parse("Topic: Rome\n## History\n- Kings\n- Republic\n### Empire\n- Augustus\n## Food")
    assert _texts(headings["root"]) == ["Rome", [["History", [["Kings", []], ["Republic", []],
                                                              ["Empire", [["Augustus", []]]]]], ["Food", []]]]
    one_top = parse("- Planets\n  - Mars\n  - Venus")              # a single top bullet: the centre
    assert _texts(one_top["root"]) == ["Planets", [["Mars", []], ["Venus", []]]]
    plain = parse("Cats\n  Lions\n  Tigers")                       # no bullets at all
    assert _texts(plain["root"]) == ["Cats", [["Lions", []], ["Tigers", []]]]
    assert parse("")["root"] == {"text": "", "children": []}
    assert parse("layout: radiale\n# X\n- a")["layout"] == "radial"
    many = parse("# Big\n" + "\n".join(f"- idea {index}" for index in range(MAX_NODES + 50)))
    assert count(many["root"]) == MAX_NODES + 1


def test_json_is_read_forgivingly_and_kept_as_markdown():
    data = normalize({"topic": "Music", "branches": [{"label": "Rock", "children": ["Punk", {"name": "Grunge"}]},
                                                      "Jazz", {"text": ""}]})
    assert _texts(data["root"]) == ["Music", [["Rock", [["Punk", []], ["Grunge", []]]], ["Jazz", []]]]
    assert normalize({"root": {"text": "A", "children": [{"text": "B"}]}})["root"]["children"][0]["text"] == "B"
    files = kinds.render("conceptmap", {"conceptmap.md": json.dumps({"center": "C", "children": ["x", "y"]})})
    assert files["conceptmap.md"].decode().startswith("# C\n- x\n- y")


def _tree(branches: int, leaves: int) -> dict:
    return {"text": "A rather long central topic", "children": [
        {"text": f"Branch number {b} with a few words", "children": [
            {"text": f"Leaf {b}.{n} that wraps onto a second line maybe", "children": []} for n in range(leaves)]}
        for b in range(branches)]}


@pytest.mark.parametrize("mode", ["radial", "tree"])
@pytest.mark.parametrize("shape", [(1, 0), (3, 1), (8, 3), (25, 6)])
def test_no_two_boxes_overlap(mode, shape):
    placed = layout(_tree(*shape), mode)
    assert overlaps([dict(item) for item in placed["nodes"]]) == []
    x, y, w, h = placed["box"]
    for item in placed["nodes"]:
        assert x <= item["x"] - item["w"] / 2 and item["x"] + item["w"] / 2 <= x + w
        assert y <= item["y"] - item["h"] / 2 and item["y"] + item["h"] / 2 <= y + h
    assert len(placed["edges"]) == len(placed["nodes"]) - 1


def test_folding_hides_a_branch_and_counts_it():
    placed = layout(_tree(3, 4), "tree", folded={"0.1"})
    ids = {item["id"] for item in placed["nodes"]}
    assert "0.1" in ids and "0.1.0" not in ids and "0.0.3" in ids
    assert next(item for item in placed["nodes"] if item["id"] == "0.1")["hidden"] == 4
    assert choose(_tree(5, 2)) == "radial" and choose(_tree(2, 2)) == "tree" and choose(_tree(20, 5)) == "tree"


def test_text_wraps_and_long_words_are_cut():
    assert wrap("one two three four five six seven eight nine ten", 100, 14) == [
        "one two", "three four", "five six", "seven eight", "nine ten"]             # 12 characters of 7.84 px
    assert all(len(line) <= 12 for line in wrap("x" * 40, 100, 14))
    assert wrap("东京都是日本的首都也是最大的城市", 100, 14) == ["东京都是日本的", "首都也是最大的", "城市"]


def test_the_page_draws_the_map_escaped_with_an_outline(parse_html):
    source = {"conceptmap.md": "# <b>Tags</b>\n- a & b\n  - <script>x</script>"}
    html = whole(kinds.render("conceptmap", source))
    page = parse_html(html)
    assert page.self_contained() and "<script>x</script>" not in html and "&lt;script&gt;" in html
    assert page.count("g", **{"class": "cm-n"}) == 3 and page.count("path", **{"class": "cm-e"}) == 2
    assert 'class="cm-outline"' in html and 'id="cm-data"' in html and '"carlegid-texts"' in html
    assert 'data-mode="tree"' in html                                     # two branches: the tree
    assert "This map has no branches yet." in kinds.render("conceptmap", {"conceptmap.md": "# Alone"})["index.html"].decode()


def test_validate_blank_and_exports(monkeypatch):
    assert "needs conceptmap.md" in conceptmap.validate({})[0]
    assert conceptmap.validate({"conceptmap.md": "   "}) == []
    assert "no topic" in conceptmap.validate({"conceptmap.md": "<!-- nothing -->\n\n"})[0]
    blank = conceptmap.blank("Ideas")
    assert kinds.render("conceptmap", blank)["index.html"]
    svg = kinds.export("conceptmap", "svg", {"conceptmap.md": MAP}, "Energy")
    text = svg.content.decode()
    assert svg.ok and svg.filename == "Energy.svg" and text.startswith("<svg xmlns") and "var(" not in text
    assert text.count("<rect") == 10 and "Floating" in text                # the background and the nine ideas
    seen = {}
    monkeypatch.setattr("engine.assistant.artifacts.kinds.svg.rasterize",
                        lambda safe, name: seen.update(svg=safe, name=name) or kinds.ExportResult(True, name))
    assert kinds.export("conceptmap", "png", {"conceptmap.md": MAP}, "Energy").ok and seen["name"] == "Energy.png"
    assert kinds.export("conceptmap", "md", {"conceptmap.md": MAP}).content.decode() == to_markdown(parse(MAP))
    assert json.loads(kinds.export("conceptmap", "json", {"conceptmap.md": MAP}).content)["layout"] == "tree"


def test_an_idea_keeps_its_colour_through_the_source_the_page_and_the_svg():
    data = parse("# T\n- A {colour: red}\n  - a1\n  - a2 {color: 2}\n- B\n- D {colour: nope}\n## C {colore: verde}\n- c1")
    assert [child.get("colour") for child in data["root"]["children"]] == [8, None, None, 6]
    assert data["root"]["children"][2]["text"] == "D"                    # an unknown colour is dropped
    written = to_markdown(data)
    assert "- A {colour: red}" in written and "  - a2 {colour: orange}" in written and parse(written) == data
    assert tints(data["root"]) == {"0.0": 7, "0.0.0": 7, "0.0.1": 1, "0.1": 1, "0.2": 2, "0.3": 5, "0.3.0": 5}
    assert parse("- Centre {colour: red}\n  - x")["root"] == {"text": "Centre", "children": [{"text": "x", "children": []}]}
    assert normalize({"topic": "T", "branches": [{"text": "A", "color": "red"}]})["root"]["children"][0]["colour"] == 8
    svg = kinds.export("conceptmap", "svg", {"conceptmap.md": "# T\n- A {colour: red}\n  - a1\n- B"}, "T").content.decode()
    assert svg.count('stroke="#e34948"') >= 3                              # A, a1 and the edges to them: red
    html = kinds.render("conceptmap", {"conceptmap.md": "# T\n- A {colour: red}"})["index.html"].decode()
    assert 'class="cm-n cm-b8 cm-d1"' in html
    assert '<script type="text/plain" id="cm-edit-code" data-code="_vendor/carlegid-conceptmap-edit.' in html  # loaded
    exported = kinds.export("conceptmap", "html", {"conceptmap.md": "# T"}).content.decode()       # by its owner only
    assert '<script type="text/plain" id="cm-edit-code">' in exported                # an export: the editor as text


PARITY = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(process.argv[1], "conceptmap_layout.js"), "utf8"), context);
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
console.log(JSON.stringify(cases.map((c) => context.CarlEgidMapLayout.layout(c.root, c.mode, c.folded))));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_lays_the_map_out_as_python_does():
    cases = [{"root": parse(MAP)["root"], "mode": mode, "folded": folded}
             for mode in ("radial", "tree") for folded in ({}, {"0.1": True})]
    cases += [{"root": _tree(12, 4), "mode": "radial", "folded": {}},
              {"root": {"text": "地図", "children": [{"text": "東京都是日本的首都也是最大的城市", "children": []}]},
               "mode": "tree", "folded": {}}]
    done = subprocess.run(["node", "-e", PARITY, str(ASSETS)], input=json.dumps(cases), capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    for case, js in zip(cases, json.loads(done.stdout)):
        py = layout(case["root"], case["mode"], set(case["folded"]))
        assert js["box"] == py["box"] and [edge["d"] for edge in js["edges"]] == [edge["d"] for edge in py["edges"]]
        for a, b in zip(js["nodes"], py["nodes"]):
            assert {key: a[key] for key in ("id", "x", "y", "w", "h", "lines", "hidden")} == \
                   {key: b[key] for key in ("id", "x", "y", "w", "h", "lines", "hidden")}
