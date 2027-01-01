"""
Tests of the structure assists (engine/coding/assist): signature watch with call sites, dependency card,
project-style formatting of the turn-written lines, and the replace_symbol tool.
"""

import asyncio
from pathlib import Path

from engine.coding.assist.auto_format import FormatReport, Formatter, apply_turn_hunks, format_turn, turn_lines
from engine.coding.assist.dependency_card import DependencyCardTracker, dependency_card
from engine.coding.assist.signature_watch import CallSiteTracker, call_sites, changed_signatures


def make_context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


PARSE_BEFORE = "def parse(text, strict=False):\n    return text\n\n\ndef _helper(a):\n    return a\n"
PARSE_AFTER = "def parse(text, *, strict, encoding='utf-8'):\n    return text\n\n\ndef _helper(a, b):\n    return a\n"


# --------------------------------------------------------------------------- #
# Signature watch
# --------------------------------------------------------------------------- #

def test_python_signature_changes():
    changes = changed_signatures("lib.py", PARSE_BEFORE, PARSE_AFTER)
    assert [c.name for c in changes] == ["parse"]                         # private _helper ignored
    reasons = " ".join(changes[0].reasons)
    assert "strict is now required" in reasons and "keyword-only" in reasons
    # a new parameter with a default is compatible; removal and reordering are not
    assert not changed_signatures("a.py", "def f(a):\n    pass\n", "def f(a, b=1):\n    pass\n")
    assert changed_signatures("a.py", "def f(a, b):\n    pass\n", "def f(b, a):\n    pass\n")[0].reasons == \
        ["positional parameters reordered"]
    removed = changed_signatures("a.py", "def f(a):\n    pass\n", "x = 1\n")
    assert removed[0].kind == "removed"
    # a rename (same parameters under another name) is left to the refactor tool
    assert not changed_signatures("a.py", "def f(a):\n    pass\n", "def g(a):\n    pass\n")
    # methods drop self; constructors follow __init__
    method = changed_signatures("a.py", "class C:\n    def __init__(self, x):\n        pass\n    def m(self, a):\n        pass\n",
                                "class C:\n    def __init__(self, x, y):\n        pass\n    def m(self):\n        pass\n")
    assert {c.name for c in method} == {"C", "C.m"}
    assert next(c for c in method if c.name == "C.m").old.display == "m(a)"


def test_js_signature_change():
    before = "export function add(a, b) { return a + b }\nexport const mul = (a, b = 2) => a * b\n"
    after = "export function add(a, b, c) { return a + b + c }\nexport const mul = (a, b = 2, c = 3) => a * b\n"
    changes = changed_signatures("math.ts", before, after)
    assert [c.name for c in changes] == ["add"]
    assert "more required" in changes[0].reasons[0]


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pkg" / "lib.py").write_text(PARSE_AFTER)
    (root / "pkg" / "app.py").write_text(
        "from pkg.lib import parse\n\n\ndef load(raw):\n    first = parse(raw, True)\n"
        "    second = parse(raw, strict=True)\n    return parse(\n        raw,\n        strict=False)\n")
    (root / "tests" / "test_lib.py").write_text("from pkg.lib import parse\n\nparse('x', True)\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "dep.py").write_text("parse('x', True)\n")
    return root


def test_call_sites_found_by_search(tmp_path):
    root = _project(tmp_path)
    change = changed_signatures(root / "pkg" / "lib.py", PARSE_BEFORE, PARSE_AFTER)[0]
    sites = call_sites(root, change, exclude=set())
    # only the incompatible call; tests (ripple's job) and vendored code are skipped; calls that fit are not reported
    assert [(site.rel, site.line) for site in sites] == [("pkg/app.py", 5)]
    assert "parse(raw, True)" in sites[0].text
    assert call_sites(root, change, exclude={root / "pkg" / "app.py"}) == []


def test_call_sites_from_repository_index(tmp_path):
    from engine.coding import repo_index

    root = _project(tmp_path)
    index = repo_index.get_index(root)
    assert index is not None
    try:
        index.refresh()
        change = changed_signatures(root / "pkg" / "lib.py", PARSE_BEFORE, PARSE_AFTER)[0]
        (root / "pkg" / "late.py").write_text("from pkg.lib import parse\n\nparse('z', False)\n")   # not indexed
        sites = call_sites(root, change)
        assert [(site.rel, site.line) for site in sites] == [("pkg/app.py", 5)]    # candidates come from the index
    finally:
        repo_index.forget(root)


def test_tracker_resolves_site_after_caller_edit(tmp_path):
    root = _project(tmp_path)
    tracker = CallSiteTracker(root)
    note = tracker.on_edit(root / "pkg" / "lib.py", PARSE_BEFORE, PARSE_AFTER)
    assert "parse(text, strict=False) -> parse(text, *, strict, encoding='utf-8')" in note
    assert "pkg/app.py:5" in note
    assert "pkg/app.py:5" in tracker.pending_note()
    caller = root / "pkg" / "app.py"
    old = caller.read_text()
    new = old.replace("parse(raw, True)", "parse(raw, strict=True)")
    caller.write_text(new)
    assert "1 fixed, none left" in tracker.on_edit(caller, old, new)
    assert tracker.pending_note() == ""


def test_tracker_drops_watch_when_signature_restored(tmp_path):
    root = _project(tmp_path)
    tracker = CallSiteTracker(root)
    lib = root / "pkg" / "lib.py"
    assert tracker.on_edit(lib, PARSE_BEFORE, PARSE_AFTER)
    lib.write_text(PARSE_BEFORE)
    assert "compatible again" in tracker.on_edit(lib, PARSE_AFTER, PARSE_BEFORE)
    assert tracker.pending_note() == ""


# --------------------------------------------------------------------------- #
# Dependency card
# --------------------------------------------------------------------------- #

def test_dependency_card_content(tmp_path):
    root = tmp_path / "shop_project"
    (root / "shop").mkdir(parents=True)
    (root / "shop" / "__init__.py").write_text("")
    (root / "shop" / "models.py").write_text(
        "from dataclasses import dataclass\n\n\n@dataclass\nclass Cart:\n    items: list\n    owner: str = ''\n\n\n"
        "def apply_discount(cart: Cart, code: str, rate: float = 0.1) -> float:\n    return 1.0\n")
    before = ("from shop.models import Cart, apply_discount\n\n\ndef checkout(cart: Cart):\n    return 1\n\n\n"
              "def run():\n    return checkout(Cart([]))\n")
    after = before.replace("    return 1\n", "    total = apply_discount(cart, 'X')\n    return total\n")
    service = root / "shop" / "service.py"
    service.write_text(after)
    seen: set[str] = set()
    card = dependency_card(root, service, before, after, seen)
    assert "Dependency card of checkout (shop/service.py:4)" in card
    assert "apply_discount(cart: Cart, code: str, rate: float=0.1) -> float [shop/models.py:10]" in card
    assert "shop/service.py:10 in run: return checkout(Cart([]))" in card
    assert "Cart fields (shop/models.py:5): items: list, owner: str" in card
    assert len(card) <= 800
    assert dependency_card(root, service, before, after, seen) == ""            # once per function per turn
    tracker = DependencyCardTracker(root, budget_chars=120)
    assert len(tracker.on_edit(service, before, after)) <= 120


# --------------------------------------------------------------------------- #
# Auto format
# --------------------------------------------------------------------------- #

def _fake_formatter(argv, text, cwd, timeout):
    """'Formats' by normalising quotes and spaces after commas on every line."""
    return 0, "".join(line.replace("'", '"').replace(",", ", ").replace(",  ", ", ")
                      for line in text.splitlines(keepends=True)), ""


def test_auto_format_only_touches_turn_lines(tmp_path):
    root = tmp_path / "fmt"
    root.mkdir()
    original = "LEGACY = {'a':1,'b':2}\n\n\ndef f():\n    return 'x'\n"
    current = original + "\n\ndef g(a,b):\n    return {'b':a}\n"
    target = root / "m.py"
    target.write_text(current)
    recorded = []
    formatter = Formatter("fake", ("fake",), (".py",))
    report = format_turn(root, [(target, original)], runner=_fake_formatter, formatters={".py": formatter},
                         record_version=lambda path, data: recorded.append((path, data)))
    text = target.read_text()
    assert "LEGACY = {'a':1,'b':2}" in text and "return 'x'" in text          # legacy lines untouched
    assert 'def g(a, b):' in text and 'return {"b":a}' in text
    assert report.formatted == [("m.py", 2)] and recorded and recorded[0][1] == text.encode()
    assert "Formatted with fake (project style): m.py (2 lines)" in report.note()
    # a file whose only formatter changes are in legacy lines is skipped with the reason
    other = root / "n.py"
    other.write_text("A = {'a':1}\nB = 2\n")
    skipped = format_turn(root, [(other, "A = {'a':1}\nB = 1\n")], runner=_fake_formatter, formatters={".py": formatter})
    assert not skipped.formatted and "not written in this turn" in skipped.skipped[0][1]
    assert other.read_text() == "A = {'a':1}\nB = 2\n"
    # a new file is all turn-written; formatter failures and stale files are reported, never raised
    new = root / "new.py"
    new.write_text("X = ['a','b']\n")
    assert format_turn(root, [(new, None)], runner=_fake_formatter, formatters={".py": formatter}).formatted
    failing = format_turn(root, [(target, original)], runner=lambda *a: (1, "", "boom"), formatters={".py": formatter})
    assert failing.skipped == [("m.py", "fake failed: boom")]
    stale = format_turn(root, [(target, original)], runner=_fake_formatter, formatters={".py": formatter},
                        is_stale=lambda path: "changed")
    assert stale.skipped[0][1] == "changed outside this chat"
    assert FormatReport().note() == ""


def test_turn_hunks_helpers():
    current = ["a\n", "b\n", "c\n"]
    assert turn_lines(None, current) == {0, 1, 2}
    assert turn_lines("a\nc\n", current) == {1}
    # a hunk spanning a legacy line is skipped whole; a hunk inside the turn lines is applied
    assert apply_turn_hunks(current, ["A\n", "B\n", "c\n"], {1}) == (current, 0, 1)
    assert apply_turn_hunks(current, ["a\n", "B\n", "c\n"], {1}) == (["a\n", "B\n", "c\n"], 1, 0)


def test_detect_formatters_reads_project_config(tmp_path, monkeypatch):
    from engine.coding.assist import auto_format

    monkeypatch.setattr(auto_format.shutil, "which", lambda name: f"/usr/bin/{name}" if name in ("black", "gofmt") else None)
    (tmp_path / "pyproject.toml").write_text("[tool.black]\nline-length = 100\n")
    found = auto_format.detect_formatters(tmp_path)
    assert found[".py"].name == "black" and found[".go"].name == "gofmt"
    assert ".ts" not in found                                                   # no prettier configured
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    assert ".py" not in auto_format.detect_formatters(tmp_path)                # no formatter declared: nothing


# --------------------------------------------------------------------------- #
# replace_symbol
# --------------------------------------------------------------------------- #

SOURCE = '''import functools


@functools.lru_cache(maxsize=None)
def area(r):
    return 3.14 * r * r


class Shape:
    def area(self):
        return 0

    def name(self):
        return "shape"


class Square(Shape):
    def area(self):
        return 1
'''


def _symbol_setup(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    root = tmp_path / "symbols"
    root.mkdir()
    (root / "geo.py").write_text(SOURCE)
    context = make_context(services, project_root=root)
    assert run(ReadFileTool(), {"path": "geo.py"}, context).ok
    return root, context


def test_replace_symbol_decorated_function_and_method(services, tmp_path):
    from engine.tools.files.files import ReadFileTool
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    root, context = _symbol_setup(services, tmp_path)
    tool = ReplaceSymbolTool()
    ambiguous = run(tool, {"path": "geo.py", "symbol": "area", "new_code": "def area(r):\n    return r\n"}, context)
    assert not ambiguous.ok and "ambiguous" in ambiguous.output
    assert "Shape.area" in ambiguous.output and "Square.area" in ambiguous.output and "line 5" in ambiguous.output
    assert (root / "geo.py").read_text() == SOURCE

    # method given dedented: re-indented to the class body, the other area() untouched
    result = run(tool, {"path": "geo.py", "symbol": "Square.area",
                        "new_code": "def area(self):\n    return self.side ** 2\n"}, context)
    assert result.ok, result.output
    assert "Replaced Square.area (was lines 18-19)" in result.output
    assert (root / "geo.py").read_text() == SOURCE.replace("        return 1\n", "        return self.side ** 2\n")

    # header dedented but body already at its absolute indentation
    result = run(tool, {"path": "geo.py", "symbol": "Shape.name",
                        "new_code": "def name(self):\n        return 'base'"}, context)
    assert result.ok, result.output
    assert "    def name(self):\n        return 'base'\n" in (root / "geo.py").read_text()

    # decorated function: the whole range (decorator included) is replaced, the decorator is not duplicated
    (root / "solo.py").write_text("import functools\n\n\n@functools.lru_cache(maxsize=None)\ndef area(r):\n    return r\n")
    assert run(ReadFileTool(), {"path": "solo.py"}, context).ok
    result = run(tool, {"path": "solo.py", "symbol": "area",
                        "new_code": "@functools.cache\ndef area(r):\n    return r * r\n"}, context)
    assert result.ok, result.output
    assert (root / "solo.py").read_text() == "import functools\n\n\n@functools.cache\ndef area(r):\n    return r * r\n"


def test_replace_symbol_insert_after_and_refusals(services, tmp_path):
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    root, context = _symbol_setup(services, tmp_path)
    tool = ReplaceSymbolTool()
    result = run(tool, {"path": "geo.py", "symbol": "Shape.name", "action": "insert_after",
                        "new_code": "def describe(self):\n    return f'{self.name()}'"}, context)
    assert result.ok, result.output
    text = (root / "geo.py").read_text()
    assert '        return "shape"\n\n    def describe(self):\n        return f\'{self.name()}\'\n\n\nclass Square' in text
    # syntax error refused by the edit guard, file untouched
    before = (root / "geo.py").read_text()
    broken = run(tool, {"path": "geo.py", "symbol": "Square.area", "new_code": "def area(self):\n    return (1\n"}, context)
    assert not broken.ok and "Syntax error" in broken.output
    assert (root / "geo.py").read_text() == before
    # only a body: refused (it would delete the def line)
    body = run(tool, {"path": "geo.py", "symbol": "Square.area", "new_code": "return 2"}, context)
    assert not body.ok and "complete definition" in body.output
    missing = run(tool, {"path": "geo.py", "symbol": "Circle", "new_code": "class Circle:\n    pass"}, context)
    assert not missing.ok and "not found" in missing.output and "Shape.area" in missing.output


def test_replace_symbol_other_language_by_line_range():
    from engine.tools.files.symbol_edit import build_after

    source = "export class Cart {\n  total(a) {\n    return a\n  }\n}\n\nexport function add(a, b) {\n  return a + b\n}\n"
    after, definition = build_after(Path("cart.ts"), source, "Cart.total", "total(a, b) {\n  return a + b\n}", "replace")
    assert (definition.start, definition.end) == (2, 4)
    assert after == source.replace("  total(a) {\n    return a\n  }", "  total(a, b) {\n    return a + b\n  }")


def test_replace_symbol_requires_read(services, tmp_path):
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    root = tmp_path / "unread"
    root.mkdir()
    (root / "a.py").write_text("def f():\n    return 1\n")
    context = make_context(services, project_root=root)
    result = run(ReplaceSymbolTool(), {"path": "a.py", "symbol": "f", "new_code": "def f():\n    return 2\n"}, context)
    assert not result.ok and "read the file first" in result.output
    assert not ReplaceSymbolTool().requires_confirmation({"path": "a.py"}, context)
    assert len(ReplaceSymbolTool.description) < 300
