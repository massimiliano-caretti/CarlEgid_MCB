"""engine/formats/ipynb.py: a notebook written by Jupyter (tests/fixtures/notebooks/growth.ipynb, made by nbformat
itself) read and written back byte for byte, its cells' exact text, the readable refusals, the blank notebooks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.formats import ipynb

GROWTH = Path(__file__).resolve().parents[2] / "fixtures" / "notebooks" / "growth.ipynb"


def text() -> str:
    return GROWTH.read_text(encoding="utf-8")


def test_a_jupyter_notebook_round_trips_to_the_same_bytes():
    original = text()
    notebook = ipynb.parse(original)
    assert notebook.layout == ipynb.Layout(indent=1, sort_keys=True, final_newline=True)
    assert ipynb.dumps(notebook.data, notebook.layout) == original
    assert ipynb.dumps(notebook.data, notebook.layout).encode("utf-8") == GROWTH.read_bytes()


def test_other_layouts_are_kept():
    data = json.loads(text())
    for indent, keys in ((2, False), ("\t", False), (4, True)):
        shaped = dict(reversed(list(data.items()))) if not keys else data
        written = json.dumps(shaped, indent=indent, ensure_ascii=False, sort_keys=keys)
        notebook = ipynb.parse(written)
        assert notebook.layout.indent == indent and not notebook.layout.final_newline
        assert ipynb.dumps(notebook.data, notebook.layout) == written
        assert ipynb.split(written).join() == written


def test_split_gives_each_cell_exact_text():
    original = text()
    pieces = ipynb.split(original)
    data = json.loads(original)
    assert len(pieces.cells) == len(data["cells"]) == 8
    assert [json.loads(cell) for cell in pieces.cells] == data["cells"]
    assert pieces.join() == original
    assert pieces.head.endswith('"cells": [') and pieces.tail.startswith("]")
    assert set(pieces.separators) == {",\n  "} and pieces.opening == "\n  " and pieces.closing == "\n "
    # an edited cell in place: everything else unchanged, the float of cell 5's metadata included
    edited = list(pieces.cells)
    edited[1] = edited[1].replace("print('days:', len(counts))", "print(len(counts))")
    joined = pieces.join(edited)
    assert '"scale": 1.0' in joined and json.loads(joined)["cells"][1]["source"][-1] == "print(len(counts))"
    assert pieces.join([]) == pieces.head + pieces.tail and json.loads(pieces.join([]))["cells"] == []


def test_an_empty_cells_list_takes_the_file_indent():
    empty = ipynb.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
    pieces = ipynb.split(empty)
    assert pieces.cells == () and pieces.join() == empty
    one = pieces.join(['{\n   "cell_type": "raw",\n   "metadata": {},\n   "source": []\n  }'])
    assert json.loads(one)["cells"][0]["cell_type"] == "raw"
    assert one.startswith('{\n "cells": [\n  {\n   "cell_type"') and '\n  }\n ],\n "metadata"' in one


@pytest.mark.parametrize("bad, reason", [
    ("", "empty"),
    ("{not json", "not valid JSON (line 1"),
    ("[]", "no top-level object"),
    ('{"cells": []}', "not a Jupyter notebook"),
    ('{"cells": [], "nbformat": 3, "metadata": {}}', "nbformat 3: open and save it once in Jupyter"),
    ('{"cells": [{"cell_type": "picture", "source": ""}], "nbformat": 4, "metadata": {}}', "cell 1: unknown cell type"),
    ('{"cells": [{"cell_type": "code", "source": 3}], "nbformat": 4, "metadata": {}}', "cell 1: 'source' is not text"),
    ('{"cells": [{"cell_type": "code", "source": "", "outputs": {}}], "nbformat": 4}', "'outputs' is not a list"),
])
def test_a_malformed_notebook_is_refused_with_a_readable_reason(bad, reason):
    with pytest.raises(ipynb.NotebookError, match=reason.replace("(", r"\(").replace("'", "'")):
        ipynb.parse(bad)
    assert ipynb.problems(bad) and reason in ipynb.problems(bad)[0]


def test_at_most_three_reasons():
    cells = [{"cell_type": "x", "source": ""}] * 9
    problems = ipynb.problems(json.dumps({"cells": cells, "nbformat": 4, "metadata": {}}))
    assert problems[0].count("unknown cell type") == 3


@pytest.mark.parametrize("language, name, extension", [("python", "python3", ".py"), ("julia", "julia", ".jl"),
                                                        ("r", "ir", ".r"), ("cobol", "python3", ".py")])
def test_blank_notebooks_are_valid_jupyter_notebooks(language, name, extension):
    written = ipynb.blank(language)
    notebook = ipynb.parse(written)
    assert notebook.data["metadata"]["kernelspec"]["name"] == name
    assert notebook.data["metadata"]["language_info"]["file_extension"] == extension
    assert notebook.data["cells"][0]["cell_type"] == "code" and len(notebook.data["cells"][0]["id"]) == 8
    assert ipynb.dumps(notebook.data, notebook.layout) == written and ipynb.split(written).join() == written
    assert "id" not in ipynb.parse(ipynb.blank(language, minor=4)).data["cells"][0]


def test_kernel_and_sources():
    data = json.loads(text())
    assert ipynb.kernel(data) == ipynb.Kernel("python3", "Python 3 (ipykernel)", "python")
    assert ipynb.kernel({"metadata": {}}) == ipynb.Kernel("", "python", "python")
    assert ipynb.language_key({"metadata": {"kernelspec": {"language": "R"}}}) == "r"
    assert ipynb.source_text(data["cells"][1]).startswith("%matplotlib inline\nimport math")
    assert ipynb.source_lines("a\nb\n") == ["a\n", "b\n"] and ipynb.source_lines("a\nb") == ["a\n", "b"]
