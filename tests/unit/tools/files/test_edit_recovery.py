"""
Edits the recorded trials lost although the model's intention was clear (rematch traces 2026-12-23..25).

  - a block copied with the two display spaces of the line numbers from its second line on is applied; a new_text with
    lines in both frames keeps the ones that are right already (mapped_replacement, shifted_replacement)
  - a new file refused for a syntax error is kept and corrected by a small edit_file, never written while broken
  - the refusal names the line where the JavaScript engine stops, not line 1
  - the mask of a secret in old_text stands for the file's value, and is never written
"""

import asyncio
import shutil

import pytest

from engine.coding.workspace.edit_guard import _command_check, check_edit
from engine.tools.files import edit_match as M
from engine.tools.files.edit import EditError, EditFileTool, MultiEditTool, Replacement, apply_replacement
from engine.tools.files.files import WriteFileTool
from tests.unit.tools.files.test_coding_line_range_edit import make_context, read

JS = ("export class Emitter {\n  constructor() {\n    this.listeners = new Map();\n  }\n\n  on(event, fn) {\n"
      "    this.listeners.set(event, fn);\n  }\n}\n")
BROKEN = "import test from 'node:test';\n\ntest('a', () => {\n  const x = 1;\n};\n\ntest('b', () => {});\n"


def run(coro):
    return asyncio.run(coro)


def replaced(content, old, new):
    return apply_replacement(content, Replacement(old, new))


def test_a_block_shifted_from_its_second_line_on_is_applied():
    old = ("export class Emitter {\n    constructor() {\n      this.listeners = new Map();\n    }\n\n    on(event, fn) {\n"
           "      this.listeners.set(event, fn);\n    }")
    new = old + "\n\n    off(event) {\n      if (event) {\n        this.listeners.delete(event);\n      }\n    }"
    after = replaced(JS, old, new)
    assert "\n  off(event) {\n    if (event) {\n      this.listeners.delete(event);\n    }\n  }\n}\n" in after
    assert after.startswith("export class Emitter {\n  constructor() {\n")


def test_a_new_text_already_in_the_frame_of_the_file_stays_as_it_is():
    content = "/**\n * x\n */\nfunction f(a) {\n    if (a) {\n        return 1;\n    }\n}\n"
    old = "function f(a) {\n      if (a) {\n          return 1;\n      }\n}"
    new = "function f(a) {\n    if (a) {\n        return 2;\n    }\n}"
    assert replaced(content, old, new) == content.replace("return 1", "return 2")


def test_a_new_text_half_in_each_frame_takes_the_step_of_the_file():
    content = "class T:\n    def p(self):\n        return 1\n"
    old = "      def p(self):\n          return 1"
    new = old + "\n\n    def describe(self):\n        return 'T'"
    after = replaced(content, old, new)
    assert after == "class T:\n    def p(self):\n        return 1\n\n    def describe(self):\n        return 'T'\n"


def test_a_place_that_cannot_be_told_is_still_refused():
    twice = "if a:\n    x()\n    y()\nif a:\n    x()\n    y()\n"
    assert M.mapped_replacement(twice, "if a:\n      x()\n      y()", "if a:\n      z()") is None       # two places
    other = "if a:\n    x()\nelse:\n        y()\n"                                                       # one indent, two meanings
    assert M.mapped_replacement(other, "if a:\n      x()\nelse:\n      y()", "pass") is None
    with pytest.raises(EditError, match="Only whitespace differs"):
        replaced(twice, "if a:\n      x()\n      y()", "if a:\n      z()")


@pytest.fixture
def broken_file(services, tmp_path):
    if check_edit("t.mjs", None, BROKEN) is None:
        pytest.skip("no JavaScript parser on this machine")
    context = make_context(services, tmp_path)
    refused = run(WriteFileTool().run({"path": "t.test.mjs", "content": BROKEN}, context))
    assert not refused.ok and "kept" in refused.output and "edit_file" in refused.output
    assert not (tmp_path / "t.test.mjs").exists()
    return context, tmp_path / "t.test.mjs"


def test_a_refused_new_file_is_corrected_by_a_small_edit(broken_file):
    context, path = broken_file
    still = run(EditFileTool().run({"path": path.name, "old_text": "const x = 1;", "new_text": "const x = (1;"}, context))
    assert not still.ok and not path.exists()                                  # still broken: nothing written, kept
    missed = run(EditFileTool().run({"path": path.name, "old_text": "nowhere()", "new_text": "x"}, context))
    assert not missed.ok and "not written yet" in missed.output
    done = run(MultiEditTool().run({"path": path.name, "edits": [
        {"old_text": "const x = (1;", "new_text": "const x = 1;"},
        {"old_text": "};\n\ntest('b'", "new_text": "});\n\ntest('b'"}]}, context))
    assert done.ok, done.output
    assert path.read_text() == BROKEN.replace("};\n\ntest('b'", "});\n\ntest('b'")
    normal = run(EditFileTool().run({"path": path.name, "old_text": "const x = 1;", "new_text": "const x = 2;"}, context))
    assert normal.ok and "refused text" not in normal.output                   # the file exists: edited as always


def test_a_refused_edit_of_a_file_is_reached_only_by_text_the_file_does_not_have(services, tmp_path):
    (tmp_path / "m.py").write_text("def f(x):\n    return x\n\n\ndef g(x):\n    return x + 1\n")
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = EditFileTool()
    bad = run(tool.run({"path": "m.py", "old_text": "    return x\n\n", "new_text": "    y = (x\n    return y\n\n"}, context))
    assert not bad.ok
    other = run(tool.run({"path": "m.py", "old_text": "return x + 1", "new_text": "return x + 2"}, context))
    assert other.ok and "y = (x" not in (tmp_path / "m.py").read_text()        # in the file: the file is edited
    bad = run(tool.run({"path": "m.py", "old_text": "    return x\n\n", "new_text": "    y = (x\n    return y\n\n"}, context))
    fixed = run(tool.run({"path": "m.py", "old_text": "    y = (x\n", "new_text": "    y = (x)\n"}, context))
    assert not bad.ok and fixed.ok and "    y = (x)\n    return y\n" in (tmp_path / "m.py").read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_refusal_names_the_line_where_the_engine_stops():
    checked = _command_check(".mjs", BROKEN)
    if not checked.issues:
        pytest.skip("this node does not check ES modules")
    assert checked.issues[0].line == 5 and "missing )" in checked.issues[0].message
    assert "line 5" in check_edit("t.test.mjs", None, BROKEN).splitlines()[0]
    assert "line 5" in check_edit("t.js", None, BROKEN).splitlines()[0]         # import: read as a module


VALUE = "Example" + "12345!"                                 # 13 characters; joined, so no scan takes it for a secret


def test_the_mask_of_a_secret_stands_for_the_value_of_the_file():
    mask = "[secret masked: ******** [13 chars]]"
    content = f'const a = {{ email: "a@b.it", password: "{VALUE}" }};\nconst c = 1;\n'
    after = replaced(content, f'password: "{mask}" }};', f'password: "{mask}", age: 30 }};')
    assert after == content.replace('!" }', '!", age: 30 }')
    with pytest.raises(EditError, match="never written"):
        replaced(content, "const c = 1;", f'const c = "{mask}";')
    with pytest.raises(EditError):
        replaced(content + content, f'password: "{mask}" }};', "x")             # two places: not guessed


def test_a_mask_at_the_end_of_old_text_stands_for_the_whole_value():
    mask = "[secret masked: ******** [13 chars]]"
    content = f"A=1\nPASSWORD={VALUE}\nB=2\n"
    assert replaced(content, f"PASSWORD={mask}", "PASSWORD=") == "A=1\nPASSWORD=\nB=2\n"      # not its tail left behind
    longer = content.replace(VALUE, VALUE + "x")                                      # the file changed since
    key = "[secret masked: -----BEGIN " + "PRIVATE KEY----- ********]"                        # no length: never guessed
    for text, old in ((longer, f"PASSWORD={mask}"), (content, f"PASSWORD={key}")):
        with pytest.raises(EditError):
            replaced(text, old, "PASSWORD=")


def test_a_mask_is_never_written_by_write_file(services, tmp_path):
    context = make_context(services, tmp_path)
    result = run(WriteFileTool().run({"path": "a.txt", "content": "key=[secret masked: ******** [13 chars]]"}, context))
    assert not result.ok and not (tmp_path / "a.txt").exists()


def test_an_edit_that_changes_nothing_says_what_to_do():
    with pytest.raises(EditError, match="go on to the next step"):
        replaced("a\n", "a", "a")


def test_a_drifted_block_whose_last_brace_stays_at_the_margin_is_applied():
    source = "export function f(a) {\n  if (a) {\n    return 1;\n  }\n  return 0;\n}\n"
    old = "export function f(a) {\n    if (a) {\n      return 1;\n    }\n    return 0;\n}"
    assert apply_replacement(source, Replacement(old, old.replace("1", "2"))) == source.replace("1", "2")
