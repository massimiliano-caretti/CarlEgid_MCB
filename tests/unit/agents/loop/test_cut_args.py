"""Reading a tool call cut in the middle (engine/agents/loop/cut_args.py): only what was written, never a guess."""

from __future__ import annotations

import json

import pytest

from engine.agents.loop.cut_args import from_json, from_text, open_call

CONTENT = 'a = "x\\n"\n\ttab \\ back é € 😀 end\n'


@pytest.mark.parametrize("ascii_only", [True, False])
def test_every_cut_gives_a_prefix_of_what_was_written(ascii_only):
    raw = json.dumps({"path": "a.py", "content": CONTENT}, ensure_ascii=ascii_only)
    start = raw.index('"content": "') + len('"content": "')
    longest = ""
    for end in range(start, len(raw) - 1):
        cut = from_json("write_file", raw[:end])
        assert cut.arguments == {"path": "a.py"} and cut.key == "content"
        assert CONTENT.startswith(cut.text) and len(cut.text) >= len(longest)
        longest = cut.text
    assert longest == CONTENT


def test_a_path_cut_in_half_is_the_open_argument():
    cut = from_json("write_file", '{"content": "x", "path": "src/a')
    assert cut.key == "path" and cut.text == "src/a" and cut.arguments == {"content": "x"}


@pytest.mark.parametrize("raw", ['{"path": "a.py", "content": "x"}', '{"pa', '{"path"', '{"path": ', "", "not json", "[1"])
def test_a_whole_call_or_one_without_a_value_is_nothing(raw):
    assert from_json("write_file", raw) is None


def test_the_xml_and_the_json_form_in_a_text():
    xml = "words\n<tool_call>\n<function=write_file>\n<parameter=path>\na.py\n</parameter>\n<parameter=content>\nx = 1\ny"
    cut = from_text(xml)
    assert (cut.name, cut.arguments, cut.key, cut.text) == ("write_file", {"path": "a.py"}, "content", "x = 1\ny")
    cut = from_text('<tool_call>\n{"name": "write_file", "arguments": {"path": "a.py", "content": "x = 1\\ny')
    assert (cut.name, cut.arguments, cut.key, cut.text) == ("write_file", {"path": "a.py"}, "content", "x = 1\ny")


def test_only_the_call_that_never_closed():
    whole = "<tool_call>\n<function=a>\n<parameter=p>\n1\n</parameter>\n</function>\n</tool_call>"
    assert open_call(whole) == -1 and from_text(whole) is None and from_text("only words") is None
    assert from_text(whole + "\n<tool_call>\n<function=b>\n<parameter=q>\n2").name == "b"
