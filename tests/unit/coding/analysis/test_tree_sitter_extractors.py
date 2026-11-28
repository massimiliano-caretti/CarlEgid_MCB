"""
Tree-sitter extractors of the repository index for Go, Rust, Java, Kotlin, C#, C, C++, PHP and Ruby
(engine/coding/repo_index/extractors.py), grammar detection across providers (engine/coding/analysis/tree_sitter_grammars.py)
and the edit guard using the same grammars. Every test that needs a grammar skips when none is installed; the
regex fallback is tested with the grammars hidden.
"""

from __future__ import annotations

import types

import pytest

from engine.coding.workspace import edit_guard
from engine.coding.analysis import tree_sitter_grammars
from engine.coding.repo_index import extractors

SOURCES = {
    "go": ("srv/server.go", 'package srv\n\nimport (\n\t"fmt"\n\tm "example.com/app/lib"\n)\n\n'
                            "// Server handles requests.\ntype Server struct {\n\tport int\n}\n\n"
                            "func (s *Server) Run() error {\n\tfmt.Println(m.Helper(s.port))\n\treturn nil\n}\n\n"
                            "func newServer() *Server {\n\t// helper(1) in a comment\n\treturn &Server{}\n}\n"),
    "rust": ("src/cart.rs", "use crate::util::{slug, fee};\nmod pricing;\n\n/// A cart.\npub struct Cart { n: i32 }\n\n"
                            "pub trait Priced { fn price(&self) -> i32; }\n\n"
                            "impl Priced for Cart {\n    fn price(&self) -> i32 {\n        slug(self.n)\n    }\n}\n"),
    "java": ("src/main/java/a/Service.java",
             "package a;\nimport a.util.Helper;\n\n/** Counts things. */\npublic class Service extends Base {\n"
             "    @Override\n    public int count(int n) {\n        return Helper.compute(n) + new Box().size();\n    }\n"
             "    private void hidden() { }\n}\n"),
    "kotlin": ("src/Cart.kt", "package shop\nimport shop.util.slug\n\n/** A cart. */\nclass Cart(val n: Int) : Base() {\n"
                              "    fun total(): Int {\n        return slug(n)\n    }\n}\n\nfun helper(): Int = 1\n"),
    "csharp": ("src/Cart.cs", "using System.Linq;\nnamespace Shop {\n  public class Cart : Base {\n"
                              "    public int Total() {\n      return Helper(1) + new Item().Price();\n    }\n"
                              "    private static int Helper(int x) => x;\n  }\n}\n"),
    "c": ("src/main.c", '#include "util.h"\n#include <stdio.h>\n\n/* Adds one. */\nstatic int helper(int x) {\n    return x + 1;\n}\n\n'
                        'int main(void) {\n    printf("%d", helper(2)); /* helper(3) in a comment */\n    return 0;\n}\n'),
    "cpp": ("src/cart.cpp", '#include "cart.h"\nnamespace shop {\nclass Cart : public Base {\n public:\n'
                            "  int total() const {\n    return helper(1);\n  }\n};\n"
                            "void Cart::add(int x) {\n  items_.push_back(x);\n}\n}\n"),
    "php": ("app/Cart.php", "<?php\nnamespace App;\nuse App\\Util\\Slug;\n\n/** A cart. */\nclass Cart extends Base {\n"
                            "    public function total($items) {\n        return Slug::make(count($items));\n    }\n"
                            "    private function hidden() {}\n}\n"),
    "ruby": ("lib/shop/cart.rb", "require_relative 'price'\nmodule Shop\n  # A cart.\n  class Cart < Base\n    def total\n"
                                 "      sum_items(1)\n    end\n  end\nend\n"),
}


def needs(language: str) -> None:
    if not extractors.tree_sitter_available(language):
        pytest.skip(f"no tree-sitter grammar for {language} on this machine")


def facts_of(language: str, tree_sitter: bool = True) -> extractors.FileFacts:
    path, text = SOURCES[language]
    return extractors.extract(path, text, use_tree_sitter=tree_sitter)


def by_qualname(facts) -> dict:
    return {symbol.qualname: symbol for symbol in facts.symbols}


def calls(facts) -> set[tuple[str, str, str]]:
    return {(r.caller, r.callee, r.qualifier) for r in facts.refs if r.kind == "call"}


def inherits(facts) -> set[tuple[str, str]]:
    return {(r.caller, r.callee) for r in facts.refs if r.kind == "inherit"}


def test_go():
    needs("go")
    facts = facts_of("go")
    assert facts.source == "treesitter"
    symbols = by_qualname(facts)
    assert symbols["Server"].kind == "struct" and symbols["Server"].doc == "Server handles requests."
    assert (symbols["Server.Run"].kind, symbols["Server.Run"].line, symbols["Server.Run"].end_line) == ("method", 13, 16)
    assert symbols["Server.Run"].exported and not symbols["newServer"].exported
    assert [i.module for i in facts.imports] == ["fmt", "example.com/app/lib"]
    assert ("Server.Run", "Helper", "m") in calls(facts) and ("Server.Run", "Println", "fmt") in calls(facts)
    assert ("newServer", "Server", "") in calls(facts)                       # composite literal = instantiation
    assert not any(r.callee == "helper" for r in facts.refs)                  # comments are not code


def test_rust():
    needs("rust")
    facts = facts_of("rust")
    symbols = by_qualname(facts)
    struct = next(s for s in facts.symbols if s.kind == "struct")
    assert struct.name == "Cart" and struct.doc == "A cart." and struct.exported
    assert symbols["Priced"].kind == "trait"
    assert (symbols["Cart.price"].kind, symbols["Cart.price"].line, symbols["Cart.price"].end_line) == ("method", 10, 12)
    assert [(i.module, i.names) for i in facts.imports] == [("crate::util", ["slug", "fee"]), ("self::pricing", [])]
    assert ("Cart.price", "slug", "") in calls(facts)
    assert ("Cart", "Priced") in inherits(facts)


def test_java():
    needs("java")
    facts = facts_of("java")
    symbols = by_qualname(facts)
    assert symbols["Service"].exported and symbols["Service"].doc == "Counts things."
    count = symbols["Service.count"]
    assert (count.kind, count.line, count.end_line, count.exported) == ("method", 7, 9, True)   # @Override line before
    assert not symbols["Service.hidden"].exported
    assert [(i.module, i.names) for i in facts.imports] == [("a.util", ["Helper"])]
    assert {("Service.count", "compute", "Helper"), ("Service.count", "Box", "")} <= calls(facts)
    assert ("Service", "Base") in inherits(facts)


def test_kotlin():
    needs("kotlin")
    facts = facts_of("kotlin")
    symbols = by_qualname(facts)
    assert symbols["Cart"].kind == "class" and symbols["Cart"].doc == "A cart."
    assert (symbols["Cart.total"].kind, symbols["Cart.total"].end_line) == ("method", 8)
    assert symbols["helper"].kind == "function"
    assert [(i.module, i.names) for i in facts.imports] == [("shop.util", ["slug"])]
    assert ("Cart.total", "slug", "") in calls(facts) and ("Cart", "Base") in inherits(facts)


def test_csharp():
    needs("csharp")
    facts = facts_of("csharp")
    symbols = by_qualname(facts)
    assert symbols["Cart"].exported and symbols["Cart.Total"].exported and not symbols["Cart.Helper"].exported
    assert (symbols["Cart.Total"].line, symbols["Cart.Total"].end_line) == (4, 6)
    assert [i.module for i in facts.imports] == ["System.Linq"]
    assert {("Cart.Total", "Helper", ""), ("Cart.Total", "Price", "Item"), ("Cart.Total", "Item", "")} <= calls(facts)
    assert ("Cart", "Base") in inherits(facts)


def test_c():
    needs("c")
    facts = facts_of("c")
    assert {s.name: s.exported for s in facts.symbols} == {"helper": False, "main": True}
    helper = by_qualname(facts)["helper"]
    assert (helper.line, helper.end_line, helper.doc) == (5, 7, "Adds one.")
    assert sorted((i.module, i.system) for i in facts.imports) == [("stdio.h", True), ("util.h", False)]
    assert [r.callee for r in facts.refs if r.callee == "helper"] == ["helper"]      # not the one in the comment


def test_cpp():
    needs("cpp")
    facts = facts_of("cpp")
    symbols = by_qualname(facts)
    assert symbols["shop.Cart"].kind == "class" and symbols["shop.Cart.total"].kind == "method"
    assert symbols["Cart.add"].kind == "method" and symbols["Cart.add"].container == "Cart"   # out-of-class definition
    assert ("shop.Cart.total", "helper", "") in calls(facts) and ("Cart.add", "push_back", "items_") in calls(facts)
    assert ("shop.Cart", "Base") in inherits(facts)


def test_php():
    needs("php")
    facts = facts_of("php")
    symbols = by_qualname(facts)
    assert symbols["Cart"].doc == "A cart." and symbols["Cart.total"].exported and not symbols["Cart.hidden"].exported
    assert [(i.module, i.names) for i in facts.imports] == [("App\\Util", ["Slug"])]
    assert {("Cart.total", "make", "Slug"), ("Cart.total", "count", "")} <= calls(facts)
    assert ("Cart", "Base") in inherits(facts)


def test_ruby():
    needs("ruby")
    facts = facts_of("ruby")
    assert {s.qualname: (s.line, s.end_line) for s in facts.symbols} == {
        "Shop": (2, 9), "Shop.Cart": (4, 8), "Shop.Cart.total": (5, 7)}
    assert by_qualname(facts)["Shop.Cart"].doc == "A cart."
    assert [i.module for i in facts.imports] == ["./price"]
    assert ("Shop.Cart.total", "sum_items", "") in calls(facts)
    assert not any(r.callee == "require_relative" for r in facts.refs)       # an import, not a call
    assert ("Shop.Cart", "Base") in inherits(facts)


@pytest.mark.parametrize("language", sorted(SOURCES))
def test_regex_fallback_without_grammars(language, monkeypatch):
    """No grammar (or use_tree_sitter off): the regex extractor answers with the same kind of facts."""
    monkeypatch.setattr(tree_sitter_grammars, "available", lambda name: False)
    facts = facts_of(language)
    assert facts.source == "regex" and facts.symbols
    assert facts_of(language, tree_sitter=False).source == "regex"


@pytest.mark.parametrize("language", sorted(SOURCES))
def test_tree_sitter_failure_falls_back_to_regex(language, monkeypatch):
    needs(language)
    monkeypatch.setattr(extractors.tree_sitter_generic, "_tree_sitter_generic", lambda text, lang: (_ for _ in ()).throw(ValueError("x")))
    assert facts_of(language).source == "regex"


def test_never_raises_on_broken_code():
    needs("go")
    facts = extractors.extract("a.go", "package a\n\nfunc ok() {}\n\nfunc (( {{{ broken\n")
    assert facts.source == "treesitter" and any(s.name == "ok" for s in facts.symbols)


# --------------------------------------------------------------------------- #
# Grammar detection across providers
# --------------------------------------------------------------------------- #

@pytest.fixture
def fresh_grammars():
    tree_sitter_grammars.reset()
    yield tree_sitter_grammars
    tree_sitter_grammars.reset()


def test_language_pack_with_downloads_uses_only_downloaded_grammars(fresh_grammars, monkeypatch):
    pack = types.SimpleNamespace(downloaded_languages=lambda: ["go", "rust"])
    real_import = tree_sitter_grammars.importlib.import_module
    monkeypatch.setattr(tree_sitter_grammars.importlib, "import_module",
                        lambda name: pack if name == "tree_sitter_language_pack" else real_import(name))
    monkeypatch.setattr(tree_sitter_grammars, "_individual_languages", lambda: {})
    monkeypatch.setattr(tree_sitter_grammars, "_legacy_languages", lambda: {})
    assert fresh_grammars.available("go") and fresh_grammars.available("rust")
    assert not fresh_grammars.available("java")                        # would be a download: never used
    assert fresh_grammars.available_languages() == frozenset({"go", "rust"})


def test_individual_packages_and_legacy_bundle(fresh_grammars, monkeypatch):
    monkeypatch.setattr(tree_sitter_grammars, "_pack_languages", lambda: {})
    monkeypatch.setattr(tree_sitter_grammars, "_individual_languages", lambda: {"java": "package"})
    monkeypatch.setattr(tree_sitter_grammars, "_legacy_languages", lambda: {})
    assert fresh_grammars.available("java") and not fresh_grammars.available("go")
    fresh_grammars.reset()
    monkeypatch.setattr(tree_sitter_grammars, "_legacy_languages", lambda: {tree_sitter_grammars.WILDCARD: "legacy"})
    assert fresh_grammars.available("go") and "csharp" in fresh_grammars.available_languages()
    assert fresh_grammars._providers_for("java") == ["package", "legacy"]


def test_individual_package_parser(fresh_grammars, monkeypatch):
    """A tree_sitter_<lang> package is loaded through the tree_sitter binding (Language(pointer) -> Parser)."""
    made = {}

    class FakeLanguage:
        def __init__(self, pointer):
            made["pointer"] = pointer

    class FakeParser:
        def __init__(self, language):
            made["language"] = language

    fake_binding = types.SimpleNamespace(Language=FakeLanguage, Parser=FakeParser)
    fake_go = types.SimpleNamespace(language=lambda: "go-pointer")
    real_import = tree_sitter_grammars.importlib.import_module
    monkeypatch.setitem(__import__("sys").modules, "tree_sitter", fake_binding)
    monkeypatch.setattr(tree_sitter_grammars.importlib, "import_module",
                        lambda name: fake_go if name == "tree_sitter_go" else real_import(name))
    monkeypatch.setattr(tree_sitter_grammars, "_pack_languages", lambda: {})
    monkeypatch.setattr(tree_sitter_grammars, "_individual_languages", lambda: {"go": "package"})
    monkeypatch.setattr(tree_sitter_grammars, "_legacy_languages", lambda: {})
    assert isinstance(fresh_grammars.parser("go"), FakeParser) and made["pointer"] == "go-pointer"


def test_no_provider_means_no_parser(fresh_grammars, monkeypatch):
    for name in ("_pack_languages", "_individual_languages", "_legacy_languages"):
        monkeypatch.setattr(tree_sitter_grammars, name, lambda: {})
    assert fresh_grammars.parser("go") is None and not fresh_grammars.available("go")
    assert edit_guard.check_syntax("a.go", "package a\nfunc (( {\n") is None or \
        edit_guard.check_syntax("a.go", "package a\nfunc (( {\n").parser == "gofmt -e"     # command-line checker only


# --------------------------------------------------------------------------- #
# Edit guard with the same grammars
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("language,name,before,broken", [
    ("kotlin", "Cart.kt", "class Cart {\n    fun total(): Int = 1\n}\n", "class Cart {\n    fun total(: Int = 1\n}\n"),
    ("csharp", "Cart.cs", "class Cart { int Total() { return 1; } }\n", "class Cart { int Total() { return 1; }\n"),
    ("ruby", "cart.rb", "class Cart\n  def total\n    1\n  end\nend\n", "class Cart\n  def total(\n    1\n  end\nend\n"),
])
def test_edit_guard_uses_the_shared_grammars(language, name, before, broken, tmp_path):
    if language not in edit_guard.available_grammars():
        pytest.skip(f"no tree-sitter grammar for {language}")
    assert edit_guard.check_edit(tmp_path / name, before, before.replace("1", "2")) is None
    refusal = edit_guard.check_edit(tmp_path / name, before, broken)
    assert refusal and f"tree-sitter {language}" in refusal and "not applied" in refusal
