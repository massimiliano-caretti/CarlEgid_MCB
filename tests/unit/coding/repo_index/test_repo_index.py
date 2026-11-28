"""
Repository graph index (engine/coding/repo_index): extraction per language, import resolution, callers / callees,
tests <-> code links, git co-change, incremental updates, scale, ranked retrieval, the "search before writing" note,
and its consumers (repo map, impact test selection, ripple, explorer hints, find_related) — plus a MULTI-TURN chat
through the chat runner where an edit adds a helper that already exists.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from engine.coding import repo_index
from engine.coding.repo_index import extractors
from engine.coding.repo_index.duplicates import duplicate_note, reset_seen, similarity
from engine.coding.repo_index.resolver import PathTable, classify_test_file
from engine.coding.repo_index.walker import list_source_files


@pytest.fixture(autouse=True)
def index_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "repo-index-db"))
    reset_seen()
    roots: list[Path] = []
    yield roots
    for root in roots:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def built(root: Path, roots: list[Path]):
    roots.append(root)
    index = repo_index.get_index(root)
    stats = index.refresh()
    assert stats["complete"]
    return index


SHOP = {
    "shop/__init__.py": "",
    "shop/utils.py": ('"""Helpers."""\n\n\ndef slugify(text):\n    """Turn a title into a URL slug."""\n'
                      '    return text.lower().replace(" ", "-")\n\n\ndef _private():\n    return 1\n'),
    "shop/cart.py": ("from .utils import slugify\n\n\nclass Cart:\n    \"\"\"A shopping cart.\"\"\"\n\n"
                     "    def __init__(self):\n        self.items = []\n\n"
                     "    def total(self) -> float:\n        return sum(self.price(i) for i in self.items)\n\n"
                     "    def price(self, item):\n        return item.cost\n\n"
                     "    def label(self, title):\n        return slugify(title)\n\n\n"
                     "def checkout(cart: Cart) -> float:\n    return cart.total()\n"),
    "shop/api.py": "from shop.cart import Cart, checkout\n\n\ndef handle(request):\n    return checkout(Cart())\n",
    "tests/test_cart.py": ("from shop.cart import Cart\n\n\ndef test_total():\n    assert Cart().total() == 0\n"),
    "tests/test_utils.py": "def test_nothing():\n    assert True\n",
    "tests/test_flow.py": "import shop.api as api\n\n\ndef test_flow():\n    assert api.handle(None) == 0\n",
}


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

def test_python_extraction_is_precise():
    facts = extractors.extract("shop/cart.py", SHOP["shop/cart.py"])
    assert facts.source == "ast" and not facts.error
    by_name = {s.qualname: s for s in facts.symbols}
    cart = by_name["Cart"]
    assert cart.kind == "class" and cart.line == 4 and cart.end_line == 17 and cart.doc == "A shopping cart."
    total = by_name["Cart.total"]
    assert total.kind == "method" and total.container == "Cart" and total.signature == "def total(self) -> float"
    assert by_name["checkout"].signature == "def checkout(cart: Cart) -> float" and by_name["checkout"].exported
    assert [(i.module, i.names, i.level) for i in facts.imports] == [("utils", ["slugify"], 1)]
    calls = {(r.caller, r.callee, r.qualifier) for r in facts.refs}
    assert ("Cart.total", "price", "self") in calls and ("Cart.label", "slugify", "") in calls
    assert ("checkout", "total", "cart") in calls
    utils = extractors.extract("shop/utils.py", SHOP["shop/utils.py"])
    assert {s.name: s.exported for s in utils.symbols} == {"slugify": True, "_private": False}


JS_SOURCE = """import { slugify, other as alias } from './utils';
import React from 'react';
const legacy = require('../lib/legacy');

/** Total of the cart. */
export function total(items) {
  return items.reduce((a, b) => a + price(b), 0);
}

export const price = (item) => item.cost;

class Cart extends Base {
  checkout() {
    return total(this.items) + legacy.fee();
  }
}
"""


@pytest.mark.parametrize("tree_sitter", [True, False])
def test_js_extraction_with_tree_sitter_and_regex(tree_sitter):
    if tree_sitter and not extractors.tree_sitter_available("javascript"):
        pytest.skip("no tree-sitter grammar for javascript")
    facts = extractors.extract("src/cart.js", JS_SOURCE, use_tree_sitter=tree_sitter)
    assert facts.source == ("treesitter" if tree_sitter else "regex")
    symbols = {s.qualname: s for s in facts.symbols}
    assert {"total", "price", "Cart", "Cart.checkout"} <= set(symbols)
    assert symbols["total"].exported and symbols["total"].doc == "Total of the cart." and symbols["total"].end_line == 8
    assert not symbols["Cart"].exported and symbols["Cart.checkout"].kind == "method"
    assert {i.module for i in facts.imports} == {"./utils", "react", "../lib/legacy"}
    assert "slugify" in next(i for i in facts.imports if i.module == "./utils").names
    calls = {(r.caller, r.callee) for r in facts.refs}
    assert ("total", "price") in calls and ("Cart.checkout", "total") in calls and ("Cart.checkout", "fee") in calls
    assert ("Cart", "Base") in {(r.caller, r.callee) for r in facts.refs if r.kind == "inherit"}


def test_typescript_and_other_languages_by_regex():
    ts = extractors.extract("src/a.ts", "export interface Shape { area(): number }\n"
                                        "export type Id = string;\nexport enum Color { Red }\n"
                                        "export async function load(id: Id): Promise<Shape> {\n  return fetchShape(id);\n}\n",
                            use_tree_sitter=False)
    kinds = {s.name: s.kind for s in ts.symbols}
    assert kinds == {"Shape": "interface", "Id": "type", "Color": "enum", "load": "function"}
    go = extractors.extract("srv/server.go", 'package srv\n\nimport (\n\t"fmt"\n\tm "example.com/app/lib"\n)\n\n'
                                             "// Server handles requests.\ntype Server struct {\n\tport int\n}\n\n"
                                             "func (s *Server) Run() error {\n\tfmt.Println(m.Helper(s.port))\n\treturn nil\n}\n\n"
                                             "func newServer() *Server { return &Server{} }\n")
    symbols = {s.qualname: s for s in go.symbols}
    assert symbols["Server"].kind == "struct" and symbols["Server"].doc == "Server handles requests."
    assert symbols["Server.Run"].kind == "method" and symbols["Server.Run"].end_line == 16 and symbols["Server.Run"].exported
    assert not symbols["newServer"].exported
    assert [i.module for i in go.imports] == ["fmt", "example.com/app/lib"]
    assert ("Server.Run", "Helper", "m") in {(r.caller, r.callee, r.qualifier) for r in go.refs}
    rust = extractors.extract("src/cart.rs", "use crate::util::{slug, fee};\nmod pricing;\n\n/// A cart.\npub struct Cart { n: i32 }\n\n"
                                             "impl Cart {\n    pub fn new() -> Self { Cart { n: slug(1) } }\n"
                                             "    fn hidden<'a>(&self, s: &'a str) -> &'a str { s }\n}\n")
    symbols = {s.qualname: s for s in rust.symbols}
    struct = next(s for s in rust.symbols if s.kind == "struct")
    assert struct.name == "Cart" and struct.doc == "A cart." and symbols["Cart.new"].exported and not symbols["Cart.hidden"].exported
    assert [(i.module, i.names) for i in rust.imports] == [("crate::util", ["slug", "fee"]), ("self::pricing", [])]
    java = extractors.extract("src/main/java/a/Service.java",
                              "package a;\nimport a.util.Helper;\n\npublic class Service extends Base {\n"
                              "    public int count(int n) throws Exception {\n        return Helper.compute(n);\n    }\n}\n")
    symbols = {s.qualname: s for s in java.symbols}
    assert symbols["Service"].exported and symbols["Service.count"].kind == "method" and symbols["Service.count"].end_line == 7
    assert ("Service.count", "compute", "Helper") in {(r.caller, r.callee, r.qualifier) for r in java.refs}
    ruby = extractors.extract("lib/shop/cart.rb", "require_relative 'price'\nmodule Shop\n  class Cart\n    def total\n"
                                                 "      sum_items(1)\n    end\n  end\nend\n")
    assert {s.qualname: (s.line, s.end_line) for s in ruby.symbols} == {
        "Shop": (2, 8), "Shop.Cart": (3, 7), "Shop.Cart.total": (4, 6)}
    c = extractors.extract("src/main.c", '#include "util.h"\n#include <stdio.h>\n\n'
                                         "static int helper(int x) { return x; }\n\nint main(void) {\n"
                                         '    printf("%d", helper(2)); /* helper(3) in a comment */\n    return 0;\n}\n')
    assert {s.name: s.exported for s in c.symbols} == {"helper": False, "main": True}
    assert [(i.module, i.system) for i in c.imports] == [("util.h", False), ("stdio.h", True)]
    assert [r.callee for r in c.refs if r.callee == "helper"] == ["helper"]          # the comment is not a call


def test_test_file_conventions():
    assert classify_test_file("tests/test_cart.py") == (True, "cart")
    assert classify_test_file("pkg/cart_test.go") == (True, "cart")
    assert classify_test_file("src/cart.spec.ts") == (True, "cart")
    assert classify_test_file("src/test/java/a/CartTest.java") == (True, "Cart")
    assert classify_test_file("spec/cart_spec.rb") == (True, "cart")
    assert classify_test_file("shop/cart.py") == (False, "")


# --------------------------------------------------------------------------- #
# Import resolution, callers / callees, test links
# --------------------------------------------------------------------------- #

def test_import_resolution_across_languages():
    table = PathTable(["shop/__init__.py", "shop/utils.py", "shop/cart.py", "src/app.ts", "src/lib/index.ts",
                       "src/util.js", "lib/lib.go", "lib/extra.go", "lib/lib_test.go", "crate/src/lib.rs",
                       "crate/src/util.rs", "crate/src/net/mod.rs", "inc/util.h", "src/main.c",
                       "src/main/java/a/util/Helper.java", "app/Util/Slug.php", "lib/shop/price.rb", "lib/shop/cart.rb"],
                      go_module="example.com/app")
    assert table.resolve("python", "shop/cart.py", "utils", "slugify", level=1) == ["shop/utils.py"]
    assert table.resolve("python", "tests/test_x.py", "shop.cart", "Cart") == ["shop/cart.py"]
    assert table.resolve("python", "tests/test_x.py", "shop", "utils") == ["shop/utils.py"]
    assert table.resolve("python", "x.py", "requests", "get") == []
    assert table.resolve("typescript", "src/app.ts", "./lib", "") == ["src/lib/index.ts"]
    assert table.resolve("typescript", "src/app.ts", "./util.js", "") == ["src/util.js"]
    assert table.resolve("javascript", "src/app.ts", "react", "") == []
    assert table.resolve("go", "main.go", "example.com/app/lib", "") == ["lib/extra.go", "lib/lib.go"]
    assert table.resolve("rust", "crate/src/lib.rs", "crate::util", "slug") == ["crate/src/util.rs"]
    assert table.resolve("rust", "crate/src/lib.rs", "self::net", "") == ["crate/src/net/mod.rs"]
    assert table.resolve("c", "src/main.c", "util.h", "") == ["inc/util.h"]
    assert table.resolve("java", "x/Main.java", "a.util", "Helper") == ["src/main/java/a/util/Helper.java"]
    assert table.resolve("php", "app/Http/User.php", "App\\Util", "Slug") == ["app/Util/Slug.php"]
    assert table.resolve("ruby", "lib/shop/cart.rb", "./price", "") == ["lib/shop/price.rb"]


def test_callers_callees_and_test_links(tmp_path, index_dir):
    root = write(tmp_path / "proj", SHOP)
    index = built(root, index_dir)
    stats = index.stats()
    assert stats["files"] == 7 and stats["resolved_refs"] >= 5
    links = {(r["test"], r["code"], r["reason"]) for r in index.query(
        "SELECT t.path AS test, f.path AS code, l.reason FROM test_links l JOIN files t ON t.id = l.test_file_id "
        "JOIN files f ON f.id = l.file_id")}
    assert ("tests/test_cart.py", "shop/cart.py", "import") in links
    assert ("tests/test_cart.py", "shop/cart.py", "call") in links            # Cart() and .total() resolved
    assert ("tests/test_utils.py", "shop/utils.py", "name") in links           # naming convention
    assert ("tests/test_flow.py", "shop/api.py", "call") in links              # api.handle via the module alias

    context = repo_index.related(index, symbols=["Cart.total"], hops=3)
    definitions = context.of_kind("definition")
    assert definitions[0].path == "shop/cart.py" and definitions[0].name == "Cart.total"
    callers = {(i.path, i.name) for i in context.of_kind("caller")}
    assert ("shop/cart.py", "checkout") in callers and ("shop/api.py", "handle") in callers   # 2 hops
    assert next(i for i in context.items if i.name == "checkout").score > next(i for i in context.items if i.name == "handle").score
    assert ("shop/cart.py", "Cart.price") in {(i.path, i.name) for i in context.of_kind("callee")}
    tests = [i.path for i in context.of_kind("test")]
    assert tests[0] == "tests/test_cart.py" and "tests/test_flow.py" in tests                 # direct, then 3 hops away


def test_git_cochange_and_churn(tmp_path, index_dir):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    root = write(tmp_path / "repo", {"a.py": "def a():\n    return 1\n", "b.py": "def b():\n    return 2\n",
                                     "c.py": "def c():\n    return 3\n"})
    env = {**os.environ, "GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "Ada",
           "GIT_COMMITTER_EMAIL": "a@x"}

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, env=env)

    git("init", "-q")
    git("add", ".")
    git("commit", "-q", "-m", "init")
    for n in range(3):                                         # a.py and b.py always change together
        write(root, {"a.py": f"def a():\n    return {n + 10}\n", "b.py": f"def b():\n    return {n + 20}\n"})
        git("commit", "-q", "-am", f"change {n}")
    write(root, {"c.py": "def c():\n    return 30\n"})
    git("commit", "-q", "-am", "only c")
    write(root, {"ignored.py": "def ignored():\n    pass\n", ".gitignore": "ignored.py\n"})
    index = built(root, index_dir)
    pairs = {(r["a"], r["b"]): r["count"] for r in index.query("SELECT a, b, count FROM cochange")}
    assert pairs[("a.py", "b.py")] == 4 and ("a.py", "c.py") in pairs and pairs[("a.py", "c.py")] < 4
    churn = {r["path"]: (r["churn"], json.loads(r["authors"] or "[]")) for r in index.query("SELECT path, churn, authors FROM files")}
    assert churn["a.py"] == (4, ["Ada"]) and churn["c.py"][0] == 2
    assert "ignored.py" not in churn                           # .gitignore respected (git ls-files)
    context = repo_index.related(index, files=["a.py"])
    cochanged = context.of_kind("cochange")
    assert cochanged[0].path == "b.py" and "4 commits" in cochanged[0].detail


# --------------------------------------------------------------------------- #
# Incremental updates, scale
# --------------------------------------------------------------------------- #

def test_incremental_update_after_edits_and_external_changes(tmp_path, index_dir):
    root = write(tmp_path / "proj", SHOP)
    index = built(root, index_dir)
    again = index.refresh()
    assert again["reindexed"] == 0 and again["added"] == 0                        # nothing changed: nothing re-read
    # CarlEgid's own edit: checkout now calls a new helper defined in a new module
    write(root, {"shop/fees.py": "def shipping_fee(total):\n    return 5\n",
                 "shop/cart.py": SHOP["shop/cart.py"].replace("from .utils import slugify\n",
                                                             "from .utils import slugify\nfrom .fees import shipping_fee\n")
                 .replace("    return cart.total()\n", "    return cart.total() + shipping_fee(cart.total())\n")})
    assert index.update_paths([root / "shop/cart.py", root / "shop/fees.py"]) == 2
    callers = repo_index.related(index, symbols=["shipping_fee"], hops=1).of_kind("caller")
    assert [(c.path, c.name) for c in callers] == [("shop/cart.py", "checkout")]
    # the callers in OTHER files of a re-indexed symbol stay resolved (symbol ids change on re-index)
    assert ("shop/api.py", "handle") in {(c.path, c.name) for c in repo_index.related(index, symbols=["checkout"]).of_kind("caller")}
    # External change (another editor): picked up by the sweep on query; deleted files disappear
    time.sleep(0.01)
    (root / "shop/fees.py").write_text("def shipping_cost(total):\n    return 5\n")
    (root / "shop/api.py").unlink()
    assert index.ensure_fresh(force=True)
    names = {r["name"] for r in index.query("SELECT name FROM symbols")}
    assert "shipping_cost" in names and "shipping_fee" not in names and "handle" not in names
    assert not index.query("SELECT * FROM refs r WHERE r.target_id IS NOT NULL AND r.target_id NOT IN (SELECT id FROM symbols)")


def test_ten_thousand_files_build_within_bounds(tmp_path, index_dir):
    root = tmp_path / "big"
    for i in range(10_000):
        folder = root / f"pkg{i // 200}"
        folder.mkdir(parents=True, exist_ok=True)
        if i % 2:
            (folder / f"mod{i}.py").write_text(
                f"from pkg{(i - 1) // 200}.mod{i - 1} import f{i - 1}\n\n\ndef f{i}(x):\n    return f{i - 1}(x) + 1\n")
        else:
            (folder / f"mod{i}.ts").write_text(f"export function f{i}(a: number): number {{ return a + {i}; }}\n")
    write(root, {"node_modules/dep/index.js": "function vendored() {}\n", "dist/bundle.min.js": "function x(){}\n"})
    started = time.monotonic()
    index = built(root, index_dir)
    elapsed = time.monotonic() - started
    assert elapsed < 90, elapsed                                       # typically a few seconds
    stats = index.stats()
    assert stats["files"] == 10_000 and stats["symbols"] == 10_000      # vendored / generated files skipped
    assert stats["resolved_refs"] == 5_000
    started = time.monotonic()
    assert index.refresh()["reindexed"] == 0
    assert time.monotonic() - started < max(5.0, elapsed / 2)           # an unchanged sweep is cheap
    (root / "pkg3/mod601.py").write_text("def f601(x):\n    return 0\n")
    started = time.monotonic()
    assert index.update_paths([root / "pkg3/mod601.py"]) == 1
    assert time.monotonic() - started < 5


def test_file_cap_and_vendored_dirs(tmp_path):
    root = write(tmp_path / "w", {"a.py": "", "b.py": "", "vendor/x.go": "", "third_party/y.py": "", "gen/m_pb2.py": "",
                                  "web/app.min.js": "", ".hidden/z.py": "", "skip/me.py": "", ".gitignore": "skip/\n",
                                  "README.md": ""})
    files, truncated = list_source_files(root, 10)
    assert files == ["a.py", "b.py"] and not truncated
    files, truncated = list_source_files(root, 1)
    assert files == ["a.py"] and truncated


# --------------------------------------------------------------------------- #
# Retrieval, duplicate note, consumers
# --------------------------------------------------------------------------- #

def test_ranked_retrieval_for_a_request(tmp_path, index_dir):
    root = write(tmp_path / "proj", SHOP)
    index = built(root, index_dir)
    context = repo_index.related(index, query="The slugify helper breaks on accented titles, fix it")
    assert context.items[0].kind == "definition" and context.items[0].path == "shop/utils.py"
    scores = context.file_scores()
    assert scores["shop/utils.py"] > scores.get("shop/cart.py", 0) > scores.get("tests/test_flow.py", 0)
    assert ("shop/cart.py", "Cart.label") in {(i.path, i.name) for i in context.of_kind("caller")}
    assert "Definitions:" in context.format() and "shop/utils.py:4" in context.format()
    hints = repo_index.explorer_hints(root, "where is the cart total computed?")
    assert "repository index" in hints and "shop/cart.py" in hints


def test_duplicate_helper_note_once_per_symbol(tmp_path, index_dir):
    root = write(tmp_path / "proj", SHOP)
    index = built(root, index_dir)
    before = (root / "shop/api.py").read_text()
    after = before + ('\n\ndef make_slug(title):\n    """Convert a title to a URL slug."""\n    return title.lower()\n\n\n'
                      "def render_invoice(order):\n    return str(order)\n")
    (root / "shop/api.py").write_text(after)
    index.update_paths([root / "shop/api.py"])
    note = duplicate_note(index, "shop/api.py", before, after, "chat-1")
    assert note.startswith("[Search before writing]") and "shop.utils.slugify (shop/utils.py:4)" in note
    assert "render_invoice" not in note                                    # nothing similar exists
    assert duplicate_note(index, "shop/api.py", before, after, "chat-1") == ""      # once per symbol
    assert duplicate_note(index, "shop/api.py", before, after, "chat-2")            # per conversation
    # an override / a common name is not a duplicate; a plainly different helper neither
    assert similarity(extractors.SymbolFact("compute_tax", "function", 1, 1), "slugify", "def slugify(text)", "") < 0.6
    assert similarity(extractors.SymbolFact("slugify_title", "function", 1, 1), "slugify", "def slugify(text)", "") >= 0.62


def test_repo_map_impact_and_ripple_use_the_index(tmp_path, index_dir):
    from engine.coding.analysis.code_map import repo_map
    from engine.coding.analysis.ripple import TESTS, FileChange, detect_ripple
    from engine.coding.verification.impact import select_tests

    files = dict(SHOP)
    files["tests/conftest.py"] = "import pytest\nfrom shop.utils import slugify\n\n\n@pytest.fixture\ndef slug():\n    return slugify\n"
    files["tests/test_dynamic.py"] = ("import importlib\n\n\ndef test_dyn():\n"
                                      "    mod = importlib.import_module('shop.cart')\n    assert checkout(mod.Cart()) == 0\n")
    root = write(tmp_path / "proj", files)
    # without an index: the legacy behaviour (API unchanged)
    legacy = select_tests(root, ["shop/cart.py"], "pytest")
    assert "tests/test_dynamic.py" not in legacy.files
    index = built(root, index_dir)
    mapped = repo_map(root, "Cart.total returns the wrong amount")
    assert mapped.startswith("## Project map") and mapped.index("shop/cart.py") < mapped.index("tests/test_cart.py")
    assert "def total(self) -> float" in mapped
    selection = select_tests(root, ["shop/cart.py"], "pytest")
    assert "tests/test_cart.py" in selection.files and "tests/test_flow.py" in selection.files
    assert selection.reasons["tests/test_dynamic.py"] == "calls checkout (shop/cart.py)"     # found by the index only
    # ripple: a plain-word name ("total") is matched by the resolved calls, not by every test saying "total"
    write(root, {"tests/test_words.py": "def test_words():\n    total = 3\n    assert total\n"})
    index.refresh()
    before = files["shop/cart.py"]
    after = before.replace("    def total(self) -> float:\n        return sum(self.price(i) for i in self.items)\n",
                           "    def total(self, tax=0) -> float:\n        return sum(self.price(i) for i in self.items) + tax\n")
    (root / "shop/cart.py").write_text(after)
    report = detect_ripple(root, [FileChange("shop/cart.py", before, after)])
    test_items = [item for item in report.items if item.kind == TESTS]
    assert test_items and all("tests/test_words.py" not in item.files for item in test_items)
    assert any("tests/test_cart.py" in item.files for item in test_items)


def test_find_related_tool_and_write_hook(services, tmp_path, index_dir):
    from engine.tools.framework.base import ToolContext
    from engine.tools.files.edit import EditFileTool
    from engine.tools.code.related import FindRelatedTool

    root = write(tmp_path / "proj", SHOP)
    index_dir.append(root)

    async def emit(event):
        pass

    context = ToolContext(conversation_id="chat-tool", model_name="m", services=services, emit=emit, project_root=root)
    result = asyncio.run(FindRelatedTool().run({"target": "slugify"}, context))
    assert result.ok and "shop/utils.py:4" in result.output and "Callers:" in result.output
    by_file = asyncio.run(FindRelatedTool().run({"target": "shop/cart.py"}, context))
    assert "tests/test_cart.py" in by_file.output and "shop/api.py" in by_file.output
    assert services.tools.get("find_related") is not None and services.settings.agent.permissions["find_related"] == "auto"
    # edit_file: the result carries the note; the index sees the new function at once
    path = root / "shop/api.py"
    services.file_reads.record("chat-tool", path, path.read_bytes())
    edited = asyncio.run(EditFileTool().run({
        "path": "shop/api.py", "old_text": "def handle(request):",
        "new_text": "def to_slug(value):\n    return value.lower().replace(' ', '-')\n\n\ndef handle(request):"}, context))
    assert edited.ok and "[Search before writing]" in edited.output and "shop.utils.slugify" in edited.output
    assert repo_index.get_index(root).query("SELECT 1 FROM symbols WHERE name = 'to_slug'")


# --------------------------------------------------------------------------- #
# MULTI-TURN: the note through the real chat runner (fake model)
# --------------------------------------------------------------------------- #

def test_multi_turn_chat_duplicate_note_through_the_chat_runner(services, tmp_path, index_dir):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, offline_runner, write_call

    project = write(tmp_path / "shop_project", SHOP)
    index_dir.append(project)
    runner, fake = offline_runner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    views = 'from shop.cart import Cart\n\n\ndef make_slug(title):\n    """Title to URL slug."""\n    return title.lower()\n'
    first = "Add a make_slug function to shop/views.py in the project that turns a page title into a URL slug."
    second = "Now add a page_title function to shop/views.py too, keep make_slug as it is."

    def read_call(path):
        return {"message": {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": path}}}]},
                "done": True}

    async def scenario():
        fake.scripts = [write_call("shop/views.py", views),
                        {"message": {"content": "Done: make_slug added."}, "done": True}]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en", verification="light")))
        calls_before = len(fake.calls)
        fake.scripts = [read_call("shop/views.py"),
                        write_call("shop/views.py", views + "\n\ndef page_title(cart):\n    return 'Cart'\n"),
                        {"message": {"content": "Done: page_title added."}, "done": True}]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]

    def tool_messages(calls):
        return [str(m.get("content")) for call in calls for m in call if m.get("role") == "tool"]

    first_turn = tool_messages(fake.calls[:calls_before])
    notes = [t for t in first_turn if "[Search before writing]" in t]
    assert notes and "make_slug" in notes[0] and "shop.utils.slugify (shop/utils.py:4)" in notes[0]
    # Turn 2: the chat goes on (history with the noted tool result), the note is not repeated for make_slug
    second_turn = tool_messages(fake.calls[calls_before:])
    assert second_turn and not any("[Search before writing]" in t and "make_slug" in t
                                   for t in second_turn if t not in first_turn)
    assert "def page_title" in (project / "shop/views.py").read_text()
    user_texts = [str(m["content"]) for m in fake.calls[-1] if m["role"] == "user"]
    assert any(first in t for t in user_texts) and any(second in t for t in user_texts)
    assert repo_index.get_index(project).query("SELECT 1 FROM symbols WHERE name = 'page_title'")


def test_index_of_an_earlier_session_is_used_and_caught_up(tmp_path, index_dir):
    root = write(tmp_path / "proj", SHOP)
    built(root, index_dir)
    repo_index.forget(root)                                    # new process: only the database on disk
    write(root, {"shop/extra.py": "def extra_helper():\n    return 1\n"})
    index = repo_index.ready_index(root, wait_s=0)
    assert index is not None and index.complete                # usable at once (previous complete state)
    assert repo_index.wait_for_build(root, 30)                 # catch-up sweep in the background
    assert index.query("SELECT 1 FROM symbols WHERE name = 'extra_helper'")
    assert repo_index.existing_index(root) is index


def test_the_same_import_in_two_sub_projects_resolves_to_each_ones_module(tmp_path, index_dir):
    # review 2026-10-29: the resolution cache ignored the importer, so b/app.py got a/utils.py
    root = write(tmp_path / "mono", {"a/app.py": "from utils import helper\n", "a/utils.py": "def helper():\n    pass\n",
                                     "b/app.py": "from utils import helper\n", "b/utils.py": "def helper():\n    pass\n"})
    index = built(root, index_dir)
    rows = {(r["importer"], r["target"]) for r in index.query(
        "SELECT f.path AS importer, t.path AS target FROM imports i JOIN files f ON f.id = i.file_id "
        "JOIN files t ON t.id = i.target_file_id")}
    assert rows == {("a/app.py", "a/utils.py"), ("b/app.py", "b/utils.py")}
