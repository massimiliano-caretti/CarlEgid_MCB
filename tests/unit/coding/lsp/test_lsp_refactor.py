"""
Language servers and structured refactors (engine/coding/lsp, engine/tools/code/intel.py,
engine/tools/code/refactor.py, engine/coding/verification/symbol_check.py).

No real language server is needed: tests/support/fakes/fake_lsp_server.py is a tiny stdio server (whole-word search over the
*.py files of the workspace) used through the custom-server setting agent.lsp_servers. The jedi paths run on tiny
Python projects with the language servers disabled. The multi-turn test goes through the real chat runner with a
fake model.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.lsp import (EditPlanError, LspTimeout, apply_plan, get_manager, lsp_for, plan_from_texts,
                               plan_from_workspace_edit)
from engine.coding.lsp.protocol import (char_to_units, encode_message, from_lsp_position, lines_of, read_message,
                                        to_lsp_position, units_to_char)

FAKE_SERVER = Path(__file__).resolve().parents[3] / "support" / "fakes" / "fake_lsp_server.py"


def fake_server(*options: str, language: str = "python", extensions: tuple[str, ...] = ()) -> dict:
    entry = {"command": [sys.executable, str(FAKE_SERVER), *options], "language": language, "name": "fake"}
    if extensions:
        entry["extensions"] = list(extensions)
    return {language: entry}


@pytest.fixture(autouse=True)
def fresh_manager():
    manager = get_manager()
    manager.kill_all()
    manager.reset_failures()
    manager.configure(None, enabled=True, custom={}, request_timeout_s=10.0, start_timeout_s=20.0,
                      idle_shutdown_s=600.0, max_servers=0)
    yield manager
    manager.kill_all()
    manager.reset_failures()
    manager.configure(None, custom={}, enabled=True)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def python_project(root: Path) -> Path:
    return write(root, {
        "pkg/__init__.py": "",
        "pkg/core.py": "def load_config(path, mode='r'):\n    return path\n\n\nclass Box:\n    def size(self):\n"
                       "        return load_config('box')\n",
        "main.py": "from pkg.core import load_config\n\n# load_config in a comment\nNOTE = 'load_config in a string'\n"
                   "x = load_config('a')\ny = load_config('b', mode='w')\n",
    })


def make_context(services, project_root: Path):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def use_fake(services, *options, **kwargs) -> None:
    services.settings.agent.lsp_enabled = True
    services.settings.agent.lsp_servers = fake_server(*options, **kwargs)


def no_servers(services) -> None:
    services.settings.agent.lsp_enabled = False
    services.settings.agent.lsp_servers = {}


async def stop_servers():
    await get_manager().shutdown_all()


# --------------------------------------------------------------------------- #
# Protocol
# --------------------------------------------------------------------------- #

def test_framing_round_trip_and_positions():
    async def scenario():
        reader = asyncio.StreamReader()
        reader.feed_data(encode_message({"jsonrpc": "2.0", "id": 1, "result": {"text": "àé😀"}}) * 2)
        reader.feed_eof()
        first = await read_message(reader)
        second = await read_message(reader)
        return first, second, await read_message(reader)

    first, second, end = asyncio.run(scenario())
    assert first == second == {"jsonrpc": "2.0", "id": 1, "result": {"text": "àé😀"}} and end is None
    line = "x = '😀' + name"
    column = line.index("name")                                     # 0-based characters
    assert char_to_units(line, column, "utf-16") == column + 1       # the emoji takes 2 UTF-16 units
    assert char_to_units(line, column, "utf-8") == column + 3
    assert units_to_char(line, column + 1, "utf-16") == column
    lines = lines_of("a\r\n" + line)
    position = to_lsp_position(lines, 2, column + 1)
    assert position == {"line": 1, "character": column + 1}
    assert from_lsp_position(lines, position) == (2, column + 1)


# --------------------------------------------------------------------------- #
# Client and manager with the fake server
# --------------------------------------------------------------------------- #

def test_client_requests_and_document_sync(tmp_path, fresh_manager):
    root = python_project(tmp_path / "proj")
    log = tmp_path / "methods.log"
    fresh_manager.configure(None, custom=fake_server("--log", str(log)))

    async def scenario():
        client = await lsp_for(root, "python")
        assert client is not None and client.name == "fake" and client.position_encoding == "utf-16"
        assert await lsp_for(root, "python") is client                # one server per (project, language)
        definitions = await client.definition(root / "main.py", 5, 5)
        references = await client.references(root / "main.py", 5, 5)
        hover = await client.hover(root / "main.py", 5, 5)
        symbols = await client.document_symbols(root / "pkg/core.py")
        found = await client.workspace_symbols("load")
        callers = await client.call_hierarchy(root / "pkg/core.py", 1, 5, "incoming")
        callees = await client.call_hierarchy(root / "pkg/core.py", 6, 9, "outgoing")
        (root / "main.py").write_text((root / "main.py").read_text() + "z = missing_value\n")
        diagnostics = await client.diagnostics(root / "main.py", wait_s=5)
        await stop_servers()
        return definitions, references, hover, symbols, found, callers, callees, diagnostics

    definitions, references, hover, symbols, found, callers, callees, diagnostics = asyncio.run(scenario())
    assert [(d.path.name, d.line, d.column) for d in definitions] == [("core.py", 1, 5)]
    assert {(r.path.name, r.line) for r in references} >= {("main.py", 1), ("main.py", 5), ("main.py", 6), ("core.py", 7)}
    assert "def load_config" in hover
    assert [(s.name, s.kind, s.depth, s.container) for s in symbols] == [
        ("load_config", "function", 0, ""), ("Box", "class", 0, ""), ("size", "method", 1, "Box")]
    assert [s.name for s in found] == ["load_config"]
    assert [(c.name, c.call_lines) for c in callers] == [("size", [7])]
    assert [c.name for c in callees] == ["load_config"]
    assert [(d.line, d.severity) for d in diagnostics] == [(7, "error")] and "missing_value" in diagnostics[0].message
    methods = log.read_text().split()
    assert methods[0] == "initialize" and "initialized" in methods
    assert "textDocument/didOpen" in methods and "textDocument/didChange" in methods     # disk change re-synced
    assert methods[-2:] == ["shutdown", "exit"]


def test_pull_diagnostics(tmp_path, fresh_manager):
    root = write(tmp_path / "proj", {"a.py": "value = missing_name\n"})
    fresh_manager.configure(None, custom=fake_server("--pull-diagnostics"))

    async def scenario():
        client = await lsp_for(root, "python")
        assert client.supports("diagnostic")
        found = await client.diagnostics(root / "a.py")
        await stop_servers()
        return found

    found = asyncio.run(scenario())
    assert [d.message for d in found] == ['"missing_name" is not defined']


def test_crash_restart_timeout_idle_and_pause(tmp_path, fresh_manager):
    root = python_project(tmp_path / "proj")
    marker = tmp_path / "crashed"

    async def crash_and_restart():
        fresh_manager.configure(None, custom=fake_server("--crash-once", str(marker)))
        client = await lsp_for(root, "python")
        with pytest.raises(Exception) as error:
            await client.references(root / "main.py", 5, 5)
        assert "exited" in str(error.value) or "crashed" in str(error.value)
        await asyncio.sleep(0.2)
        assert not client.alive
        again = await lsp_for(root, "python")                       # restarted at the next request
        assert again is not None and again is not client and again.alive
        assert await again.references(root / "main.py", 5, 5)
        await stop_servers()

    asyncio.run(crash_and_restart())
    assert marker.exists()

    async def timeout_then_idle():
        fresh_manager.configure(None, custom=fake_server("--slow", "textDocument/hover:3"), request_timeout_s=0.5,
                                idle_shutdown_s=1.0)
        client = await lsp_for(root, "python")
        started = asyncio.get_running_loop().time()
        with pytest.raises(LspTimeout):
            await client.hover(root / "main.py", 5, 5)
        assert asyncio.get_running_loop().time() - started < 2.5    # never blocks for long
        await asyncio.sleep(4.5)                                     # idle: the server stops by itself
        assert not client.alive and client.exit_reason == "idle"
        assert fresh_manager.running(root, "python") is None
        restarted = await lsp_for(root, "python")
        assert restarted is not None and restarted is not client
        await stop_servers()

    asyncio.run(timeout_then_idle())

    async def keeps_failing():
        fresh_manager.configure(None, custom={"python": {"command": [sys.executable, "-c", "import sys; sys.exit(1)"]}},
                                start_timeout_s=3)
        results = [await lsp_for(root, "python") for _ in range(4)]
        return results

    assert asyncio.run(keeps_failing()) == [None] * 4
    assert any(row.get("paused_s") for row in fresh_manager.status())    # paused after 3 failures


def test_client_of_a_closed_loop_is_replaced(tmp_path, fresh_manager):
    root = python_project(tmp_path / "proj")
    fresh_manager.configure(None, custom=fake_server())

    async def start():
        return await lsp_for(root, "python")

    first = asyncio.run(start())
    second = asyncio.run(start())
    assert first is not None and second is not None and first is not second
    asyncio.run(stop_servers())


def test_server_registry_and_status(tmp_path):
    from engine.coding.lsp.servers import candidates, detect_languages, find_server, language_for_path, server_status

    root = write(tmp_path / "proj", {"a.py": "", "web/app.ts": "", "web/node_modules/x.js": "", "lib.rs": ""})
    assert detect_languages(root) == {"python": 1, "typescript": 1, "rust": 1}
    assert language_for_path("x.tsx") == "typescript" and language_for_path("x.hpp") == "c"
    custom = {"python": {"command": [sys.executable, str(FAKE_SERVER)]},
              "foo": {"command": [sys.executable, str(FAKE_SERVER)], "extensions": ["foo"]}}
    assert candidates("python", custom)[0].custom and language_for_path("m.foo", custom) == "foo"
    spec, argv = find_server("python", root, custom)
    assert argv[0] == sys.executable
    rows = {row["language"]: row for row in server_status([root], custom)}
    assert rows["python"]["available"] and rows["python"]["server"] == "python"
    assert all(set(row) >= {"language", "files", "available", "server", "install", "projects"} for row in rows.values())
    missing = [row for row in rows.values() if not row["available"]]
    assert all(row["install"] for row in missing)                   # how to install the missing ones


# --------------------------------------------------------------------------- #
# Workspace edits
# --------------------------------------------------------------------------- #

def test_workspace_edit_plan_apply_and_rollback(tmp_path, monkeypatch):
    root = write(tmp_path / "proj", {"a.py": "name = 1\r\nprint(name)\n", "b.py": "from a import name\n"})
    uri_a, uri_b = (root / "a.py").as_uri(), (root / "b.py").as_uri()
    edit = {"documentChanges": [
        {"textDocument": {"uri": uri_a, "version": None}, "edits": [
            {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 4}}, "newText": "title"},
            {"range": {"start": {"line": 1, "character": 6}, "end": {"line": 1, "character": 10}}, "newText": "title"}]},
        {"textDocument": {"uri": uri_b, "version": None}, "edits": [
            {"range": {"start": {"line": 0, "character": 14}, "end": {"line": 0, "character": 18}}, "newText": "title"}]},
        {"kind": "rename", "oldUri": uri_b, "newUri": (root / "c.py").as_uri()},
    ]}
    plan = plan_from_workspace_edit(edit)
    assert "rename b.py -> c.py" in plan.diff(root) and "+title = 1" in plan.diff(root)
    overlapping = {"changes": {uri_a: [
        {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 4}}, "newText": "x"},
        {"range": {"start": {"line": 0, "character": 2}, "end": {"line": 0, "character": 6}}, "newText": "y"}]}}
    with pytest.raises(EditPlanError):
        plan_from_workspace_edit(overlapping)
    with pytest.raises(EditPlanError):                               # stale version of an open document
        plan_from_workspace_edit({"documentChanges": [{"textDocument": {"uri": uri_a, "version": 3}, "edits": []}]},
                                 versions=lambda path: 4)

    # A write failing halfway: the files already written are put back, nothing is half-applied
    import engine.coding.lsp.edits as edits_module
    real_write = edits_module.atomic_write
    calls = []

    def failing_write(path, data):
        calls.append(Path(path).name)
        if len(calls) == 2:
            raise OSError("disk full")
        return real_write(path, data)

    monkeypatch.setattr(edits_module, "atomic_write", failing_write)
    originals = {}
    with pytest.raises(EditPlanError):
        apply_plan(plan, record_original=lambda path, text: originals.setdefault(path.name, text))
    monkeypatch.setattr(edits_module, "atomic_write", real_write)
    assert (root / "a.py").read_bytes() == b"name = 1\r\nprint(name)\n" and (root / "b.py").exists()
    assert not (root / "c.py").exists() and originals["a.py"] == b"name = 1\r\nprint(name)\n"

    changed = apply_plan(plan)
    assert (root / "a.py").read_bytes() == b"title = 1\r\nprint(title)\n"      # CRLF kept
    assert (root / "c.py").read_text() == "from a import title\n" and not (root / "b.py").exists()
    assert {p.name for p in changed} == {"a.py", "b.py", "c.py"}

    # Changed on disk after the plan was computed: refused
    stale = plan_from_texts({root / "a.py": "other = 2\n"})
    (root / "a.py").write_text("someone else\n")
    with pytest.raises(EditPlanError):
        apply_plan(stale)


# --------------------------------------------------------------------------- #
# code_navigation / file_outline: precision source
# --------------------------------------------------------------------------- #

def test_navigation_sources_lsp_jedi_text(services, tmp_path):
    from engine.tools.code.intel import CodeNavigationTool, FileOutlineTool

    root = python_project(tmp_path / "proj")
    write(root, {"web/app.js": "function greet(name) {\n  return name;\n}\ngreet('x');\n",
                 "notes.foo": "def alpha():\n    pass\nclass Beta:\n    def gamma(self):\n        pass\n"})
    context = make_context(services, root)
    tool = CodeNavigationTool()

    async def with_server():
        use_fake(services)
        results = {}
        results["references"] = await tool.run({"action": "references", "symbol": "load_config"}, context)
        results["definition"] = await tool.run({"action": "definition", "path": "main.py", "line": 5,
                                                 "symbol": "load_config"}, context)
        results["hover"] = await tool.run({"action": "hover", "symbol": "load_config"}, context)
        results["callers"] = await tool.run({"action": "callers", "symbol": "load_config"}, context)
        results["callees"] = await tool.run({"action": "callees", "symbol": "size"}, context)
        results["symbols"] = await tool.run({"action": "symbols", "symbol": "Box"}, context)
        (root / "bad.py").write_text("v = missing_x\n")
        results["diagnostics"] = await tool.run({"action": "diagnostics", "path": "bad.py"}, context)
        services.settings.agent.lsp_servers = fake_server(language="foo", extensions=(".foo",))
        results["outline"] = await FileOutlineTool().run({"path": "notes.foo"}, context)
        await stop_servers()
        return results

    lsp = asyncio.run(with_server())
    for name, result in lsp.items():
        assert result.ok and "[source: lsp (fake)" in result.output, (name, result.output)
    assert "main.py:5:5" in lsp["references"].output and "pkg/core.py:7" in lsp["references"].output
    assert "pkg/core.py:1:5" in lsp["definition"].output
    assert "def load_config" in lsp["hover"].output
    assert "size" in lsp["callers"].output and "load_config" in lsp["callees"].output
    assert "missing_x" in lsp["diagnostics"].output
    assert "class Beta" in lsp["outline"].output and "method gamma" in lsp["outline"].output

    no_servers(services)
    jedi_refs = asyncio.run(tool.run({"action": "references", "symbol": "load_config"}, context))
    assert "[source: jedi" in jedi_refs.output and "main.py:5" in jedi_refs.output
    jedi_callers = asyncio.run(tool.run({"action": "callers", "symbol": "load_config"}, context))
    assert "in size" in jedi_callers.output and "main.py:5" in jedi_callers.output
    hover = asyncio.run(tool.run({"action": "hover", "symbol": "load_config"}, context))
    assert "[source: jedi" in hover.output and "load_config" in hover.output
    outline = asyncio.run(FileOutlineTool().run({"path": "pkg/core.py"}, context))
    assert "[source: ast]" in outline.output
    text = asyncio.run(tool.run({"action": "references", "symbol": "greet", "path": "web"}, context))
    assert "[source: text" in text.output and "may include unrelated names" in text.output
    diagnostics = asyncio.run(tool.run({"action": "diagnostics", "path": "bad.py"}, context))
    assert "[source: linter" in diagnostics.output


# --------------------------------------------------------------------------- #
# refactor rename
# --------------------------------------------------------------------------- #

def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_rename_with_the_language_server_and_undo(services, tmp_path):
    from engine.tools.code.project import UndoChangesTool
    from engine.tools.code.refactor import RefactorTool

    root = python_project(tmp_path / "proj")
    before = {name: (root / name).read_text() for name in ("main.py", "pkg/core.py")}
    context = make_context(services, root)
    services.checkpoints.begin(context.conversation_id, "rename turn")
    use_fake(services)

    async def scenario():
        preview = await RefactorTool().run({"action": "rename", "path": "main.py", "line": 5, "symbol": "load_config",
                                            "new_name": "read_config", "preview": True}, context)
        assert (root / "main.py").read_text() == before["main.py"]          # preview writes nothing
        result = await RefactorTool().run({"action": "rename", "path": "main.py", "line": 5, "column": 5,
                                           "new_name": "read_config"}, context)
        await stop_servers()
        return preview, result

    preview, result = asyncio.run(scenario())
    assert preview.ok and "PREVIEW" in preview.output and "+x = read_config('a')" in preview.output
    assert result.ok, result.output
    assert "[engine: lsp (fake)]" in result.output and "2 files" in result.output
    assert "Post-check: no occurrence of 'load_config' left" in result.output       # comment / string not counted
    assert "read_config('box')" in (root / "pkg/core.py").read_text()
    main = (root / "main.py").read_text()
    assert "from pkg.core import read_config" in main          # (the fake server also renames comments: jedi test below)
    assert {p.name for p in result.changed_files} == {"main.py", "core.py"}
    # the chat knows the new versions: an edit right after does not ask to read again
    assert services.file_reads.problem_before_edit(context.conversation_id, root / "main.py") is None
    # one undo reverts every file
    undone = run(UndoChangesTool(), {"action": "undo"}, context)
    assert undone.ok and {name: (root / name).read_text() for name in before} == before


def test_rename_with_jedi_and_leftover_check(services, tmp_path):
    from engine.tools.code.refactor import RefactorTool

    root = python_project(tmp_path / "proj")
    write(root, {"other.py": "class Settings:\n    def load_config(self):\n        return 1\n\n\n"
                             "def use(s):\n    return s.load_config()\n"})
    no_servers(services)
    context = make_context(services, root)
    result = run(RefactorTool(), {"action": "rename", "path": "pkg/core.py", "line": 1, "new_name": "read_config"}, context)
    assert result.ok, result.output
    assert "[engine: jedi]" in result.output
    assert "x = read_config('a')" in (root / "main.py").read_text()
    assert "read_config('box')" in (root / "pkg/core.py").read_text()
    # the method of another class with the same name is untouched and reported as a possible leftover
    assert "def load_config(self)" in (root / "other.py").read_text()
    assert "possible leftover(s) of 'load_config'" in result.output and "other.py:2" in result.output
    assert "main.py:3" not in result.output                              # the comment is not code


def test_rename_refusals(services, tmp_path):
    from engine.tools.code.refactor import RefactorTool

    root = python_project(tmp_path / "proj")
    write(root, {"extra.py": "def load_config():\n    return None\n", "web/app.js": "function greet() {}\ngreet();\n"})
    no_servers(services)
    context = make_context(services, root)
    snapshot = {p: p.read_text() for p in root.rglob("*.*")}

    ambiguous = run(RefactorTool(), {"action": "rename", "symbol": "load_config", "new_name": "x"}, context)
    assert not ambiguous.ok and "ambiguous: 2 definitions" in ambiguous.output and "extra.py:1" in ambiguous.output

    no_server = run(RefactorTool(), {"action": "rename", "path": "web/app.js", "line": 1, "new_name": "hello"}, context)
    assert not no_server.ok and "no language server" in no_server.output and "text replace" in no_server.output

    bad_name = run(RefactorTool(), {"action": "rename", "path": "extra.py", "line": 1, "new_name": "class"}, context)
    assert not bad_name.ok and "keyword" in bad_name.output

    library = run(RefactorTool(), {"action": "rename", "path": "main.py", "line": 4, "symbol": "NOTE", "new_name": "N"},
                  context)
    assert library.ok                                                    # a project constant can be renamed
    (root / "main.py").write_text(snapshot[root / "main.py"])

    # changed since the chat read it: refused, nothing written
    services.file_reads.record(context.conversation_id, root / "main.py")
    (root / "main.py").write_text(snapshot[root / "main.py"] + "# edited in VS Code\n")
    changed = run(RefactorTool(), {"action": "rename", "path": "pkg/core.py", "line": 1, "new_name": "read_config"}, context)
    assert not changed.ok and "changed since it was last read" in changed.output
    assert (root / "pkg/core.py").read_text() == snapshot[root / "pkg/core.py"]

    # the server cannot prepareRename the position
    use_fake(services, "--no-prepare")

    async def refused_by_server():
        result = await RefactorTool().run({"action": "rename", "path": "extra.py", "line": 1, "new_name": "zz"}, context)
        await stop_servers()
        return result

    refused = asyncio.run(refused_by_server())
    assert not refused.ok and "cannot be renamed" in refused.output
    assert (root / "extra.py").read_text() == snapshot[root / "extra.py"]


# --------------------------------------------------------------------------- #
# change_signature and move
# --------------------------------------------------------------------------- #

def signature_project(root: Path) -> Path:
    return write(root, {
        "lib.py": "def area(width, height, unit='m'):\n    return width * height\n\n\n"
                  "class Shape:\n    def scale(self, factor, extra):\n        return factor\n",
        "app.py": "from lib import area, Shape\n\nprint(area(2, 3))\nprint(area(2, height=5, unit='cm'))\n"
                  "s = Shape()\ns.scale(2, extra=1)\n",
    })


def test_change_signature_of_a_file_that_is_not_utf8_is_refused(services, tmp_path):
    from engine.tools.code.refactor import RefactorTool

    root = tmp_path / "proj"
    root.mkdir()
    (root / "lib.py").write_bytes(b"def area(width, height):  # \xe8 latin-1\n    return width * height\n")
    no_servers(services)
    context = make_context(services, root)
    result = run(RefactorTool(), {"action": "change_signature", "path": "lib.py", "line": 1, "operation": "add",
                                  "parameter": "depth", "default": "1"}, context)
    assert not result.ok and "not UTF-8" in result.output
    assert (root / "lib.py").read_bytes().startswith(b"def area(width, height):")


def test_change_signature_add_remove_rename_with_jedi(services, tmp_path):
    from engine.tools.code.refactor import RefactorTool

    root = signature_project(tmp_path / "proj")
    no_servers(services)
    context = make_context(services, root)
    tool = RefactorTool()

    added = run(tool, {"action": "change_signature", "path": "lib.py", "line": 1, "operation": "add",
                       "parameter": "depth", "value": "1"}, context)
    assert added.ok, added.output
    lib = (root / "lib.py").read_text()
    assert "def area(width, height, depth, unit='m'):" in lib
    app = (root / "app.py").read_text()
    assert "area(2, 3, depth=1)" in app and "area(2, height=5, unit='cm', depth=1)" in app
    assert "Call sites changed" in added.output

    with_default = run(tool, {"action": "change_signature", "path": "lib.py", "line": 1, "operation": "add",
                              "parameter": "scale", "default": "1.0"}, context)
    assert with_default.ok and "def area(width, height, depth, unit='m', scale=1.0):" in (root / "lib.py").read_text()

    renamed = run(tool, {"action": "change_signature", "path": "lib.py", "line": 1, "operation": "rename",
                         "parameter": "height", "new_name": "length"}, context)
    assert renamed.ok, renamed.output
    assert "return width * length" in (root / "lib.py").read_text()
    assert "area(2, length=5, unit='cm', depth=1)" in (root / "app.py").read_text()

    used = run(tool, {"action": "change_signature", "path": "lib.py", "line": 1, "operation": "remove",
                      "parameter": "width"}, context)
    assert not used.ok and "still used in the body" in used.output

    removed = run(tool, {"action": "change_signature", "path": "lib.py", "line": 6, "operation": "remove",
                         "parameter": "extra"}, context)
    assert removed.ok, removed.output
    assert "def scale(self, factor):" in (root / "lib.py").read_text()
    assert "s.scale(2)" in (root / "app.py").read_text()

    write(root, {"more.py": "from lib import area\nargs = (1, 2)\narea(*args)\n"})
    unclear = run(tool, {"action": "change_signature", "path": "lib.py", "line": 1, "operation": "remove",
                         "parameter": "unit"}, context)
    assert not unclear.ok and "cannot be updated safely" in unclear.output and "more.py:3" in unclear.output


def test_move_python_module_without_server_and_with_will_rename(services, tmp_path):
    from engine.tools.code.refactor import RefactorTool

    root = write(tmp_path / "proj", {
        "pkg/__init__.py": "", "pkg/util.py": "def helper():\n    return 1\n",
        "app.py": "from pkg.util import helper\nfrom pkg import util\nimport pkg.util as u\n\n"
                  "print(helper(), util.helper(), u.helper())\n",
        "tests/test_util.py": "from pkg.util import helper\n# patch target: 'pkg.util.helper'\n"
                              "TARGET = 'pkg.util.helper'\n",
    })
    no_servers(services)
    context = make_context(services, root)
    moved = run(RefactorTool(), {"action": "move", "path": "pkg/util.py", "new_path": "pkg/tools.py"}, context)
    assert moved.ok, moved.output
    assert not (root / "pkg/util.py").exists() and (root / "pkg/tools.py").read_text().startswith("def helper")
    app = (root / "app.py").read_text()
    assert "from pkg.tools import helper" in app and "from pkg import tools as util" in app and "import pkg.tools as u" in app
    assert "from pkg.tools import helper" in (root / "tests/test_util.py").read_text()
    assert "'pkg.util' still appears" in moved.output and "test_util.py:3" in moved.output   # strings reported

    dotted = write(tmp_path / "proj2", {"pkg/__init__.py": "", "pkg/util.py": "X = 1\n",
                                        "app.py": "import pkg.util\nprint(pkg.util.X)\n"})
    context2 = make_context(services, dotted)
    refused = run(RefactorTool(), {"action": "move", "path": "pkg/util.py", "new_path": "pkg/other.py"}, context2)
    assert not refused.ok and "app.py:1" in refused.output and (dotted / "pkg/util.py").exists()

    # with a language server that implements workspace/willRenameFiles
    root3 = write(tmp_path / "proj3", {"mod_a.py": "VALUE = 1\n", "user.py": "import mod_a\nprint(mod_a.VALUE)\n"})
    context3 = make_context(services, root3)
    use_fake(services, "--will-rename")

    async def with_server():
        result = await RefactorTool().run({"action": "move", "path": "mod_a.py", "new_path": "mod_b.py"}, context3)
        await stop_servers()
        return result

    result = asyncio.run(with_server())
    assert result.ok and "[engine: lsp (fake)]" in result.output, result.output
    assert (root3 / "mod_b.py").exists() and not (root3 / "mod_a.py").exists()
    assert (root3 / "user.py").read_text().startswith("import mod_b")


# --------------------------------------------------------------------------- #
# Verify assumptions: unknown symbols as static findings
# --------------------------------------------------------------------------- #

def test_unknown_symbol_and_arity_findings(tmp_path):
    from engine.coding.verification.static_checks import StaticChecker, outcome_findings

    root = write(tmp_path / "proj", {
        "pkg/__init__.py": "", "pkg/core.py": "def load(path, mode='r'):\n    return path\n",
        "app.py": "from pkg.core import load\n\nload('a')\nload('a', 'b', 'c')\n",
    })
    original = (root / "app.py").read_text()
    write(root, {"app.py": original + "from pkg.core import save\nimport pkg.core as core\ncore.dump(1)\nload()\n"})
    checker = StaticChecker(root, level="standard", python=sys.executable, work_dir=tmp_path / "work")

    async def check():
        return await checker.check(["app.py"], {"app.py": original}, allowance=lambda: 60.0)

    outcome = asyncio.run(check())
    symbols = [p for p in outcome.new if p.tool == "symbols"]
    messages = "\n".join(p.text() for p in symbols)
    assert "unknown symbol 'save'" in messages and "'core.dump'" in messages
    assert "load() is called without its required argument 'path'" in messages
    assert "takes 2 positional arguments" not in messages            # pre-existing (in the original): not this turn's
    assert outcome.pre_existing >= 1 and "symbols" in outcome.checked
    findings = outcome_findings(outcome)
    assert any(f.kind == "static_error" and f.blocking and "save" in json.dumps(f.to_dict()) for f in findings)


def test_unknown_symbol_from_a_running_language_server(tmp_path, fresh_manager):
    from engine.coding.verification.static_checks import StaticChecker

    root = write(tmp_path / "proj", {"main.foo": "call(known)\n"})
    fresh_manager.configure(None, custom=fake_server(language="foo", extensions=(".foo",)))
    write(root, {"main.foo": "call(known)\ncall(missing_helper)\n"})
    checker = StaticChecker(root, level="standard", python=sys.executable, work_dir=tmp_path / "work")

    async def scenario():
        idle = await checker.check(["main.foo"], {"main.foo": "call(known)\n"}, allowance=lambda: 60.0)
        assert not [p for p in idle.new if p.tool.startswith("lsp:")]       # no server running: none is started
        client = await lsp_for(root, "foo")
        assert client is not None
        outcome = await checker.check(["main.foo"], {"main.foo": "call(known)\n"}, allowance=lambda: 60.0)
        await stop_servers()
        return outcome

    outcome = asyncio.run(scenario())
    found = [p for p in outcome.new if p.tool == "lsp:fake"]
    assert [(p.line, p.code) for p in found] == [(2, "unknown-symbol")] and "missing_helper" in found[0].message


# --------------------------------------------------------------------------- #
# MULTI-TURN: refactor in turn 1, the chat goes on in turn 2
# --------------------------------------------------------------------------- #

MODEL = "m-test"


class ChatModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: rename the function."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def tool_call(name: str, arguments: dict) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def text(content: str) -> dict:
    return {"message": {"content": content}, "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    fake = ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("refactor"), services.tools.get("code_navigation")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.sandbox = "off"
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def test_multi_turn_chat_with_a_refactor(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest

    project = python_project(tmp_path / "proj")
    runner, fake = offline_runner(services)
    use_fake(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    first = "Rename the function load_config of the project to read_config everywhere."
    second = "Now show me where read_config is used in the project."

    async def scenario():
        fake.scripts = [tool_call("refactor", {"action": "rename", "symbol": "load_config", "new_name": "read_config"}),
                        text("Renamed load_config to read_config in 2 files.")]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en", verification="standard")))
        calls_before = len(fake.calls)
        fake.scripts = [tool_call("code_navigation", {"action": "references", "symbol": "read_config"}),
                        text("read_config is used in main.py and pkg/core.py.")]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="standard")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        await stop_servers()
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    assert "read_config('a')" in (project / "main.py").read_text()
    assert "read_config('box')" in (project / "pkg/core.py").read_text()
    turn1 = json.dumps(fake.calls[:calls_before])
    assert "[engine: lsp (fake)]" in turn1 and "Post-check" in turn1
    # Turn 2 saw turn 1 (history) and its navigation came from the language server
    second_calls = fake.calls[calls_before:]
    main_steps = [call for call in second_calls if any(second in str(m.get("content")) for m in call)]
    assert main_steps
    user_texts = [str(m["content"]) for m in main_steps[0] if m["role"] == "user"]
    assert any(first in t for t in user_texts) and any(second in t for t in user_texts)
    assert "[source: lsp (fake)" in json.dumps(second_calls)
    messages = services.conversations.list_messages(conversation_id)
    assert [m["role"] for m in messages if m["role"] in ("user", "assistant")][-1] == "assistant"
    # one undo reverts the refactor of turn 1
    checkpoints = services.checkpoints.list(conversation_id)
    assert checkpoints and any(path.endswith("core.py") for c in checkpoints for path in c["files"])


def test_language_server_status_endpoint(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    project = write(tmp_path / "code", {"a.py": "x = 1\n", "b.go": "package main\n"})
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        services.settings.agent.lsp_servers = fake_server()
        conversation_id = services.conversations.create_conversation()["id"]
        services.conversations.update_conversation(conversation_id, code_folder=str(project))
        report = client.get("/api/system/language-servers").json()
    rows = {row["language"]: row for row in report["languages"]}
    assert report["enabled"] and report["projects"] == ["code"]
    assert rows["python"]["available"] and rows["python"]["server"] == "fake"
    if not rows["go"]["available"]:
        assert any("gopls" in hint for hint in rows["go"]["install"])
