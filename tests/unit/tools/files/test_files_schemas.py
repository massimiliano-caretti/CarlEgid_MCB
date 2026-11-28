"""
The schemas of the file and desktop tools against the calls real models make (strict argument validation,
engine/tools/framework/arguments.py): the shapes run() handles pass, the ones it cannot use are refused with the
expected shape; the operation catalogues refuse a call that misses its operation's argument; the annotations state
the facts the code has (restore points for the editors, no network for the local readers).
"""

from __future__ import annotations

import json

import pytest

from engine.formats.sqlite import writer
from engine.tools.desktop.control import KeyboardKeyTool, MouseClickTool
from engine.tools.desktop.volume import SystemVolumeTool
from engine.tools.files.canvas import CanvasDocumentTool
from engine.tools.files.documents import CreateSpreadsheetTool
from engine.tools.files.edit import EditFileTool, MultiEditTool
from engine.tools.files.files import ListDirectoryTool, ReadFileTool, WriteFileTool
from engine.tools.files.notebook import EditNotebookTool
from engine.tools.files.patch import ApplyPatchTool
from engine.tools.files.search import FindFilesTool
from engine.tools.files.show_data import ShowDataTool
from engine.tools.files.sqlite import IMPORT_MODES, OPERATION_KINDS, EditSqliteTool, QuerySqliteTool
from engine.tools.framework.arguments import tool_argument_check

EDIT = {"old_text": "a = 1\n", "new_text": "a = 2\n"}


def violations(tool, arguments: dict) -> list[str]:
    return tool_argument_check(tool, arguments, True).violations


def test_multi_edit_accepts_the_shapes_the_argument_check_turns_into_edits():
    tool = MultiEditTool()
    assert not violations(tool, {"path": "a.py", "edits": [EDIT, {**EDIT, "replace_all": True}]})
    # the whole list written as a JSON string, and one item written as a JSON object string
    check = tool_argument_check(tool, {"path": "a.py", "edits": json.dumps([EDIT])}, True)
    assert not check.violations and check.arguments["edits"] == [EDIT]
    check = tool_argument_check(tool, {"path": "a.py", "edits": [json.dumps(EDIT)]}, True)
    assert not check.violations and check.arguments["edits"] == [EDIT]


def test_multi_edit_refuses_a_bare_string_edit_that_run_would_read_as_empty():
    found = violations(MultiEditTool(), {"path": "a.py", "edits": ["replace a = 1 with a = 2"]})
    assert found and "edits[0]" in found[0] and "old_text" in found[0]


def test_edit_file_real_calls_still_pass_and_replace_all_is_optional():
    tool = EditFileTool()
    assert not violations(tool, {"path": "a.py", "old_text": "x", "new_text": "y"})
    assert not violations(tool, {"path": "a.py", "old_text": "x", "new_text": "", "replace_all": "true"})
    assert violations(tool, {"path": "a.py", "new_text": "y"})                 # no line-range variant: old_text needed
    tool.set_line_ranges(True)
    assert not violations(tool, {"path": "a.py", "new_text": "y", "start_line": 3, "end_line": 4})


def test_paths_and_patterns_the_tools_default_are_optional():
    assert not violations(ListDirectoryTool(), {})
    assert not violations(FindFilesTool(), {})
    assert not violations(ReadFileTool(), {"path": "a.py", "start_line": "10", "max_lines": "50"})


def test_operation_catalogues_require_each_operations_argument():
    canvas = CanvasDocumentTool()
    assert violations(canvas, {"action": "create"})
    assert not violations(canvas, {"action": "create", "content": "# Letter", "title": "Letter"})
    assert violations(canvas, {"action": "edit", "document_id": "d1"})
    assert not violations(canvas, {"action": "edit", "document_id": "d1", "old_text": "a"})
    notebook = EditNotebookTool()
    assert violations(notebook, {"path": "n.ipynb", "action": "insert"})
    assert not violations(notebook, {"path": "n.ipynb", "action": "read"})
    assert not violations(notebook, {"path": "n.ipynb", "action": "delete", "cells": [2, 3]})
    show = ShowDataTool()
    assert violations(show, {"kind": "table"})
    assert not violations(show, {"kind": "table", "path": "data.csv", "title": "Data"})
    assert not violations(show, {"kind": "chart", "labels": ["a", "b"], "series": [{"name": "s", "values": [1, None]}]})
    volume = SystemVolumeTool()
    assert not violations(volume, {"action": "up"})
    assert not violations(volume, {"action": "set", "value": 40})              # a number becomes the text "40"
    assert violations(volume, {"action": "set"})


def test_sqlite_schemas_follow_the_writer_and_the_reader():
    assert OPERATION_KINDS == writer.OPERATIONS and IMPORT_MODES == writer.IMPORT_MODES
    query = QuerySqliteTool()
    assert not violations(query, {"path": "a.db", "sql": "SELECT * FROM t WHERE id = ?", "params": [3]})
    assert not violations(query, {"path": "a.db", "sql": "SELECT * FROM t WHERE id = :id", "params": {"id": 3}})
    edit = EditSqliteTool()
    assert not violations(edit, {"operations": [{"op": "sql", "sql": "CREATE TABLE t (a)"},
                                                {"op": "import_csv", "path": "d.csv", "table": "t", "mode": "Append"}]})
    assert violations(edit, {"operations": [{"op": "drop_everything"}]})


def test_spreadsheet_sheets_have_a_shape():
    sheet = {"name": "Data", "rows": [["Month", "Total"], ["Jan", 120]], "formulas": {"B3": "=SUM(B2:B2)"},
             "chart": {"type": "bar", "title": "Totals", "data_col": 2}}
    assert not violations(CreateSpreadsheetTool(), {"sheets": [sheet]})
    assert not violations(CreateSpreadsheetTool(), {"sheets": json.dumps([sheet])})


@pytest.mark.parametrize("tool", [EditFileTool(), MultiEditTool(), WriteFileTool(), ApplyPatchTool()])
def test_editors_declare_reversible_local_writes(tool):
    hints = tool.definition().annotations
    assert hints.read_only_hint is False and hints.destructive_hint is False and hints.open_world_hint is False


@pytest.mark.parametrize("tool", [MouseClickTool(), KeyboardKeyTool()])
def test_desktop_input_tools_are_declared_destructive(tool):
    hints = tool.definition().annotations
    assert hints.destructive_hint is True and hints.idempotent_hint is False
