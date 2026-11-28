"""
I5 — code_graph: multi-hop callers / callees / implementations / imports / importers in one call, over the repository
index (engine/coding/analysis/code_graph.py) with the language server fallback (engine/tools/code/graph.py), and its
place in the tool selection (keywords only: the base tool sets and the prompts of unrelated turns do not change).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.analysis import code_graph
from engine.coding import repo_index
from engine.coding.repo_index.duplicates import reset_seen
from engine.tools.framework.base import ToolContext

PROJECT = {
    "shop/__init__.py": "",
    "shop/utils.py": "def slugify(text):\n    return text.lower()\n",
    "shop/cart.py": ("from .utils import slugify\n\n\nclass Base:\n    def total(self):\n        return 0\n\n\n"
                     "class Cart(Base):\n    def total(self):\n        return 1\n\n    def label(self, t):\n"
                     "        return slugify(t)\n\n\nclass SpecialCart(Cart):\n    pass\n\n\n"
                     "def checkout(cart):\n    return cart.label('x')\n"),
    "shop/api.py": "from shop.cart import checkout\n\n\ndef handle(request):\n    return checkout(request)\n",
    "shop/server.py": "from shop.api import handle\n\n\ndef serve(r):\n    return handle(r)\n",
    "tests/test_api.py": "from shop.api import handle\n\n\ndef test_handle():\n    assert handle(None)\n",
}


@pytest.fixture(autouse=True)
def index_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "repo-index-db"))
    reset_seen()
    roots: list[Path] = []
    yield roots
    for root in roots:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)


def project(tmp_path: Path, roots: list[Path]) -> Path:
    root = tmp_path / "proj"
    for relative, text in PROJECT.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    roots.append(root)
    assert repo_index.get_index(root).refresh()["complete"]
    return root


def test_callers_over_several_hops_in_one_walk(tmp_path, index_dir):
    index = repo_index.get_index(project(tmp_path, index_dir))
    one = code_graph.walk(index, "callers", symbol="slugify", hops=1)
    assert [(e.hop, e.name) for e in one.edges] == [(1, "Cart.label")]
    three = code_graph.walk(index, "callers", symbol="slugify", hops=4)
    chain = [(e.hop, e.name, e.via) for e in three.edges if not e.unresolved]
    assert (1, "Cart.label", "slugify") in chain and (3, "handle", "checkout") in chain
    assert any(e.hop == 4 and e.name in ("serve", "test_handle") for e in three.edges)
    text = three.format()
    assert "hop 1:" in text and "hop 3:" in text and "shop/api.py:5 handle  <- via checkout" in text


def test_callees_implementations_imports_importers(tmp_path, index_dir):
    index = repo_index.get_index(project(tmp_path, index_dir))
    callees = code_graph.walk(index, "callees", symbol="handle", hops=3)
    assert [(e.hop, e.name) for e in callees.edges][:3] == [(1, "checkout"), (2, "Cart.label"), (3, "slugify")]
    subclasses = code_graph.walk(index, "implementations", symbol="Base", hops=2)
    assert [(e.hop, e.name) for e in subclasses.edges] == [(1, "Cart"), (2, "SpecialCart")]
    imports = code_graph.walk(index, "imports", file="shop/server.py", hops=3)
    assert [(e.hop, e.path) for e in imports.edges] == [(1, "shop/api.py"), (2, "shop/cart.py"), (3, "shop/utils.py")]
    importers = code_graph.walk(index, "importers", file="shop/utils.py", hops=2)
    assert (1, "shop/cart.py") in [(e.hop, e.path) for e in importers.edges]
    assert {e.path for e in importers.edges if e.hop == 2} == {"shop/api.py"}
    # Qualified seed narrows the definitions; unknown names give no seeds
    assert [s.split(" ")[1] for s in code_graph.walk(index, "callers", symbol="Cart.total").seeds] == ["Cart.total"]
    assert code_graph.walk(index, "callers", symbol="nothing_here").seeds == []
    with pytest.raises(ValueError):
        code_graph.walk(index, "everything", symbol="x")


def test_unresolved_calls_are_marked_by_name(tmp_path, index_dir):
    root = project(tmp_path, index_dir)
    (root / "shop/other.py").write_text("def total(x):\n    return x\n\n\ndef use(c):\n    return c.total()\n")
    index = repo_index.get_index(root)
    index.update_paths([root / "shop/other.py"])
    walk = code_graph.walk(index, "callers", symbol="shop.other.total", hops=1)
    assert walk.seeds and all("unresolved" not in s for s in walk.seeds)
    # ambiguous "c.total()" (three functions named total): listed as a candidate, never as a fact
    assert [(e.path, e.name, e.unresolved) for e in walk.edges] == [("shop/other.py", "use", True)]
    assert "shop/other.py:6 use  <- via total  [by name: unresolved, check it]" in walk.format()


def tool_context(services, root: Path) -> ToolContext:
    async def emit(event):
        pass
    return ToolContext(conversation_id="chat-graph", model_name="m", services=services, emit=emit, project_root=root)


def test_tool_over_the_index(services, tmp_path, index_dir):
    from engine.tools.code.graph import CodeGraphTool

    root = project(tmp_path, index_dir)
    context = tool_context(services, root)
    tool = CodeGraphTool()
    assert tool.read_only and services.settings.agent.permissions["code_graph"] == "auto"
    assert services.tools.get("code_graph") is not None
    result = asyncio.run(tool.run({"relation": "callers", "symbol": "checkout", "hops": 2}, context))
    assert result.ok and "[source: repository index]" in result.output and "handle" in result.output
    assert "serve" in result.output                                         # second hop
    by_file = asyncio.run(tool.run({"relation": "importers", "file": "shop/api.py"}, context))
    assert "shop/server.py" in by_file.output
    assert not asyncio.run(tool.run({"relation": "bogus", "symbol": "x"}, context)).ok
    assert not asyncio.run(tool.run({"relation": "callers"}, context)).ok
    assert not asyncio.run(tool.run({"relation": "callers", "symbol": "a b; rm"}, context)).ok
    missing = asyncio.run(tool.run({"relation": "callers", "symbol": "not_a_symbol"}, context))
    assert missing.ok and "not in the repository index" in missing.output


class FakeLsp:
    name = "fake-ls"

    def __init__(self, root: Path):
        self.root = root

    def supports(self, feature):
        return feature in ("callHierarchy", "implementation")

    async def call_hierarchy(self, path, line, column, direction):
        from engine.coding.lsp.protocol import CallItem
        graph = {"a": ["b"], "b": ["c"], "c": []}
        name = Path(path).stem
        return [CallItem(n, "function", self.root / f"{n}.py", 1, 5) for n in graph.get(name, [])]

    async def implementation(self, path, line, column):
        return [SimpleNamespace(path=self.root / "c.py", line=1)]


def test_language_server_fallback_when_the_index_is_off(services, tmp_path, monkeypatch):
    from engine.coding.lsp.navigation import Target
    from engine.tools.code import graph as code_graph_tools, intel as code_intel_tools

    root = tmp_path / "ls"
    root.mkdir()
    for name in "abc":
        (root / f"{name}.py").write_text(f"def {name}():\n    pass\n")
    monkeypatch.setattr(repo_index, "enabled", lambda: False)
    client = FakeLsp(root)

    async def client_for(path, context, language=None):
        return client, "python"

    async def definitions(client, root_, symbol):
        return [Target(root / f"{symbol}.py", 1, 5, symbol)]

    monkeypatch.setattr(code_intel_tools, "client_for", client_for)
    monkeypatch.setattr("engine.coding.lsp.navigation.lsp_definitions", definitions)
    context = tool_context(services, root)
    result = asyncio.run(code_graph_tools.CodeGraphTool().run({"relation": "callers", "symbol": "a", "hops": 3}, context))
    assert "[source: lsp (fake-ls)]" in result.output and "hop 2:" in result.output and "c.py:1 c  <- via b" in result.output
    impl = asyncio.run(code_graph_tools.CodeGraphTool().run({"relation": "implementations", "symbol": "a"}, context))
    assert "c.py:1" in impl.output
    # imports need the index: an honest "not available" instead of a guess
    none = asyncio.run(code_graph_tools.CodeGraphTool().run({"relation": "imports", "file": "a.py"}, context))
    assert none.ok and "not available" in none.output


def test_selection_keywords_only_and_base_sets_unchanged():
    from engine.agents.tool_choice import tool_selector as ts

    assert "code_graph" not in ts.CORE_TOOLS and "code_graph" not in ts.CODING_TOOLS
    assert "code_graph" in ts.ToolSelector._essential_tools("who calls checkout and what calls those?", True)
    assert "code_graph" in ts.ToolSelector._essential_tools("chi chiama questa funzione?", False)
    for unrelated in ("write me a poem about the sea", "fix the bug in parser.py", "add a test for slugify",
                      "what's the weather tomorrow", "rename load_config to read_config"):
        assert "code_graph" not in ts.ToolSelector._essential_tools(unrelated.lower(), True), unrelated


def test_sticky_list_of_a_chat_is_unchanged_by_unrelated_turns():
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, ToolSelector
    from engine.tools.framework.registry import ToolRegistry

    class NoEmbeddings:
        async def embed(self, model, texts):
            raise RuntimeError("offline")

    selector = ToolSelector(ToolRegistry(), NoEmbeddings(), "embed")
    first = asyncio.run(selector.select("fix the bug in parser.py", True, "chat-1", coding=True))
    second = asyncio.run(selector.select("now also add a docstring", True, "chat-1", coding=True))
    assert [t.name for t in first] == [t.name for t in second] and "code_graph" not in [t.name for t in first]
    assert [t.name for t in first][:len(CODING_TOOLS)] == [n for n in CODING_TOOLS if n in [t.name for t in first]]
    third = asyncio.run(selector.select("who calls parse_header, two levels up?", True, "chat-1", coding=True))
    assert [t.name for t in third][-1] == "code_graph"             # appended: the earlier prefix is kept
