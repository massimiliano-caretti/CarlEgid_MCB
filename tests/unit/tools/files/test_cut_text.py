"""The first part of a cut write_file and its seam (engine/tools/files/cut_text.py), without a loop."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.files import cut_text, rejected_edit
from engine.tools.files.edit import EditFileTool
from tests.unit.tools.files.test_coding_line_range_edit import make_context

BLOCK = "def f{0}(x):\n    if x:\n        return {0}\n    return None\n"
CODE = "\n\n".join(BLOCK.format(n) for n in range(6))


def edit(context, **arguments):
    return asyncio.run(EditFileTool().run(arguments, context))


def test_the_part_ends_at_a_block():
    assert cut_text.kept_part(Path("a.py"), CODE + "\n\ndef g(x):\n    return [1,\n        2") == CODE
    assert cut_text.kept_part(Path("a.py"), CODE + "\n\n@cached\n# why\ndef g(x):\n    return 1") == CODE


def test_a_half_line_that_begins_a_block_closes_the_one_before():
    assert cut_text.kept_part(Path("a.py"), CODE + "\n\ndef g(") == CODE


def test_a_language_without_a_parser_keeps_the_whole_lines():
    assert cut_text.kept_part(Path("a.zzz"), "one\ntwo\nthr") == "one\ntwo\n"


def test_a_block_that_fills_the_file_is_not_given_up():
    long = "def f():\n" + "".join(f"    step({n})\n" for n in range(200))
    assert cut_text.kept_part(Path("a.py"), long + "    ste").count("\n") >= 150


def test_a_lost_character_ends_the_part():
    assert cut_text.kept_part(Path("a.zzz"), "one\ntw\ufffdo\nthree\n") == "one\n"


def test_the_anchor_is_found_once_and_a_looping_text_has_none():
    assert cut_text.anchor(CODE) == "        return 5\n    return None"
    assert cut_text.anchor("x = 1\n" * 50) == ""


def test_changing_the_last_line_is_not_a_continuation():
    assert cut_text.continued("a = 1\nreturn total\n", "return total", "return totals") is None
    assert cut_text.continued("a = 1\nreturn total\n", "a = 1", "a = 2") is None


def test_a_wrong_line_of_the_part_is_corrected_in_memory(services, tmp_path):
    context, path = make_context(services, tmp_path), tmp_path / "a.py"
    rejected_edit.keep_cut(context, path, None, CODE)
    result = edit(context, path="a.py", old_text="return 3", new_text="return 33")
    assert not result.ok and "NOT written" in result.output and not path.exists()
    assert "return 33" in rejected_edit.cut_kept(context, path, None)


def test_a_joined_text_with_a_syntax_error_is_kept_and_not_written(services, tmp_path):
    context, path = make_context(services, tmp_path), tmp_path / "a.py"
    rejected_edit.keep_cut(context, path, None, CODE)
    anchor = cut_text.anchor(CODE)
    assert not edit(context, path="a.py", old_text=anchor, new_text=anchor + "\n\n\ndef g(:\n    return 9\n").ok
    assert not path.exists() and "def g(:" in rejected_edit.cut_kept(context, path, None)
    fixed = edit(context, path="a.py", old_text="def g(:", new_text="def g():")
    assert not fixed.ok and not path.exists()                            # corrected, still not said to be whole
    last = cut_text.anchor(rejected_edit.cut_kept(context, path, None))
    assert edit(context, path="a.py", old_text=last, new_text=last).ok   # "only the same lines when nothing is missing"
    assert path.read_text() == CODE + "\n\ndef g():\n    return 9\n"


def test_an_edit_of_the_existing_file_goes_to_the_file(services, tmp_path):
    context, path = make_context(services, tmp_path), tmp_path / "a.py"
    path.write_text("LIMIT = 1\n\n\ndef old():\n    return LIMIT\n", encoding="utf-8")
    services.file_reads.record(context.conversation_id, path)
    rejected_edit.keep_cut(context, path, path.read_text(), CODE)
    assert edit(context, path="a.py", old_text="LIMIT = 1", new_text="LIMIT = 2").ok
    assert path.read_text().startswith("LIMIT = 2") and "def f0" not in path.read_text()


def test_half_of_an_existing_file_is_never_taken_for_a_refused_text(services, tmp_path):
    context, path = make_context(services, tmp_path), tmp_path / "a.py"
    rejected_edit.keep_cut(context, path, "x = 1\n", CODE)
    assert rejected_edit.kept(context, path, "x = 1\n") is None           # edit_file's fix_rejected would write it
    assert rejected_edit.cut_kept(context, path, "x = 1\n") == CODE
    assert rejected_edit.cut_kept(context, path, "x = 2\n") is None       # the file changed since
    rejected_edit.forget(context, path)
    assert rejected_edit.cut_kept(context, path, "x = 1\n") is None
