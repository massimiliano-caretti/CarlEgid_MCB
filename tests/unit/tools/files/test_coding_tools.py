"""
Tests of the coding tools: targeted edits, search, diagnostics,
restore points, recognition of coding requests, stable prompt.
"""

import asyncio

import pytest

from engine.coding.turn.task_detection import is_coding_request
from engine.tools.files.edit import EditError, Replacement, apply_replacement


def make_context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Replacements
# --------------------------------------------------------------------------- #

def test_exact_unique_and_ambiguous_replacement():
    assert apply_replacement("a = 1\nb = 2\n", Replacement("b = 2", "b = 3")) == "a = 1\nb = 3\n"
    with pytest.raises(EditError, match="2 times"):
        apply_replacement("x\nx\n", Replacement("x", "y"))
    assert apply_replacement("x\nx\n", Replacement("x", "y", replace_all=True)) == "y\ny\n"
    with pytest.raises(EditError, match="identical"):
        apply_replacement("x", Replacement("x", "x"))


def test_tolerant_match_fixes_indentation():
    source = "class A:\n    def f(self):\n        return 1\n"
    # agent.edit_matching tolerant: the model wrote the fragment without indentation, it is found anyway and reindented
    result = apply_replacement(source, Replacement("def f(self):\n    return 1", "def f(self):\n    return 2"),
                               tolerant=True)
    assert result == "class A:\n    def f(self):\n        return 2\n"


def test_missing_text_shows_closest_lines():
    with pytest.raises(EditError, match="Nearest lines"):           # tolerant: the scattered nearest lines
        apply_replacement("def load_data(path):\n    pass\n", Replacement("def load_item(source):", "x"), tolerant=True)
    with pytest.raises(EditError, match="Closest lines 1-1, the most similar region"):     # exact (the default)
        apply_replacement("def load_data(path):\n    pass\n", Replacement("def load_item(source):", "x"))


# --------------------------------------------------------------------------- #
# Tools on real files
# --------------------------------------------------------------------------- #

def test_edit_requires_read_and_reports_diagnostics(services, tmp_path):
    services.settings.agent.coding_compact_results = False
    from engine.tools.files.edit import EditFileTool, MultiEditTool
    from engine.tools.files.files import ReadFileTool

    project = tmp_path / "proj"
    project.mkdir()
    module = project / "m.py"
    module.write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    context = make_context(services, project_root=project)
    edit = EditFileTool()

    refused = run(edit, {"path": "m.py", "old_text": "return  1", "new_text": "return 10"}, context)
    assert not refused.ok and "read the file first" in refused.output
    assert run(ReadFileTool(), {"path": "m.py"}, context).ok
    done = run(edit, {"path": "m.py", "old_text": "return 1", "new_text": "return 10"}, context)
    assert done.ok and "+    return 10" in done.display_output and "no errors" in done.output

    broken = run(edit, {"path": "m.py", "old_text": "return 2", "new_text": "return undefined_variable"}, context)
    assert "F821" in broken.output                                  # undefined name found by the linter

    multi = run(MultiEditTool(), {"path": "m.py", "edits": [
        {"old_text": "return 10", "new_text": "return 11"}, {"old_text": "missing text", "new_text": "x"}]}, context)
    assert not multi.ok and "no change applied" in multi.output
    assert "return 10" in module.read_text()                         # all or nothing
    assert not edit.requires_confirmation({"path": "m.py"}, context)          # in the project: without asking
    assert edit.requires_confirmation({"path": "/tmp/other.py"}, context)     # outside: it asks


def test_file_changed_after_read_must_be_reread(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    target = tmp_path / "a.txt"
    target.write_text("one\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "a.txt"}, context)
    import os
    import time
    target.write_text("two\n")
    os.utime(target, (time.time() + 5, time.time() + 5))
    result = run(EditFileTool(), {"path": "a.txt", "old_text": "two", "new_text": "three"}, context)
    assert not result.ok and "read it again" in result.output


def test_search_and_find(services, tmp_path):
    from engine.tools.files.search import FindFilesTool, SearchCodeTool

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("def load_data():\n    return []\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.py").write_text("def load_data(): pass\n")
    context = make_context(services, project_root=tmp_path)

    found = run(SearchCodeTool(), {"pattern": r"def load_\w+", "glob": "*.py"}, context)
    assert "src/app.py:1:def load_data" in found.output and "node_modules" not in found.output
    files = run(SearchCodeTool(), {"pattern": "load", "mode": "files"}, context)
    assert "src/app.py" in files.output
    listing = run(FindFilesTool(), {"pattern": "**/*.py"}, context)
    assert "src/app.py" in listing.output and "node_modules" not in listing.output


def test_checkpoints_restore_changes(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool, WriteFileTool

    target = tmp_path / "x.py"
    target.write_text("A = 1\n")
    context = make_context(services, project_root=tmp_path)
    store = services.checkpoints
    first = store.begin(context.conversation_id, "first turn")
    run(ReadFileTool(), {"path": "x.py"}, context)
    run(EditFileTool(), {"path": "x.py", "old_text": "A = 1", "new_text": "A = 2"}, context)
    store.begin(context.conversation_id, "second turn")
    run(WriteFileTool(), {"path": "new.py", "content": "B = 1\n"}, context)
    assert [c["label"] for c in store.list(context.conversation_id)] == ["second turn", "first turn"]

    restored = store.restore(context.conversation_id, first)
    assert target.read_text() == "A = 1\n" and not (tmp_path / "new.py").exists()
    assert len(restored) == 2 and store.list(context.conversation_id) == []


# --------------------------------------------------------------------------- #
# Coding mode and prompt
# --------------------------------------------------------------------------- #

# Italian sample inputs on purpose (here and below): they simulate the requests of an Italian user
@pytest.mark.parametrize("text, expected", [
    ("correggi il bug in main.py", True),
    ("Traceback (most recent call last):\n  File \"a.py\", line 3", True),
    ("scrivi uno script che rinomina le foto", True),
    ("qual e' il mio codice fiscale?", False),
    ("che tempo fa domani a Modena?", False),
])
def test_coding_detection(text, expected):
    assert is_coding_request(text) is expected


def test_prompt_is_split_into_stable_and_dynamic(tmp_path):
    from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt

    def context(**extra):
        return PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path,
                             computer_access=True, location_summary="Modena", working_memory="plan: 1. read", **extra)

    general = build_orchestrator_prompt(context())
    coding = build_orchestrator_prompt(context(coding_task=True))
    assert "## Time orientation" not in general.stable and "## Time orientation" in general.dynamic
    assert "plan: 1. read" in general.dynamic and "plan: 1. read" not in general.stable
    assert "## Coding mode (active for this request)" in coding.stable and "webcam" not in coding.stable
    assert len(coding.stable) < len(general.stable)


def test_sticky_tool_selection_keeps_same_list(services):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(services.tools, services.ollama, "missing-model")
    first = asyncio.run(selector.select("correggi il bug", True, conversation_id="c1", coding=True))
    second = asyncio.run(selector.select("e ora aggiungi un test", True, conversation_id="c1", coding=True))
    assert [t.name for t in first] == [t.name for t in second]
    assert "edit_file" in [t.name for t in first]


# --------------------------------------------------------------------------- #
# Phases 2-4: tests, code map, shell, lessons, malformed calls, editor
# --------------------------------------------------------------------------- #

def make_python_project(root):
    # Project of an Italian user: the identifiers are Italian on purpose (the request below mentions them)
    (root / "calc.py").write_text("def somma(a, b):\n    return a - b\n\n\nclass Conto:\n    def saldo(self):\n        return 0\n")
    (root / "test_calc.py").write_text("from calc import somma\n\n\ndef test_somma():\n    assert somma(2, 3) == 5\n")


def test_run_tests_reports_failures_compactly(services, tmp_path):
    from engine.tools.code.tests import RunTestsTool

    make_python_project(tmp_path)
    context = make_context(services, project_root=tmp_path)
    result = run(RunTestsTool(), {}, context)
    assert not result.ok and "1 failed" in result.output and "test_somma" in result.output and "assert" in result.output
    (tmp_path / "calc.py").write_text("def somma(a, b):\n    return a + b\n")
    assert run(RunTestsTool(), {}, context).ok


def test_outline_and_repo_map(tmp_path):
    from engine.coding.analysis.code_map import file_symbols, repo_map

    make_python_project(tmp_path)
    names = [s.name for s in file_symbols(tmp_path / "calc.py")]
    assert names == ["somma", "Conto", "saldo"]
    mapped = repo_map(tmp_path, "il metodo saldo di Conto non funziona")
    assert mapped.index("calc.py") < mapped.index("test_calc.py") and "def saldo(self)" in mapped


def test_code_navigation_and_lookup(services, tmp_path):
    from engine.tools.code.intel import CodeNavigationTool, LookupApiTool

    make_python_project(tmp_path)
    context = make_context(services, project_root=tmp_path)
    definition = run(CodeNavigationTool(), {"symbol": "somma", "action": "definition"}, context)
    assert "calc.py:1" in definition.output
    references = run(CodeNavigationTool(), {"symbol": "somma", "action": "references"}, context)
    assert "test_calc.py" in references.output
    api = run(LookupApiTool(), {"name": "json.dumps"}, context)
    assert api.ok and "Signature: dumps(obj" in api.output


def test_persistent_shell_keeps_state(tmp_path):
    from engine.coding.workspace.shell_sessions import ShellSessionManager

    async def scenario():
        manager = ShellSessionManager()
        session = await manager.session("c", tmp_path)
        await session.run("mkdir sub && cd sub && export VALUE=7", 10)
        code, output, cwd = await session.run("echo $VALUE", 10)
        await manager.shutdown()
        return code, output, cwd

    code, output, cwd = asyncio.run(scenario())
    assert code == 0 and output == "7" and cwd.endswith("/sub")


def test_tool_call_recovery():
    from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY, parse_arguments, parse_text_tool_calls

    known = {"read_file"}
    calls, text = parse_text_tool_calls('<tool_call>{"name": "read_file", "arguments": {"path": "a.py"}}</tool_call>', known)
    assert calls == [{"name": "read_file", "arguments": {"path": "a.py"}}] and text == ""
    calls, _ = parse_text_tool_calls("<function=read_file><parameter=path>b.py</parameter></function>", known)
    assert calls[0]["arguments"] == {"path": "b.py"}
    assert parse_text_tool_calls('Example: {"name": "read_file"} and nothing else', known)[0] == []
    assert parse_arguments('{"a": 1,}') == {"a": 1}
    assert INVALID_ARGUMENTS_KEY in parse_arguments("{broken")


def test_error_signatures_and_lessons(services):
    from engine.coding.turn.lessons import error_signature

    first = error_signature("Traceback...\nKeyError: 'timeout'")
    second = error_signature("E   KeyError: 'port'")
    assert first == second == "KeyError: '…'"
    services.lessons.save(first, "The key may be missing: use .get with a default value.", None)
    assert services.lessons.find(second, None) == ["The key may be missing: use .get with a default value."]
    assert services.lessons.find(second, "other_user") == []


def test_code_state_section_survives_rewrites():
    from pathlib import Path

    from engine.coding.turn.work_state import SECTION_TITLE, keep_code_state, update_code_state

    memory = update_code_state("## Goal\nx", [Path("/p/a.py")], False, None)
    rewritten = keep_code_state("## Goal\ny", memory)
    assert "## Goal\ny" in rewritten and "- file: /p/a.py" in rewritten and "- last tests: FAILED" in rewritten

    # A memory saved by an earlier version (Italian title): the section is recognized and replaced, its files kept
    legacy = "## Goal\nx\n\n## Stato del codice (aggiornato automaticamente)\n- file: /p/old.py\n- ultimi test: FALLITI"
    updated = update_code_state(legacy, [Path("/p/a.py")], True, None)
    assert "Stato del codice" not in updated and updated.count(SECTION_TITLE) == 1
    assert "- file: /p/a.py\n- file: /p/old.py\n- last tests: passed" in updated


def test_code_is_chunked_by_symbol(tmp_path):
    from engine.knowledge.text_chunker import chunk_code

    source = "import os\n\nLIMIT = 3\n\n\ndef first():\n    return 'a function that is long enough to be counted'\n\n\n" \
             "def second():\n    return 'another function that is long enough to be counted'\n"
    path = tmp_path / "m.py"
    path.write_text(source)
    locations = [c.location for c in chunk_code(path, source)]
    assert any("def first()" in loc for loc in locations) and any("def second()" in loc for loc in locations)


def test_editor_context_store():
    from engine.integrations.editor_context import EditorContextStore

    store = EditorContextStore()
    store.update(None, {"file": "/p/app.py", "language": "python", "selection": {"start_line": 3, "end_line": 4, "text": "x = 1"},
                        "diagnostics": [{"file": "app.py", "line": 3, "severity": "error", "message": "undefined name"}],
                        "unknown_field": 1})
    text = store.current(None).describe()
    assert "/p/app.py" in text and "x = 1" in text and "undefined name" in text
    assert store.current("other") is None
    # A buggy client: wrong types never break the prompt that describes the context
    broken = store.update(None, {"file": 42, "selection": "x = 1", "visible": [1, 2], "open_files": "a.py",
                                 "diagnostics": [{"file": "a.py", "line": "3", "message": None}, "bad"]})
    text = broken.describe()
    assert "a.py:None: [] " in text and "Selection" not in text and broken.file == ""


def test_tabular_reader_and_show_data(services, tmp_path):
    from engine.formats.tabular import query_table, read_table
    from engine.tools.files.show_data import ShowDataTool

    data = tmp_path / "sales.csv"
    data.write_text("city;units;price\nRome;10;2.5\nMilan;30;1.5\nTurin;20;3\n")
    table = read_table(data)
    assert table.columns == ["city", "units", "price"] and table.rows[0] == ["Rome", 10, 2.5]
    page = query_table(table, sort="units", descending=True, limit=2)
    assert [row[0] for row in page["rows"]] == ["Milan", "Turin"] and page["total"] == 3
    assert query_table(table, search="tur")["rows"] == [["Turin", 20, 3]]

    context = make_context(services, project_root=tmp_path)
    shown = run(ShowDataTool(), {"kind": "table", "path": "sales.csv"}, context)
    assert shown.ok and shown.preview["preview_kind"] == "table" and shown.preview["file"]["id"]
    chart = run(ShowDataTool(), {"kind": "chart", "chart": "bar", "path": "sales.csv", "x": "city", "y": ["units"]}, context)
    assert chart.preview["chart"]["labels"] == ["Rome", "Milan", "Turin"]
    assert chart.preview["chart"]["series"] == [{"name": "units", "values": [10, 30, 20]}]
    assert not run(ShowDataTool(), {"kind": "chart", "path": "sales.csv", "y": ["missing"]}, context).ok
