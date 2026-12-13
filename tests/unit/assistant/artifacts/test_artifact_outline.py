"""Large artifacts read in sections (engine/assistant/artifacts/outline.py, docs/ARTIFACTS.md §6)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import outline
from engine.assistant.artifacts.store import ArtifactStore, file_changes
from engine.storage.database import Database
from engine.tools.artifacts.artifact_read import ArtifactReadTool
from tests.unit.tools.artifacts.test_artifact_tools import run

PAGE = """<!doctype html>
<html>
<head>
<title>Shop</title>
<style>
body { margin: 0 }
</style>
</head>
<body>
<header id="top"><h1>Hello</h1></header>
<main>
<section id="pricing">
<h2>Pricing</h2>
<p>Ten euro</p>
</section>
<section class="faq">
<h2>FAQ</h2>
</section>
</main>
<script>
let a = 1;
</script>
</body>
</html>
"""


def _titles(path, text):
    return [(section.title, section.level, section.start, section.end) for section in outline.sections(path, text)]


def test_a_page_its_elements_nested_in_their_parent():
    found = _titles("index.html", PAGE)
    assert ("<style>", 1, 5, 7) in found and ("<script>", 1, 20, 22) in found
    main = next(row for row in found if row[0].startswith("<main>"))
    pricing = next(row for row in found if row[0].startswith("<section #pricing>"))
    assert main[2:] == (11, 19) and pricing[1] == 2 and pricing[2:] == (12, 15)     # inside <main>, to </section>
    label, body = outline.read_part("index.html", PAGE, "pricing")                    # the deepest title wins
    assert label.startswith("§") and body.startswith('<section id="pricing">') and body.endswith("</section>")
    assert outline.read_part("index.html", PAGE, "11-12")[1] == '<main>\n<section id="pricing">'
    listing = outline.outline_text("index.html", PAGE)
    assert listing.startswith("index.html: 25 lines") and "  §" in listing and "· lines 12-15 ·" in listing


def test_markdown_headings_hold_their_sub_headings_and_skip_code_fences():
    text = "intro\n\n# Title\ntext\n```\n# not a heading\n```\n## Sub\nmore\n"
    found = _titles("index.md", text)
    assert found == [("(top)", 1, 1, 2), ("# Title", 1, 3, 10), ("## Sub", 2, 8, 10)]
    assert outline.read_part("index.md", text, "§3") == ("§3 ## Sub, lines 8-10 of 10", "## Sub\nmore\n")


def test_code_by_its_functions_and_classes():
    python = "import os\n\n\n@cache\ndef one():\n    return 1\n\n\nclass Two:\n    pass\n"
    titles = [row[0] for row in _titles("main.py", python)]
    assert any("one" in title for title in titles) and any("Two" in title for title in titles)
    body = outline.read_part("main.py", python, "one")[1]
    assert body.startswith("@cache\ndef one():")                         # its decorator included
    script = "const a = 1;\n\nexport function draw(x) {\n  return x;\n}\n\nclass Box {}\n"
    assert any("draw" in row[0] for row in _titles("app.js", script))


def test_a_long_file_in_blocks_a_range_and_the_cut():
    text = "\n".join(f"line {number} " + "x" * 100 for number in range(1, 1001))
    found = outline.sections("notes.txt", text)
    assert all(section.chars <= outline.SPLIT_CHARS + 200 for section in found) and found[-1].end == 1000
    assert [section.start for section in found] == sorted(section.start for section in found)
    label, body = outline.read_part("notes.txt", text, "300-310")
    assert body.splitlines()[0].startswith("line 300 ") and len(body.splitlines()) == 11
    label, body = outline.read_part("notes.txt", text, "1-1000")              # too long: cut, the next range named
    assert len(body) <= outline.MAX_PART_CHARS and "read part='" in label
    minified = "x" * 50_000                                                   # one very long line
    assert len(outline.read_part("app.min.js", minified, "1-1")[1]) == outline.MAX_PART_CHARS


def test_json_keys_and_unknown_parts():
    data = json.dumps({"users": [1, 2], "settings": {"dark": True}})
    assert "keys: users" in outline.outline_text("data.json", data)
    assert outline.read_part("data.json", data, "settings")[1] == '{\n "dark": true\n}'
    with pytest.raises(ValueError, match="read part='outline'"):
        outline.read_part("index.html", PAGE, "nowhere")
    with pytest.raises(ValueError, match="no line 900"):
        outline.read_part("index.html", PAGE, "900-910")
    assert outline.read_part("index.html", PAGE, "outline")[0] == "outline"


def test_large_view_only_above_the_note_limit():
    assert outline.large_view("index.html", PAGE) is None
    big = "# A\n" + "words " * 2000
    assert outline.large_view("index.md", big).startswith("index.md: 2 lines")


@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def test_artifact_read_gives_the_outline_of_a_large_file_and_reads_a_part(svc):
    sections = "\n".join(f"<section id=\"s{number}\">\n<h2>Part {number}</h2>\n<p>{'text ' * 400}</p>\n</section>"
                         for number in range(1, 21))
    page = f"<!doctype html>\n<html>\n<body>\n{sections}\n</body>\n</html>\n"
    record = svc.artifacts.create("u1", "Long", file_changes([{"path": "index.html", "content": page}]), "page")
    whole = run(ArtifactReadTool(), svc, {"artifact_id": record["id"]})
    assert whole.ok and "--- outline (the file is large" in whole.output and "<section #s20> Part 20" in whole.output
    assert len(whole.output) < 25_000                                      # the outline and the file's beginning
    part = run(ArtifactReadTool(), svc, {"artifact_id": record["id"], "part": "s7"})
    assert part.ok and '<section id="s7">' in part.output and '<section id="s8">' not in part.output
    lines = run(ArtifactReadTool(), svc, {"artifact_id": record["id"], "part": "4-5"})
    assert lines.ok and "lines 4-5 of" in lines.output
    wrong = run(ArtifactReadTool(), svc, {"artifact_id": record["id"], "part": "§999"})
    assert not wrong.ok and "no section" in wrong.output
    small = svc.artifacts.create("u1", "Small", file_changes([{"path": "index.html", "content": PAGE}]), "page")
    plain = run(ArtifactReadTool(), svc, {"artifact_id": small["id"]})
    assert "--- index.html ---" in plain.output and "outline" not in plain.output
