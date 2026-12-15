"""
A CodiCEBook's cells as an agent reads and changes them (runtime/notebook_cells.py): every change keeps every other
byte of the file, in each of Jupyter's layouts (indent 1, two spaces, a tab, one line); a changed code cell loses the
outputs and the run mark that described other code; the outputs say where they come from.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.runtime import notebook_cells as cells
from engine.formats import ipynb

MARK = {"kernel": "machine", "session": "s1", "run": "r9", "written_by": "page", "finished_at": "2026-12-15T10:00:00+01:00"}


def _data() -> dict:
    data = json.loads(ipynb.blank("python"))
    data["cells"] = [
        {"cell_type": "code", "id": "a", "metadata": {"codicebook": MARK}, "execution_count": 4, "source": ["x = 1"],
         "outputs": [{"output_type": "execute_result", "execution_count": 4, "metadata": {},
                      "data": {"text/plain": ["1"], "image/png": "iVBOR"}}]},
        {"cell_type": "markdown", "id": "b", "metadata": {}, "source": ["text"]},
        {"cell_type": "code", "id": "c", "metadata": {}, "execution_count": None, "outputs": [], "source": ["y = x"]},
    ]
    return data


@pytest.mark.parametrize("indent", [1, 2, "\t", None])
def test_every_change_keeps_the_other_cells_byte_for_byte_in_each_layout(indent):
    data = _data()
    text = json.dumps(data, indent=indent, sort_keys=True, ensure_ascii=False) + "\n"
    before = ipynb.split(text)
    edited, _ = cells.change(text, "edit", cell=3, source="y = x + 1")
    after = ipynb.split(edited)
    assert after.cells[:2] == before.cells[:2] and after.head == before.head and after.tail == before.tail
    assert ipynb.parse(edited).layout.indent == ipynb.parse(text).layout.indent
    inserted, said = cells.change(edited, "insert", cell=1, source="# note", cell_type="markdown")
    assert said.startswith("cell 2 inserted (markdown")
    grown = ipynb.split(inserted)
    assert len(grown.cells) == 4 and grown.cells[0] == after.cells[0] and grown.cells[2:] == after.cells[1:]
    assert len(set(grown.separators)) == 1                              # the new gap like the others
    removed, _ = cells.change(inserted, "delete", cell=2)
    assert removed == edited                                             # insert then delete: the same file


def test_an_edited_code_cell_loses_its_outputs_count_and_run_mark():
    text = ipynb.dumps(_data())
    edited, said = cells.change(text, "edit", cell_id="a", source="x = 2")
    cell = ipynb.parse(edited).data["cells"][0]
    assert said == "cell 1 edited (code)"
    assert cell["outputs"] == [] and cell["execution_count"] is None and "codicebook" not in cell["metadata"]
    same, said = cells.change(text, "edit", cell=2, source="text")
    assert same == text and "unchanged" in said
    to_text, _ = cells.change(text, "edit", cell=1, source="now prose", cell_type="markdown")
    prose = ipynb.parse(to_text).data["cells"][0]
    assert prose["cell_type"] == "markdown" and "outputs" not in prose and "execution_count" not in prose


def test_describe_tells_where_the_outputs_come_from_and_code_cells_skips_the_text():
    data = _data()
    data["cells"][2]["outputs"] = [{"output_type": "stream", "name": "stdout", "text": ["z" * 1300]}]
    shown = cells.describe(ipynb.dumps(data))
    assert "ran on this machine at 2026-12-15T10:00:00+01:00 (session s1, run r9), written in by the page" in shown
    assert "> 1 [image/png]" in shown and "a computed value is not a measurement" in shown
    assert "stored in the file: CarlEgid has not run or checked them" in shown and "100 more characters" in shown
    assert cells.code_cells(ipynb.dumps(data)) == [(1, "a", "x = 1"), (3, "c", "y = x")]
    with pytest.raises(cells.CellError):
        cells.describe(ipynb.dumps(data), first=9)


def test_a_notebook_without_cells_gets_its_first_one_and_ids_follow_the_format():
    data = json.loads(ipynb.blank("python"))
    data["cells"] = []
    first, said = cells.change(ipynb.dumps(data), "insert", source="a = 1")
    second, _ = cells.change(first, "insert", source="b = 2")
    parsed = ipynb.parse(second).data["cells"]
    assert [ipynb.source_text(cell) for cell in parsed] == ["a = 1", "b = 2"] and all(cell.get("id") for cell in parsed)
    with pytest.raises(cells.CellError, match="empty the notebook"):
        cells.change(first, "delete", cell=1)
    with pytest.raises(cells.CellError, match="syntax error"):
        cells.change(first, "insert", source="def (")
    assert cells.change(first, "insert", source="%matplotlib inline\n!ls")[1].startswith("cell 2 inserted")
