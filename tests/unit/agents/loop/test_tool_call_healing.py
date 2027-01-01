"""
Tool-call healing beyond the native format (engine/agents/loop/tool_call_repair.py, 2026-11-27): the formats Unsloth
Studio heals (GLM, MiniMax / Claude-style invoke, Kimi K2, Granite, Nemotron, OpenAI-shaped answers), calls whose
closing tag the stop token ate, and JSON arguments with raw newlines in strings (code written by a small model). A call
with a cut value is never run: half a file written by write_file would damage the project.
"""

from __future__ import annotations

import pytest

from engine.agents.loop.tool_call_repair import (ARGS_CONTROL_CHARS, INVALID_ARGUMENTS_KEY, parse_arguments_detail,
                                                 parse_text_tool_calls)

KNOWN = {"read_file", "write_file", "run_tests"}
SCHEMAS = {"read_file": {"properties": {"path": {"type": "string"}, "start": {"type": "integer"}}},
           "write_file": {"properties": {"path": {"type": "string"}, "content": {"type": "string"}}}}
READ = {"name": "read_file", "arguments": {"path": "src/a.py"}}


@pytest.mark.parametrize("text", [
    "<tool_call>read_file\n<arg_key>path</arg_key>\n<arg_value>src/a.py</arg_value>\n</tool_call>",          # GLM
    '<minimax:tool_call>\n<invoke name="read_file">\n<parameter name="path">src/a.py</parameter>\n</invoke>\n'
    "</minimax:tool_call>",                                                                                   # MiniMax
    '<|tool_calls_section_begin|><|tool_call_begin|>functions.read_file:0<|tool_call_argument_begin|>'
    '{"path": "src/a.py"}<|tool_call_end|><|tool_calls_section_end|>',                                       # Kimi K2
    '<|tool_call|>[{"name": "read_file", "arguments": {"path": "src/a.py"}}]',                               # Granite
    '<TOOLCALL>[{"name": "read_file", "arguments": {"path": "src/a.py"}}]</TOOLCALL>',                       # Nemotron
    '{"type": "function", "function": {"name": "read_file", "arguments": "{\\"path\\": \\"src/a.py\\"}"}}',  # OpenAI
    '{"tool_calls": [{"type": "function", "function": {"name": "read_file", "arguments": {"path": "src/a.py"}}}]}',
    '<tool_call>{"name": "read_file", "arguments": {"path": "src/a.py"}}',                    # </tool_call> eaten
    "<tool_call>\n<function=read_file>\n<parameter=path>\nsrc/a.py\n</parameter>\n",          # </function> eaten
])
def test_every_format_becomes_the_same_structured_call(text):
    calls, cleaned = parse_text_tool_calls(text, KNOWN, SCHEMAS)
    assert calls == [READ], text
    assert "tool_call" not in cleaned and "invoke" not in cleaned and "TOOLCALL" not in cleaned


def test_values_are_typed_by_the_schema_and_prose_around_is_kept():
    text = ("Leggo il file.\n<tool_call>read_file\n<arg_key>path</arg_key>\n<arg_value>a.py</arg_value>\n"
            "<arg_key>start</arg_key>\n<arg_value>40</arg_value>\n</tool_call>")
    calls, cleaned = parse_text_tool_calls(text, KNOWN, SCHEMAS)
    assert calls == [{"name": "read_file", "arguments": {"path": "a.py", "start": 40}}]
    assert cleaned == "Leggo il file."


def test_a_cut_value_is_never_run():
    cut = "<function=write_file>\n<parameter=path>\na.py\n</parameter>\n<parameter=content>\ndef f():\n    return"
    assert parse_text_tool_calls(cut, KNOWN, SCHEMAS)[0] == []
    glm_cut = "<tool_call>write_file\n<arg_key>path</arg_key>\n<arg_value>a.py</arg_value>\n<arg_key>content</arg_key>\n<arg_value>def f("
    assert parse_text_tool_calls(glm_cut, KNOWN, SCHEMAS)[0] == []
    json_cut = '<tool_call>{"name": "write_file", "arguments": {"path": "a.py", "content": "def f('
    assert parse_text_tool_calls(json_cut, KNOWN, SCHEMAS)[0] == []


def test_unknown_tools_and_plain_prose_are_never_calls():
    assert parse_text_tool_calls('<invoke name="rm_rf">\n</invoke>', KNOWN)[0] == []
    assert parse_text_tool_calls("Use <TOOLCALL> markers in the doc.", KNOWN)[0] == []
    assert parse_text_tool_calls('{"type": "function", "function": {"name": "nope"}}', KNOWN)[0] == []


def test_raw_newlines_in_json_strings_are_repaired():
    raw = '{"path": "a.py", "content": "def f():\n\treturn 1\n"}'
    arguments, step = parse_arguments_detail(raw)
    assert step == ARGS_CONTROL_CHARS and arguments["content"] == "def f():\n\treturn 1\n"
    assert INVALID_ARGUMENTS_KEY in parse_arguments_detail('{"content": "unterminated')[0]
