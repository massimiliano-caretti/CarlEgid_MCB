"""
F106 — structural navigation checked against the ground truth of a tiny sample repository.

Definitions, references, callers and diagnostics of code_navigation (engine/tools/code/intel.py) and the callers of
code_graph (repository index) must equal the known locations exactly, through every source: the installed language
servers (each skipped when absent), jedi, ast, the linter and the text search. A language server that is missing, off
or failing is declared in the answer (engine/tools/code/lsp_note.py), never a silent fallback or empty list.
No model, no GPU, no network.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest

from engine.coding import repo_index
from engine.coding.lsp import get_manager
from engine.coding.lsp import servers as lsp_servers
from engine.coding.repo_index.duplicates import reset_seen
from engine.tools.framework.base import ToolContext

PYTHON = {
    "pkg/__init__.py": "",
    "pkg/geometry.py": ("def area(width, height):\n    return width * height\n\n\n"
                        "def perimeter(width, height):\n    return 2 * (width + height)\n\n\n"
                        "class Rect:\n    def __init__(self, width, height):\n        self.width = width\n"
                        "        self.height = height\n\n    def size(self):\n"
                        "        return area(self.width, self.height)\n"),
    "app.py": ("from pkg.geometry import area, Rect\n\n\ndef report():\n    total = area(2, 3)\n"
               "    return total + Rect(1, 1).size()\n\n\n# area in a comment\nLABEL = \"area in a string\"\n"),
    "bad.py": "def broken():\n    return undefined_name + 1\n",
}
# Ground truth of `area`: the comment (app.py:9) and the string (app.py:10) are not uses.
DEFINITION = {("pkg/geometry.py", 1)}
REFERENCES = {("pkg/geometry.py", 1), ("pkg/geometry.py", 15), ("app.py", 1), ("app.py", 5)}
CALLERS = {("pkg/geometry.py", 15, "size"), ("app.py", 5, "report")}
UNDEFINED = ("bad.py", 2, "undefined_name")

TYPESCRIPT = {"web/math.ts": "export function scale(x: number): number {\n  return x * 2;\n}\n",
              "web/main.ts": "import { scale } from './math';\n// scale in a comment\nconsole.log(scale(3));\n"}

REAL_PYTHON_SERVERS = [("pyright", ["pyright-langserver", "--stdio"]),
                       ("basedpyright", ["basedpyright-langserver", "--stdio"]),
                       ("pylsp", ["pylsp"]), ("jedi-language-server", ["jedi-language-server"])]
LOCATION = re.compile(r"^(?P<path>[\w./-]+\.\w+):(?P<line>\d+)\b", re.MULTILINE)


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "repo-index-db"))
    reset_seen()
    manager = get_manager()
    manager.kill_all()
    manager.reset_failures()
    manager.configure(None, enabled=True, custom={}, request_timeout_s=20.0, start_timeout_s=30.0)
    yield
    manager.kill_all()
    manager.reset_failures()
    manager.configure(None, custom={}, enabled=True)


def sample(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def context_for(services, root: Path) -> ToolContext:
    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=root)


def navigate(context, **arguments) -> str:
    from engine.tools.code.intel import CodeNavigationTool

    result = asyncio.run(CodeNavigationTool().run(arguments, context))
    assert result.ok, result.output
    return result.output


def locations(output: str) -> set[tuple[str, int]]:
    return {(m["path"], int(m["line"])) for m in LOCATION.finditer(output.split("]:\n", 1)[-1])}


def header(output: str) -> str:
    return output.splitlines()[0]


def no_servers_installed(monkeypatch) -> None:
    monkeypatch.setattr(lsp_servers, "find_executable", lambda *args, **kwargs: None)


# --------------------------------------------------------------------------- #
# Fallback sources (always run): jedi, ast, linter, text, repository index
# --------------------------------------------------------------------------- #

def test_python_fallback_matches_the_ground_truth_and_declares_the_missing_server(services, tmp_path, monkeypatch):
    no_servers_installed(monkeypatch)
    services.settings.agent.lsp_enabled = True
    context = context_for(services, sample(tmp_path / "proj", PYTHON))
    declared = "no python language server installed (known: pyright"

    definition = navigate(context, action="definition", symbol="area")
    assert "[source: jedi" in header(definition) and declared in header(definition)
    assert locations(definition) == DEFINITION
    at_call = navigate(context, action="definition", path="app.py", line=5, symbol="area")
    assert locations(at_call) == DEFINITION

    references = navigate(context, action="references", symbol="area")
    assert "[source: jedi" in header(references) and declared in header(references)
    assert locations(references) == REFERENCES

    callers = navigate(context, action="callers", symbol="area")
    rows = callers.split("]:\n", 1)[1].splitlines()
    found = {(m["path"], int(m["line"]), re.search(r"in (\w+):", row)[1])
             for row in rows if (m := LOCATION.match(row))}
    assert found == CALLERS and declared in header(callers)

    callees = navigate(context, action="callees", symbol="size")
    assert "[source: ast" in header(callees) and locations(callees) == {("pkg/geometry.py", 15)}

    diagnostics = navigate(context, action="diagnostics", path="bad.py")
    assert "[source: linter" in header(diagnostics) and declared in header(diagnostics)
    path, line, name = UNDEFINED
    assert locations(diagnostics.replace("  ", "")) == {(path, line)} and name in diagnostics

    clean = navigate(context, action="diagnostics", path="app.py")
    assert clean.endswith("no problems.") and declared in clean

    empty = navigate(context, action="references", symbol="nothing_here")
    assert empty.startswith("No results for nothing_here") and declared in empty     # never a bare empty answer


def test_text_search_on_a_language_without_a_server_says_so(services, tmp_path, monkeypatch):
    no_servers_installed(monkeypatch)
    root = sample(tmp_path / "proj", TYPESCRIPT)
    context = context_for(services, root)
    definition = navigate(context, action="definition", symbol="scale", path="web")
    assert locations(definition) == {("math.ts", 1)}
    references = navigate(context, action="references", symbol="scale", path="web")
    assert "may include unrelated names" in header(references)
    assert "no typescript language server installed (known: typescript-language-server)" in header(references)
    # the text search keeps the comment (main.ts:2): declared as imprecise, the real uses are all there
    assert locations(references) == {("math.ts", 1), ("main.ts", 1), ("main.ts", 2), ("main.ts", 3)}
    callers = navigate(context, action="callers", symbol="scale", path="web")
    assert locations(callers) == {("main.ts", 3)}


def test_servers_off_or_failing_are_declared(services, tmp_path):
    context = context_for(services, sample(tmp_path / "proj", PYTHON))
    services.settings.agent.lsp_enabled = False
    off = navigate(context, action="references", symbol="area")
    assert "language servers are off (agent.lsp_enabled)" in header(off) and locations(off) == REFERENCES

    services.settings.agent.lsp_enabled = True
    services.settings.agent.lsp_servers = {"python": {"command": [sys.executable, "-c", "import sys; sys.exit(1)"],
                                                      "name": "broken"}}
    failing = navigate(context, action="references", symbol="area")
    assert "the python language server gave no answer" in header(failing) and locations(failing) == REFERENCES


def test_a_restricted_chat_declares_that_servers_are_not_used(services, tmp_path):
    from engine.tools.code.lsp_note import server_note

    root = sample(tmp_path / "proj", PYTHON)
    context = context_for(services, root)
    context.restricted = True
    assert server_note(root / "app.py", root, context) == "language servers are not used in this chat (no computer access)"
    context.restricted = False
    (root / "notes.txt").write_text("area\n", encoding="utf-8")
    assert server_note(root / "notes.txt", root, context) == "no language server for this file type"


def test_repository_index_callers_match_the_ground_truth(services, tmp_path):
    from engine.tools.code.graph import CodeGraphTool

    root = sample(tmp_path / "proj", PYTHON)
    try:
        assert repo_index.get_index(root).refresh()["complete"]
        result = asyncio.run(CodeGraphTool().run({"relation": "callers", "symbol": "area", "hops": 1},
                                                 context_for(services, root)))
    finally:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)
    assert result.ok and "[source: repository index]" in result.output, result.output
    edges = {(m[1], int(m[2]), m[3].rsplit(".", 1)[-1])
             for m in re.finditer(r"^  ([\w./-]+):(\d+) ([\w.]+)  <- via area$", result.output, re.MULTILINE)}
    assert edges == CALLERS


# --------------------------------------------------------------------------- #
# Real language servers (each skipped when not installed on this machine)
# --------------------------------------------------------------------------- #

def test_the_lsp_answer_carries_no_missing_server_note(services, tmp_path):
    fake = Path(__file__).resolve().parents[3] / "support" / "fakes" / "fake_lsp_server.py"
    services.settings.agent.lsp_enabled = True
    services.settings.agent.lsp_servers = {"python": {"command": [sys.executable, str(fake)], "name": "fake"}}
    context = context_for(services, sample(tmp_path / "proj", PYTHON))
    definition = navigate(context, action="definition", path="app.py", line=5, symbol="area")
    asyncio.run(get_manager().shutdown_all())
    assert "[source: lsp (fake)" in header(definition) and "installed" not in header(definition)
    assert locations(definition) == DEFINITION


@pytest.mark.parametrize("name,command", REAL_PYTHON_SERVERS, ids=[name for name, _ in REAL_PYTHON_SERVERS])
def test_installed_python_server_matches_the_ground_truth(services, tmp_path, name, command):
    if lsp_servers.find_executable(command[0]) is None:
        pytest.skip(f"{name} is not installed on this machine")
    services.settings.agent.lsp_enabled = True
    services.settings.agent.lsp_servers = {"python": {"command": command, "name": name}}
    context = context_for(services, sample(tmp_path / "proj", PYTHON))

    async def scenario():
        from engine.tools.code.intel import CodeNavigationTool

        tool = CodeNavigationTool()
        found = {}
        for key, arguments in {"definition": {"action": "definition", "path": "app.py", "line": 5, "symbol": "area"},
                               "references": {"action": "references", "path": "app.py", "line": 5, "symbol": "area"},
                               "diagnostics": {"action": "diagnostics", "path": "bad.py"}}.items():
            found[key] = (await tool.run(arguments, context)).output
        await get_manager().shutdown_all()
        return found

    found = asyncio.run(scenario())
    assert f"[source: lsp ({name})" in header(found["definition"]), found["definition"]
    assert locations(found["definition"]) == DEFINITION
    assert locations(found["references"]) == REFERENCES, found["references"]      # right after the server's start
    if name != "jedi-language-server":                     # it publishes syntax errors only
        path, line, symbol = UNDEFINED
        errors = "\n".join(row for row in found["diagnostics"].splitlines() if ": error:" in row)
        assert locations(errors) == {(path, line)} and symbol in errors, found["diagnostics"]   # basedpyright warns more
