"""
The results the engine writes into a CodiCEBook (engine/assistant/artifacts/runtime/kernel_results.py apply_runs):
only the cells that ran are written again, in the file's own layout, exactly as the page writes them
(notebook_model.js); a run already in its cell is never written twice; a cell whose code changed, or that is gone, gets
nothing; an aborted run is only forgotten; the mark says the engine wrote it and when the run ended.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
import shutil

import pytest

from engine.assistant.artifacts.runtime.kernel_results import apply_runs
from engine.formats import ipynb
from engine.tools.code.notebook_kernel import Run, code_hash

GROWTH = Path(__file__).resolve().parents[4] / "fixtures" / "notebooks" / "growth.ipynb"
MODEL = Path(__file__).resolve().parents[5] / "engine" / "assistant" / "artifacts" / "kinds" / "assets" / "notebook_model.js"


def _run(run_id: str, cell: str, code: str, status: str = "ok", count: int | None = 7) -> Run:
    run = Run(run_id, cell, code_hash(code), status=status, count=count, total=3, finished_at=time.time())
    run.outputs = [{"output_type": "stream", "name": "stdout", "text": "a\nb\n"},
                   {"output_type": "execute_result", "data": {"text/plain": "42"}, "metadata": {}, "execution_count": count,
                    "transient": {"display_id": "x"}}]
    return run


def _code(text: str, index: int) -> str:
    return ipynb.source_text(ipynb.parse(text).data["cells"][index])


def test_only_the_cell_that_ran_is_written_and_never_twice():
    text = GROWTH.read_text("utf-8")
    run = _run("r1", "c0000002", _code(text, 2))
    written, handled, ended = apply_runs(text, [run], "s1")
    assert handled == ["r1"] and ended == run.finished_at
    before, after = ipynb.split(text), ipynb.split(written)
    assert [at for at in range(len(before.cells)) if before.cells[at] != after.cells[at]] == [2]
    assert (after.head, after.tail, after.separators) == (before.head, before.tail, before.separators)
    cell = json.loads(after.cells[2])
    assert cell["outputs"][0]["text"] == ["a\n", "b\n"] and "transient" not in cell["outputs"][1]
    assert cell["execution_count"] == 7
    mark = cell["metadata"]["codicebook"]
    assert mark["written_by"] == "engine" and mark["run"] == "r1" and mark["session"] == "s1"
    assert mark["finished_at"].startswith(time.strftime("%Y-"))
    assert ipynb.parse(written).data["cells"][2]["source"] == ipynb.parse(text).data["cells"][2]["source"]
    again, handled, _ = apply_runs(written, [run], "s1")
    assert again == written and handled == ["r1"]                         # already there: handled, not rewritten


def test_a_changed_or_missing_cell_gets_nothing_and_an_aborted_run_is_only_forgotten():
    text = GROWTH.read_text("utf-8")
    changed = _run("r1", "c0000002", "rate = 1")                          # the code that ran is no longer there
    gone = _run("r2", "c9999999", "print('gone')")
    aborted = _run("r3", "c0000003", _code(text, 3), status="aborted")
    written, handled, _ = apply_runs(text, [changed, gone, aborted], "s1")
    assert written == text and handled == ["r1", "r2", "r3"]
    dead = _run("r4", "cell-3", _code(text, 2), status="dead")            # by its place when the file has no ids
    written, _, _ = apply_runs(text, [dead], "s1")
    assert json.loads(ipynb.split(written).cells[2])["execution_count"] is None


def test_the_engine_writes_a_cell_as_the_page_would():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not on this computer")
    text = GROWTH.read_text("utf-8")
    run = _run("r1", "c0000002", _code(text, 2))
    written, _, _ = apply_runs(text, [run], "s1")
    cell = json.loads(ipynb.split(written).cells[2])
    script = (f"require({json.dumps(str(MODEL))});"
              "const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0, 'utf8'));"
              "const model = globalThis.CodiCEBookModel.load(input.payload);"
              "model.setOutputs(2, input.outputs, input.count, input.mark);"
              "process.stdout.write(model.serialize());")
    pieces = ipynb.split(text)
    payload = {"head": pieces.head, "cells": list(pieces.cells), "separators": list(pieces.separators),
               "opening": pieces.opening, "closing": pieces.closing, "tail": pieces.tail,
               "indent": ipynb.layout_of(text).indent, "minor": 5}
    page = subprocess.run([node, "-e", script], input=json.dumps({"payload": payload, "outputs": run.outputs,
                                                                  "count": 7, "mark": cell["metadata"]["codicebook"]}),
                          capture_output=True, text=True, timeout=60, check=True).stdout
    assert page == written                                                # the same bytes as the page's save
