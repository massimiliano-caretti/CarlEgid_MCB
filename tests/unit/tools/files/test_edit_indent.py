"""
Edits that miss by the indentation alone (engine/tools/files/edit_indent.py), in exact mode: 8 of 18 "not found" edits of
the recorded coding runs were the whole block quoted with another indentation step. Both directions: the ones that can
only mean one thing are applied, everything that would have to be guessed, or would change the text of a string, is
refused with the error of always.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.tools.files import edit_indent
from engine.tools.files.edit import EditFileTool, EditError, MultiEditTool, NotFoundError, Replacement, apply_replacement
from engine.tools.files.patch import ApplyPatchTool, PatchError, apply_hunks, parse_patch
from tests.unit.tools.files.test_exact_edit import make_context, read, run

JS = """export class Cart {
  constructor(items) {
    this.items = items;
  }

  total() {
    let sum = 0;
    for (const item of this.items) {
      if (item.price > 0) {
        sum += item.price;
      }
    }
    return sum;
  }
}
"""
OLD = """total() {
    let sum = 0;
    for (const item of this.items) {
        if (item.price > 0) {
            sum += item.price;
        }
    }
    return sum;
}"""


def wide(text: str) -> str:
    """The text quoted with 4 spaces a step instead of 2."""
    return "\n".join(" " * (2 * (len(line) - len(line.lstrip(" ")))) + line.lstrip(" ") for line in text.split("\n"))


def edited(content, old, new, name="a.js"):
    notes: list[str] = []
    return apply_replacement(content, Replacement(old, new), notes=notes, name=name), notes


def refused(content, old, new, name="a.js"):
    with pytest.raises(NotFoundError) as error:
        apply_replacement(content, Replacement(old, new), name=name)
    return str(error.value)


# --------------------------------------------------------------------------- #
# Applied
# --------------------------------------------------------------------------- #

def test_a_block_quoted_with_four_spaces_in_a_file_of_two():
    block = "  total() {" + JS.split("  total() {")[1].rsplit("}\n", 1)[0]
    new = wide(block).replace("sum += item.price;", "if (item.free) {\n                    continue;\n"
                              "                }\n                sum += item.price;")
    after, notes = edited(JS, wide(block), new)
    assert after == JS.replace("        sum += item.price;", "        if (item.free) {\n          continue;\n        }\n"
                               "        sum += item.price;")
    assert len(notes) == 1 and "lines 6-14" in notes[0] and "4 spaces -> 2 spaces a step" in notes[0]


def test_the_block_may_also_start_at_another_level():
    after, notes = edited(JS, OLD, OLD.replace("price > 0", "price > 1"))
    assert after == JS.replace("price > 0", "price > 1") and notes


@pytest.mark.parametrize("name, content, old, new, expected", [
    ("main.go", "func f() {\n\tif a {\n\t\treturn 1\n\t}\n\treturn 0\n}\n",
     "func f() {\n    if a {\n        return 1\n    }\n    return 0\n}",
     "func f() {\n    if a {\n        if b {\n            return 2\n        }\n        return 1\n    }\n    return 0\n}",
     "func f() {\n\tif a {\n\t\tif b {\n\t\t\treturn 2\n\t\t}\n\t\treturn 1\n\t}\n\treturn 0\n}\n"),
    ("A.java", "class A {\n    void f() {\n        if (x) {\n            g();\n        }\n    }\n}\n",
     "  void f() {\n    if (x) {\n      g();\n    }\n  }", "  void f() {\n    if (y) {\n      g();\n    }\n  }",
     "class A {\n    void f() {\n        if (y) {\n            g();\n        }\n    }\n}\n"),
    ("a.ts", "function f() {\n  if (a) {\n    return 1;\n  }\n}\n",
     "function f() {\n\tif (a) {\n\t\treturn 1;\n\t}\n}", "function f() {\n\tif (b) {\n\t\treturn 1;\n\t}\n}",
     "function f() {\n  if (b) {\n    return 1;\n  }\n}\n"),
    ("a.json", '{\n  "a": {\n    "b": {\n      "c": 1\n    }\n  }\n}\n',
     '    "a": {\n        "b": {\n            "c": 1\n        }\n    }', '    "a": {\n        "b": {}\n    }',
     '{\n  "a": {\n    "b": {}\n  }\n}\n'),
])
def test_other_steps_and_languages(name, content, old, new, expected):
    after, notes = edited(content, old, new, name)
    assert after == expected and "adapted to the file's" in notes[0]


def test_comment_blocks_keep_their_extra_space():
    content = "class A {\n  /**\n   * Sum.\n   */\n  f() {\n    if (a) {\n      g();\n    }\n  }\n}\n"
    old = "    /**\n     * Sum.\n     */\n    f() {\n        if (a) {\n            g();\n        }\n    }"
    after, _ = edited(content, old, old.replace("Sum.", "Total.\n     * In cents."))
    assert after == content.replace("   * Sum.", "   * Total.\n   * In cents.")


def test_a_uniform_shift_with_other_trailing_spaces_in_python_too():
    content = "class A:\n    def f(self):   \n        x = 1\n        return x\n\n\nclass B:\n    pass\n"
    old = "def f(self):\n    x = 1  \n    return x"
    after, notes = edited(content, old, "def f(self):\n    x = 1\n    if x:\n        x = 2\n    return x", "m.py")
    assert after == ("class A:\n    def f(self):\n        x = 1\n        if x:\n            x = 2\n        return x\n\n\n"
                     "class B:\n    pass\n")
    assert "4 spaces missing" in notes[0]


# --------------------------------------------------------------------------- #
# Refused
# --------------------------------------------------------------------------- #

PYTHON = "class A:\n  def f(self):\n    if x:\n      return 1\n    return 2\n"


@pytest.mark.parametrize("name", ["m.py", "m.pyi", "conf.yaml", "conf.yml", "Makefile", "rules.mk", "page.haml", "page.pug",
                                  "notes.md", "a.sass", "a.styl", "a.coffee", "a.nim", "a.fs", "a.hs", "A.scala", "a.unknown",
                                  "a.html", "a.vue", ""])
def test_where_indentation_may_carry_a_meaning_another_step_is_not_applied(name):
    old = "class A:\n    def f(self):\n        if x:\n            return 1\n        return 2"
    message = refused(PYTHON, old, old.replace("return 2", "return 3"), name)
    assert "Only whitespace differs from lines 1-5, it is not applied." in message         # the words of always


def test_two_blocks_are_ambiguous_even_when_one_has_another_indentation():
    twice = JS + "\n" + wide(wide(JS)).replace("Cart", "Basket")
    assert "2 blocks match when whitespace is ignored" in refused(twice, OLD, OLD.replace("> 0", "> 1"))


@pytest.mark.parametrize("old", [
    "total() {\n    let sum = 0;\n      for (const item of this.items) {",        # one line in no step
    "total() {\nlet sum = 0;\n    for (const item of this.items) {",              # two lines of one level at two depths
    "total() {\n    let sum = 1;\n    for (const item of this.items) {",          # a character differs
    "total() {\n    let sum = 0;\n\n    for (const item of this.items) {",        # a blank line more
])
def test_lines_that_follow_no_single_rule(old):
    refused(JS, old, "x();")


def test_a_new_line_that_the_rule_cannot_place():
    refused(JS, OLD, OLD.replace("    return sum;", "      return sum;"))             # 6 spaces: between two levels
    deeper = "        total() {\n            let sum = 0;"                              # quoted one level too deep
    assert "\n  total() {\n    let sum = 1;\n" in edited(JS, deeper, deeper.replace("0", "1"))[0]
    refused(JS, deeper, deeper.replace("0", "1") + "\n}")                            # "}" would be left of the margin


def test_nothing_to_tell_the_step_from():
    """Every line at one depth: 8 spaces for one tab are a step of 8, or steps of 4 or 2 quoted too deep."""
    content = "{\n\ta();\n\tb();\n}\n"
    old = "        a();\n        b();"
    refused(content, old, "        a();\n            c();")
    assert edited(content, old, "        a();\n        c();")[0] == content.replace("b", "c")      # one meaning only


TEMPLATE = "function page(a) {\n  const text = `\n    <p>\n      ${a}\n    </p>\n  `;\n  if (a) {\n    return text;\n  }\n}\n"


@pytest.mark.parametrize("name, content", [
    ("a.js", TEMPLATE), ("a.tsx", TEMPLATE),
    ("a.go", "func f() string {\n  if a {\n    return `x\n      y`\n  }\n  return b\n}\n"),
    ("A.java", 'class A {\n  String f() {\n    return """\n      x\n      """;\n  }\n}\n'),
    ("a.rs", 'fn f() {\n  if a {\n    g("x\n      y");\n  }\n}\n'),
    ("a.cpp", 'void f() {\n  if (a) {\n    g(R"(x\n      y)");\n  }\n}\n'),
    ("a.cs", 'class A {\n  void F() {\n    G(@"x\n      y");\n  }\n}\n'),
    ("a.php", "<?php\nfunction f() {\n  if ($a) {\n    return <<<EOT\n      x\n      EOT;\n  }\n}\n"),
    ("a.rb", "def f\n  if a\n    g <<~X\n      y\n    X\n  end\nend\n"),
])
def test_a_string_on_several_lines_is_never_moved(name, content):
    block = content.rstrip("\n")
    message = refused(content, wide(block), wide(block) + "\nx", name)
    assert "Only whitespace differs" in message


def test_a_block_inside_a_string_and_a_string_added_by_the_edit():
    refused(TEMPLATE, "        <p>\n            ${a}\n        </p>", "        <p>\n            ${b}\n        </p>")
    old = "    if (a) {\n        return text;\n    }"
    assert edited(TEMPLATE, old, old.replace("text", "`${text}`"))[0] == TEMPLATE.replace("return text", "return `${text}`")
    refused(TEMPLATE, old, "    if (a) {\n        return `\n            x`;\n    }")
    assert edit_indent.replacement(TEMPLATE, "function page(a) {\n    const text = `", "x", "a.js") is None   # its first line


def test_a_string_of_python_and_a_continued_line():
    content = 'class A:\n    def f(self):  \n        """One.\n\n        Two.\n        """\n        return 1\n'
    old = 'def f(self):\n    """One.\n\n    Two.\n    """\n    return 1'
    refused(content, old + "  ", old.replace("return 1", "return 2"), "m.py")
    css = 'a {\n  b {\n    content: "x\\\n      y";\n  }\n}\n'
    refused(css, wide(css), wide(css).replace("a {", "c {"), "a.scss")


def test_a_file_that_does_not_parse_or_has_no_grammar_is_left(monkeypatch):
    from engine.coding.analysis import tree_sitter_grammars

    broken = JS + "\nfunction ( {\n"
    refused(broken, OLD, OLD.replace("> 0", "> 1"))
    monkeypatch.setattr(tree_sitter_grammars, "parse", lambda *_: None)
    refused(JS, OLD, OLD.replace("> 0", "> 1"))


def test_what_was_applied_before_is_applied_the_same_way():
    """The rules of edit_match.py come first: an exact text, a drift, a tolerant setting never reach the new one."""
    exact, notes = edited(JS, "    return sum;", "    return sum + 1;")
    assert exact == JS.replace("return sum;", "return sum + 1;") and not notes
    with pytest.raises(EditError, match="appears 2 times"):
        edited("a();\nb();\na();\n", "a();", "c();")
    assert edit_indent.replacement(JS, "let sum = 0;", "let sum = 0;", "a.js") is None           # nothing changes


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_edit_file_says_the_indentation_was_adapted_and_keeps_the_syntax_guard(services, tmp_path):
    (tmp_path / "cart.js").write_text(JS)
    context = make_context(services, tmp_path)
    read(context, "cart.js")
    broken = run(EditFileTool().run({"path": "cart.js", "old_text": OLD, "new_text": OLD.replace("> 0) {", "> 0 {")}, context))
    assert not broken.ok and (tmp_path / "cart.js").read_text() == JS
    done = run(EditFileTool().run({"path": "cart.js", "old_text": OLD, "new_text": OLD.replace("> 0", "> 1")}, context))
    assert done.ok and "indentation of new_text was adapted" in done.output, done.output
    assert (tmp_path / "cart.js").read_text() == JS.replace("> 0", "> 1")
    several = run(MultiEditTool().run({"path": "cart.js", "edits": [
        {"old_text": "this.items = items;", "new_text": "this.items = items || [];"},
        {"old_text": OLD.replace("> 0", "> 1"), "new_text": OLD.replace("> 0", "> 2")}]}, context))
    assert several.ok and "edit 2: (old_text matched lines 6-14" in several.output, several.output
    assert "price > 2" in (tmp_path / "cart.js").read_text()


def test_windows_line_endings_are_kept(services, tmp_path):
    (tmp_path / "cart.js").write_bytes(JS.replace("\n", "\r\n").encode())
    context = make_context(services, tmp_path)
    read(context, "cart.js")
    assert run(EditFileTool().run({"path": "cart.js", "old_text": OLD, "new_text": OLD.replace("> 0", "> 1")}, context)).ok
    assert (tmp_path / "cart.js").read_bytes() == JS.replace("> 0", "> 1").replace("\n", "\r\n").encode()


PATCH = """--- a/{name}
+++ b/{name}
@@ -7,4 +7,5 @@
         let sum = 0;
         for (const item of this.items) {{
-            if (item.price > 0) {{
+            if (item.price > 1) {{
+                log(item);
                 sum += item.price;
"""


def hunks(text):
    return parse_patch(text, "x")[0].hunks


def test_apply_patch_places_the_hunk_with_the_files_indentation(services, tmp_path):
    text, notes = apply_hunks(JS, hunks(PATCH.format(name="cart.js")), "cart.js")
    assert text == JS.replace("price > 0) {\n", "price > 1) {\n        log(item);\n")
    assert len(notes) == 1 and "indentation adapted: 4 spaces -> 2 spaces a step" in notes[0]
    (tmp_path / "cart.js").write_text(JS)
    context = make_context(services, tmp_path)
    read(context, "cart.js")
    result = asyncio.run(ApplyPatchTool().run({"patch": PATCH.format(name="cart.js")}, context))
    assert result.ok and "indentation adapted" in result.output and (tmp_path / "cart.js").read_text() == text
    for name in ("cart.py", "the file"):
        with pytest.raises(PatchError, match="does not match the file"):
            apply_hunks(JS, hunks(PATCH.format(name="cart.js")), name)


def test_a_patch_shifted_as_a_whole_is_applied_in_python_and_two_places_are_refused():
    source = "class A:\n    def f(self):\n        x = 1\n        return x\n"
    patch = "--- a/m.py\n+++ b/m.py\n@@ -2,3 +2,4 @@\n def f(self):\n-    x = 1\n+    if y:\n+        x = 2\n     return x\n"
    text, notes = apply_hunks(source, hunks(patch), "m.py")
    assert text == "class A:\n    def f(self):\n        if y:\n            x = 2\n        return x\n" and "adapted" in notes[0]
    with pytest.raises(PatchError):
        apply_hunks(source + source.replace("A", "B"), hunks(patch), "m.py")
