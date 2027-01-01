"""The notebook kind (CodiCEBook): a Jupyter notebook kept as notebook.ipynb, the page carrying its cells' exact text,
the refusals, the blank and the exports."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import notebook, vendored
from engine.assistant.artifacts.kinds.page_text import span
from engine.formats import ipynb

GROWTH = Path(__file__).resolve().parents[4] / "fixtures" / "notebooks" / "growth.ipynb"


def source() -> dict:
    return {"notebook.ipynb": GROWTH.read_text(encoding="utf-8")}


def island(html: str) -> dict:
    found = re.search(r'<script type="application/json" id="nb-data">(.*?)</script>', html, re.S)
    return json.loads(found.group(1))


def test_the_page_carries_the_cells_exact_text():
    files = kinds.render("notebook", source(), "Growth")
    assert files["notebook.ipynb"] == GROWTH.read_bytes()              # the file itself, untouched
    html = files["index.html"].decode("utf-8")
    data = island(html)
    pieces = ipynb.Pieces(data["head"], tuple(data["cells"]), tuple(data["separators"]), data["opening"],
                          data["closing"], data["tail"])
    assert pieces.join() == GROWTH.read_text(encoding="utf-8")
    assert data["kernel"] == {"name": "python3", "display_name": "Python 3 (ipykernel)", "language": "python"}
    assert data["language"] == "python" and data["indent"] == 1 and data["newline"] is True and data["minor"] == 5
    assert "<title>Growth</title>" in html and "Python 3 (ipykernel)" in html
    assert "</script><script>" not in data["cells"][3]                 # the island is escaped (json_island)
    assert "<noscript>" in html and "print(&#x27;days:&#x27;, len(counts))" in html


def test_a_malformed_or_missing_notebook_is_refused_with_its_reason():
    assert kinds.KINDS["notebook"].validate({}) == ["a CodiCEBook needs notebook.ipynb (a Jupyter notebook, nbformat 4)"]
    problems = kinds.KINDS["notebook"].validate({"notebook.ipynb": '{"cells": [], "nbformat": 3, "metadata": {}}'})
    assert problems == ["notebook.ipynb: nbformat 3: open and save it once in Jupyter to convert it to version 4"]
    assert "not valid JSON" in kinds.KINDS["notebook"].validate({"notebook.ipynb": "{"})[0]


def test_the_size_limit_is_said(monkeypatch):
    monkeypatch.setattr(notebook, "MAX_NOTEBOOK_BYTES", 1000)
    assert "at most 0 MB for now" in notebook.validate(source())[0] and "MB: a CodiCEBook holds" in notebook.validate(source())[0]


def test_blank_is_an_empty_python_notebook_and_declares_comments_storage_viewer_kernel():
    made = kinds.blank("notebook", "Analysis")
    data = ipynb.parse(made["notebook.ipynb"]).data
    assert data["metadata"]["kernelspec"]["name"] == "python3" and len(data["cells"]) == 1
    assert kinds.declared("notebook", None) == {"comments": True, "storage": True, "viewer": True, "kernel": True}
    assert kinds.render("notebook", made, "Analysis")["index.html"]


def test_exports():
    ipynb_file = kinds.export("notebook", "ipynb", source(), "Growth")
    assert ipynb_file.ok and ipynb_file.filename == "Growth.ipynb" and ipynb_file.content == GROWTH.read_bytes()
    script = kinds.export("notebook", "script", source(), "Growth")
    assert script.ok and script.filename == "Growth.py"
    text = script.content.decode("utf-8")
    assert text.startswith("# %% [markdown]\n# # Growth of a culture\n#\n# A short analysis")
    assert "# %%\n# %matplotlib inline\nimport math" in text and "# %% [raw]\n# raw text" in text
    compile(text, "Growth.py", "exec")                                          # the script parses
    page = kinds.export("notebook", "html", source(), "Growth")
    assert page.ok and page.filename == "Growth.html" and b"nb-data" in page.content
    julia = json.loads(ipynb.blank("julia"))
    assert notebook.script_text(json.dumps(julia))[0] == "jl"


def _notebook(language: str, cells: list[str]) -> str:
    data = json.loads(ipynb.blank(language))
    data["cells"] = [{"cell_type": "code", "metadata": {}, "source": text, "outputs": [], "execution_count": None}
                     for text in cells]
    return json.dumps(data)


def test_the_script_comments_magics_out_so_it_parses():
    cells = ["%matplotlib inline\nimport math\nx = 10 % 3", "!ls -la\nfiles = !ls\nmath.sqrt?",
             "%%time\ntotal = sum(range(10))\n%load_ext autoreload", "%%bash\necho hi\nfor f in *; do echo $f; done",
             "%%timeit -n 3\nx != 4", "  %pip install numpy"]
    extension, text = notebook.script_text(_notebook("python", cells))
    assert extension == "py"
    compile(text, "notebook.py", "exec")
    assert "# %matplotlib inline\nimport math\nx = 10 % 3" in text
    assert "# !ls -la\n# files = !ls\n# math.sqrt?" in text
    assert "# %%time\ntotal = sum(range(10))\n# %load_ext autoreload" in text
    assert "# %%bash\n# echo hi\n# for f in *; do echo $f; done" in text and "# %%timeit -n 3\nx != 4" in text
    assert "#   %pip install numpy" in text
    _, julia = notebook.script_text(_notebook("julia", ["]add Plots", "?sum", "x = 1 # ok"]))
    assert "# %%\n# ]add Plots" in julia and "# %%\n# ?sum" in julia and "# %%\nx = 1 # ok" in julia
    _, r = notebook.script_text(_notebook("r", ["x <- 5 %% 3"]))
    assert "# %%\nx <- 5 %% 3" in r                                             # R's own %% is kept


def test_the_page_says_it_runs_nothing_and_that_outputs_are_as_stored():
    files = kinds.render("notebook", source(), "Growth")
    html = files["index.html"].decode("utf-8")
    assert span(notebook.RUNS_NOTHING) in html and span(notebook.STORED) in html and span("Not running") in html
    assert span(notebook.OUT_OF_ORDER) not in html                         # the fixture ran from top to bottom
    for name in notebook.LIBRARIES:                                    # the libraries are files of the page
        assert f'<script src="{vendored.path_of(name)}"></script>' in html and vendored.path_of(name) in files
    assert "_vendor/katex-0.16.11/fonts/KaTeX_Main-Regular.woff2" in files and "url(_vendor/katex-0.16.11/fonts/" in html
    editor = vendored.path_of(notebook.EDITOR)                         # fetched by the page, never a <script src>
    assert editor in files and f'data-editor="{editor}"' in html and f'<script src="{editor}"' not in html
    swapped = json.loads(GROWTH.read_text(encoding="utf-8"))
    swapped["cells"][1]["execution_count"], swapped["cells"][2]["execution_count"] = 9, 2
    assert span(notebook.OUT_OF_ORDER) in notebook.render_page({"notebook.ipynb": ipynb.dumps(swapped)})
    empty = notebook.render_page(kinds.blank("notebook", "Empty"))
    assert span(notebook.STORED) not in empty and span(notebook.RUNS_NOTHING) in empty
    for cell in swapped["cells"]:                  # every output from a run on the owner's machine: never "not run"
        cell.setdefault("metadata", {})["codicebook"] = {"kernel": "machine", "session": "s1"}
    ran = notebook.render_page({"notebook.ipynb": ipynb.dumps(swapped)})
    assert span(notebook.STORED) not in ran and span(notebook.OUT_OF_ORDER) in ran


def test_the_html_export_is_one_file_with_mathematics_as_mathml():
    page = kinds.export("notebook", "html", source(), "Growth").content.decode("utf-8")
    assert "<html data-standalone" in page and "_vendor/" not in page and "@font-face" not in page
    assert 'data-editor="' not in page                                # alone, a plain text box edits
    assert span(notebook.STORED) in page and "marked" in page and "DOMPurify" in page


# ----- the page's model (assets/notebook_model.js, run in node) ---------------------------------------------------

def run_model(cases: list[tuple[str, list]]) -> list[dict]:
    from engine.assistant.artifacts.kinds.base import ASSETS
    runner = Path(__file__).resolve().parents[4] / "fixtures" / "artifacts" / "notebook_runner.mjs"
    given = [{"payload": notebook.payload(text, ipynb.parse(text)), "steps": steps} for text, steps in cases]
    done = subprocess.run(["node", str(runner), str(ASSETS)], input=json.dumps(given), capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_writes_back_only_what_changed():
    original = GROWTH.read_text(encoding="utf-8")
    untouched, edited, inserted, moved, removed = run_model([
        (original, []),
        (original, [["setSource", 1, "print(len(counts))\n"]]),
        (original, [["insert", 0, "markdown", "# Intro\n\nText"]]),
        (original, [["move", 7, 0]]),
        (original, [["remove", 5]]),
    ])
    assert untouched["text"] == original and not untouched["dirty"] and not untouched["outOfOrder"]
    # the same edit made by Python's writer gives the same bytes: Jupyter's layout, the rest untouched
    data = json.loads(original)
    data["cells"][1]["source"] = ipynb.source_lines("print(len(counts))\n")
    assert edited["text"] == ipynb.dumps(data) and edited["dirty"] and '"scale": 1.0' in edited["text"]
    data = json.loads(inserted["text"])
    assert data["cells"][0]["cell_type"] == "markdown" and data["cells"][0]["source"] == ["# Intro\n", "\n", "Text"]
    assert len(inserted["ids"][0]) == 8 and inserted["ids"][1:] == [f"c{index:07d}" for index in range(8)]
    assert list(data["cells"][0]) == ["cell_type", "id", "metadata", "source"]
    assert ipynb.parse(inserted["text"]) and inserted["text"].endswith("\n}\n")
    assert json.loads(moved["text"])["cells"][0]["cell_type"] == "raw" and ipynb.parse(moved["text"])
    assert [cell["id"] for cell in json.loads(removed["text"])["cells"]] == ["c0000000", "c0000001", "c0000002",
                                                                            "c0000003", "c0000004", "c0000006",
                                                                            "c0000007"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_language_draft_and_order():
    fresh = ipynb.blank("python")
    original = GROWTH.read_text(encoding="utf-8")
    steps = [["setSource", 2, "x = 1"], ["insert", 3, "code", "y = 2"], ["remove", 0], ["setType", 0, "markdown"]]
    julia, refused, changed, restored = run_model([
        (fresh, [["setLanguage", "julia"]]),
        (original, [["setLanguage", "julia"]]),                     # it has code: the language stays
        (original, steps),
        (original, [["applyDraft", steps]]),
    ])
    data = json.loads(julia["text"])
    assert data["metadata"]["kernelspec"] == {"display_name": "Julia", "language": "julia", "name": "julia"}
    assert data["metadata"]["language_info"]["file_extension"] == ".jl" and julia["text"].endswith("}\n")
    assert ipynb.dumps(data) == julia["text"] and julia["draft"]["language"] == "julia"
    assert refused["text"] == original and not refused["dirty"]
    assert restored["text"] == restored["drafted"] and changed["draft"]["cells"][0][2] == 1
    assert json.loads(changed["text"])["cells"][0]["cell_type"] == "markdown"
    assert len(json.dumps(changed["draft"])) < 1000                  # sources only: the outputs never travel
    swapped = json.loads(original)
    swapped["cells"][1]["execution_count"], swapped["cells"][2]["execution_count"] = 9, 2
    assert run_model([(ipynb.dumps(swapped), [])])[0]["outOfOrder"]


# ----- in the store --------------------------------------------------------------------------------------------------

def test_the_store_keeps_the_notebook_byte_for_byte(tmp_path):
    from engine.assistant.artifacts.service import ArtifactService
    from engine.assistant.artifacts.store import ArtifactInvalid, ArtifactStore
    from engine.storage.database import Database

    database = Database(tmp_path / "main.db")
    try:
        service = ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
        record = service.create("u1", "Growth", [{"path": "notebook.ipynb", "content": GROWTH.read_text("utf-8")}],
                                kind="notebook")
        stored, mime = service.store.read_file(record["id"], record["current_version"], "notebook.ipynb")
        assert stored == GROWTH.read_bytes() and mime == "application/x-ipynb+json"
        assert service.files(record["id"], "u1")["source"] == "notebook.ipynb"
        again = service.publish(record["id"], "u1", [{"path": "notebook.ipynb", "content": GROWTH.read_text("utf-8")}])
        assert service.store.read_file(again["id"], again["current_version"], "notebook.ipynb")[0] == GROWTH.read_bytes()
        blank = service.create("u1", "Empty", [], kind="notebook")
        assert ipynb.parse(service.store.read_file(blank["id"], 1, "notebook.ipynb")[0].decode("utf-8"))
        assert blank["capabilities"] == {"comments": True, "storage": True, "viewer": True, "kernel": True}
        try:
            service.create("u1", "Bad", [{"path": "notebook.ipynb", "content": "{"}], kind="notebook")
            raise AssertionError("a malformed notebook was stored")
        except ArtifactInvalid as error:
            assert "not valid JSON" in str(error.message)
    finally:
        database.close()
