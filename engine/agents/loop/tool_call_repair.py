"""
Recovery of malformed tool calls.

Small models sometimes, instead of using the native format of the calls,
write them in the text of the answer. These are recognised (only for existing tools):
  <tool_call>{"name": "...", "arguments": {...}}</tool_call>
  <function=read_file><parameter=path>x.py</parameter></function>   (XML format of Qwen3-Coder)
  an answer made ONLY of a JSON object {"name": ..., "arguments": ...}
  <|tool_call_start|>[name(arg="v"), ...]<|tool_call_end|>   (LFM's pythonic calls; one marker is enough, or an
                                                                answer made only of the list)
  <tool_call>name<arg_key>k</arg_key><arg_value>v</arg_value></tool_call>           (GLM 4.5 / 4.6 / 4.7)
  <invoke name="x"><parameter name="k">v</parameter></invoke>                        (MiniMax M2, Claude-style XML)
  <|tool_call_begin|>functions.x:0<|tool_call_argument_begin|>{json}<|tool_call_end|> (Kimi K2)
  <|tool_call|>[{...}] (Granite) and <TOOLCALL>[{...}]</TOOLCALL> (Nemotron)
  {"type": "function", "function": {"name": ..., "arguments": ...}} and {"tool_calls": [...]} (OpenAI-shaped answers)
  A call whose closing tag the stop token ate (</tool_call>, </function>) is read when its JSON or every parameter is
  complete; a cut parameter value (max tokens) is never run: a write_file with half a file would damage the project.
Model-family formats (engine/llm/catalogue/model_families.py profiles), tried only when the formats above found nothing:
  python_tag          <|python_tag|>{"name": ..., "parameters": ...}            (Llama 3.x)
  json_parameters     an answer made only of {"name": ..., "parameters": ...} or a JSON list of calls
  tool_code           ```tool_code / ```python block with name(arg=value, ...)   (Gemma)
  deepseek_tags       <｜tool▁call▁begin｜>[function<｜tool▁sep｜>]name ... {json} <｜tool▁call▁end｜>
  mistral_tool_calls  [TOOL_CALLS][{"name": ..., "arguments": ...}] or [TOOL_CALLS]name[ARGS]{json}
  functools           functools[{"name": ..., "arguments": ...}, ...]            (Phi)
  harmony             <|channel|>commentary to=functions.name ... <|message|>{json}   (GPT-OSS)
Text edit blocks (parse_edit_blocks, used by engine/agents/loop/edit_blocks.py behind agent.text_edit_blocks):
  ```edit path/to/file  +  <<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE  pairs   -> edit_file / multi_edit calls
Broken JSON arguments (raw newlines and tabs inside strings, as small models write code; trailing commas; single
quotes) are repaired when possible;
otherwise the call is marked as invalid and the model receives a clear
error instead of running the tool with empty arguments.
"""

from __future__ import annotations

import ast
import json
import re

# The argument checks moved to engine/tools/framework/arguments.py (the one place they live); re-exported here
from engine.tools.framework.arguments import (  # noqa: F401
    INVALID_ARGUMENTS_KEY, coerce_arguments, coerce_value, json_type as _json_type, schema_types as _schema_types,
)

TOOL_CALL_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*(?:</tool_call>|\Z)", re.DOTALL)
FUNCTION_TAG = re.compile(r"<function=([\w.-]+)>(.*?)</function>", re.DOTALL)
OPEN_FUNCTION_TAG = re.compile(r"<function=([\w.-]+)>((?:(?!</?function).)*?)\s*(?:</tool_call>\s*)?\Z", re.DOTALL)
PARAMETER_TAG = re.compile(r"<parameter=([\w.-]+)>(.*?)</parameter>", re.DOTALL)
FENCED_JSON = re.compile(r"^```(?:json)?\s*(\{.*\})\s*```$", re.DOTALL)


# How the arguments of a call were read (parse_arguments_detail): the tool-call telemetry counts them per model
ARGS_OBJECT, ARGS_EMPTY, ARGS_JSON = "object", "empty", "json"          # clean
ARGS_TRAILING_COMMA, ARGS_LITERAL = "trailing_comma", "python_literal"   # repaired
ARGS_CONTROL_CHARS = "control_chars"     # raw newlines / tabs inside JSON strings (code written by a small model)
ARGS_INVALID = "invalid"
REPAIRED_ARGUMENT_STEPS = (ARGS_TRAILING_COMMA, ARGS_LITERAL, ARGS_CONTROL_CHARS)


def parse_arguments(raw) -> dict:
    """Arguments as a dictionary; if the JSON cannot be repaired: {INVALID_ARGUMENTS_KEY: original text}."""
    return parse_arguments_detail(raw)[0]


def parse_arguments_detail(raw) -> tuple[dict, str]:
    """(arguments, how they were read: object / empty / json / trailing_comma / python_literal / invalid)."""
    if isinstance(raw, dict):
        return raw, ARGS_OBJECT
    if raw is None:
        return {}, ARGS_EMPTY
    if not isinstance(raw, str):                # a list, a number...: never raises, the model gets a clear error
        return {INVALID_ARGUMENTS_KEY: _shown(raw)}, ARGS_INVALID
    text = raw.strip()
    if not text:
        return {}, ARGS_EMPTY
    no_commas = re.sub(r",\s*([}\]])", r"\1", text)
    for candidate, step, strict in ((text, ARGS_JSON, True), (no_commas, ARGS_TRAILING_COMMA, True),
                                    (text, ARGS_CONTROL_CHARS, False), (no_commas, ARGS_CONTROL_CHARS, False)):
        try:
            parsed = json.loads(candidate, strict=strict)
            return (parsed, step) if isinstance(parsed, dict) else ({INVALID_ARGUMENTS_KEY: text[:500]}, ARGS_INVALID)
        except (json.JSONDecodeError, RecursionError):
            continue
    try:                                    # Python-style dictionary (single quotes, True/False)
        parsed = ast.literal_eval(text)
        if isinstance(parsed, dict):
            return parsed, ARGS_LITERAL
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        pass
    return {INVALID_ARGUMENTS_KEY: text[:500]}, ARGS_INVALID


def _shown(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)[:500]
    except (TypeError, ValueError, RecursionError):
        return repr(value)[:500]


def _xml_value(value: str, schema=None):
    """
    Value of an XML-format parameter. The format puts the value between newlines (`<parameter=x>`, newline, VALUE, newline):
    one newline is removed on each side, nothing else (a file's trailing newline is kept). The value stays a string
    unless the parameter schema allows only non-string types (numbers, booleans, arrays, objects written as JSON).
    """
    if value.startswith("\n"):
        value = value[1:]
    if value.endswith("\n"):
        value = value[:-1]
    types = _schema_types(schema)
    if not types or "string" in types:
        return value
    try:
        parsed = json.loads(value.strip())
    except (json.JSONDecodeError, RecursionError):
        return value
    allowed = {"integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict, "null": type(None)}
    if any(isinstance(parsed, allowed[t]) for t in types if t in allowed) and not (
            isinstance(parsed, bool) and "boolean" not in types):
        return parsed
    return value


def _parameter_schema(schemas: dict | None, tool: str, parameter: str):
    tool_schema = (schemas or {}).get(tool)
    properties = tool_schema.get("properties") if isinstance(tool_schema, dict) else None
    return properties.get(parameter) if isinstance(properties, dict) else None


def _known(name, known_tools) -> bool:
    return isinstance(name, str) and name in known_tools


def parse_text_tool_calls(content: str, known_tools, schemas: dict | None = None,
                          extra_formats: tuple[str, ...] | list[str] = (), report: list | None = None) -> tuple[list[dict], str]:
    """
    (calls found in the text, cleaned text). No call if the name is not a known tool.
    `schemas` (tool name -> JSON schema of its parameters) types the values of the XML format; without it they
    stay strings. `extra_formats`: model-family formats (FAMILY_FORMATS) tried, in order, only when the default
    formats found no call, or found only a bare JSON answer (a family format may read it better: "parameters").
    `report`: when a list, it receives the name of the format each returned call was read with (same order), for
    the tool-call telemetry; the calls themselves stay {"name", "arguments"} (they go back to the model as they are).
    """
    calls, cleaned, bare, formats = _default_text_calls(content, known_tools, schemas)
    if (calls and not bare) or not extra_formats or not isinstance(content, str):
        if report is not None:
            report.extend(formats)
        return calls, cleaned
    for name in extra_formats:
        parser = FAMILY_FORMATS.get(name)
        if parser is None:
            continue
        try:
            found, rest = parser(content, known_tools)
        except (ValueError, TypeError, RecursionError):
            continue
        if found:
            if report is not None:
                report.extend([name] * len(found))
            return found, rest.strip()
    if report is not None:
        report.extend(formats)
    return calls, cleaned


TEXT_TOOL_CALL_TAG, TEXT_XML_FUNCTION, TEXT_BARE_JSON = "tool_call_tag", "xml_function", "bare_json"
TEXT_PYTHONIC = "pythonic_list"
# live 2026-11-05 15:05, lfm2.5:8b: "Certo, ti mostro una foto mia. [show_to_user(file=\"...png\")]<|tool_call_end|>"
# reached the person as text and no picture was shown (the model registry takes lfm2.5 for the qwen family)
PYTHONIC_CALLS = re.compile(r"(?:<\|tool_call_start\|>\s*)?(\[\s*[A-Za-z_][\w.]*\(.*?\)\s*\])\s*(?:<\|tool_call_end\|>)?", re.DOTALL)
LFM_MARKS = re.compile(r"<\|tool_call_(?:start|end)\|>")


def _pythonic_calls(content: str, known_tools) -> tuple[list[dict], str]:
    """LFM's [name(arg=value), ...] calls: with one of its markers, or an answer made only of the list."""
    marked = bool(LFM_MARKS.search(content))
    calls, cleaned = [], content
    for match in PYTHONIC_CALLS.finditer(content):
        if not marked and match.group(0).strip() != content.strip():
            continue
        try:
            tree = ast.parse(match.group(1), mode="eval")
        except (SyntaxError, ValueError, RecursionError):
            continue
        items = tree.body.elts if isinstance(tree.body, ast.List) else []
        found = []
        for node in items:
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.args \
                    or node.func.id not in known_tools:
                found = []
                break
            try:
                found.append({"name": node.func.id, "arguments": {k.arg: ast.literal_eval(k.value)
                                                                    for k in node.keywords if k.arg}})
            except (ValueError, SyntaxError, TypeError, RecursionError):
                found = []
                break
        if found:
            calls += found
            cleaned = cleaned.replace(match.group(0), "")
    return calls, LFM_MARKS.sub("", cleaned) if calls else cleaned


def _default_text_calls(content: str, known_tools, schemas: dict | None) -> tuple[list[dict], str, bool, list[str]]:
    """(calls, cleaned text, True when the calls come from the bare JSON answer form, format of each call)."""
    calls: list[dict] = []
    formats: list[str] = []
    if not isinstance(content, str):
        return calls, "", False, formats
    cleaned = content

    for match in TOOL_CALL_TAG.finditer(content):
        data = parse_arguments(match.group(1))
        name = data.get("name")
        if _known(name, known_tools):
            calls.append({"name": name, "arguments": parse_arguments(data.get("arguments") or data.get("parameters") or {})})
            formats.append(TEXT_TOOL_CALL_TAG)
            cleaned = cleaned.replace(match.group(0), "")

    for match in FUNCTION_TAG.finditer(cleaned):
        name = match.group(1)
        if name in known_tools:
            arguments = {key: _xml_value(value, _parameter_schema(schemas, name, key))
                         for key, value in PARAMETER_TAG.findall(match.group(2))}
            calls.append({"name": name, "arguments": arguments})
            formats.append(TEXT_XML_FUNCTION)
            cleaned = cleaned.replace(match.group(0), "")
    tail = OPEN_FUNCTION_TAG.search(cleaned)              # the last call, its </function> eaten by the stop token
    if tail and tail.group(1) in known_tools:
        arguments = _closed_parameters(tail.group(2), lambda key: _parameter_schema(schemas, tail.group(1), key))
        if arguments is not None:
            calls.append({"name": tail.group(1), "arguments": arguments})
            formats.append(TEXT_XML_FUNCTION)
            cleaned = cleaned[:tail.start()]

    for parser, label in ((_glm_calls, TEXT_GLM), (_invoke_calls, TEXT_INVOKE), (_kimi_calls, TEXT_KIMI),
                          (_marked_json_calls, TEXT_MARKED_JSON)):
        found, cleaned = parser(cleaned, known_tools, schemas)
        calls += found
        formats += [label] * len(found)
    cleaned = re.sub(r"</?tool_call>", "", cleaned) if calls else cleaned

    if not calls and "(" in content and "[" in content:
        found, rest = _pythonic_calls(content, known_tools)
        if found:
            return found, rest.strip(), False, [TEXT_PYTHONIC] * len(found)

    if not calls:
        stripped = content.strip()
        fenced = FENCED_JSON.match(stripped)
        candidate = fenced.group(1) if fenced else stripped
        if candidate.startswith("{") and candidate.endswith("}"):
            data = parse_arguments(candidate)
            if _known(data.get("name"), known_tools) and isinstance(data.get("arguments", {}), (dict, str)):
                calls.append({"name": data["name"], "arguments": parse_arguments(data.get("arguments") or {})})
                return calls, "", True, [TEXT_BARE_JSON]
            found = _openai_shaped(data, known_tools)
            if found:
                return found, "", True, [TEXT_BARE_JSON] * len(found)
    return calls, cleaned.strip(), False, formats


# --------------------------------------------------------------------------- #
# Formats with unambiguous markers, read in the default pass (Unsloth Studio's tool-call healing covers them too)
# --------------------------------------------------------------------------- #

TEXT_GLM, TEXT_INVOKE, TEXT_KIMI, TEXT_MARKED_JSON = "glm_arg_tags", "invoke_xml", "kimi_tags", "marked_json"
OPEN_PARAMETER = re.compile(r"<parameter=([\w.-]+)>")
GLM_CALL = re.compile(r"<tool_call>\s*([A-Za-z_][\w.-]*)\s*((?:<arg_key>.*?</arg_key>\s*<arg_value>.*?</arg_value>\s*)*)"
                      r"(?:</tool_call>|\Z)", re.DOTALL)
GLM_ARG = re.compile(r"<arg_key>\s*(.*?)\s*</arg_key>\s*<arg_value>(.*?)</arg_value>", re.DOTALL)
INVOKE_CALL = re.compile(r"<invoke\s+name=[\"']([\w.-]+)[\"']\s*>(.*?)</invoke>", re.DOTALL)
INVOKE_PARAMETER = re.compile(r"<parameter\s+name=[\"']([\w.-]+)[\"']\s*>(.*?)</parameter>", re.DOTALL)
INVOKE_WRAPPERS = re.compile(r"</?(?:minimax:tool_call|function_calls)>")
KIMI_CALL = re.compile(r"<\|tool_call_begin\|>\s*(?:functions\.)?([\w.-]+?)(?::\d+)?\s*<\|tool_call_argument_begin\|>"
                       r"(.*?)<\|tool_call_end\|>", re.DOTALL)
KIMI_MARKS = re.compile(r"<\|tool_calls_section_(?:begin|end)\|>")
MARKED_JSON = re.compile(r"(?:<\|tool_call\|>|<TOOLCALL>)(.*?)(?:</TOOLCALL>|<\|tool_call\|>|\Z)", re.DOTALL)


def _closed_parameters(body: str, schema_of) -> dict | None:
    """The XML parameters of a call whose </function> is missing: None when the last value is cut (no </parameter>)."""
    opened = OPEN_PARAMETER.findall(body)
    closed = PARAMETER_TAG.findall(body)
    if len(closed) != len(opened):
        return None
    return {key: _xml_value(value, schema_of(key)) for key, value in closed}


def _glm_calls(content: str, known_tools, schemas) -> tuple[list[dict], str]:
    calls, cleaned = [], content
    for match in GLM_CALL.finditer(content):
        name = match.group(1)
        if name not in known_tools:
            continue
        calls.append({"name": name, "arguments": {key: _xml_value(value, _parameter_schema(schemas, name, key))
                                                  for key, value in GLM_ARG.findall(match.group(2))}})
        cleaned = cleaned.replace(match.group(0), "", 1)
    return calls, cleaned


def _invoke_calls(content: str, known_tools, schemas) -> tuple[list[dict], str]:
    calls, cleaned = [], content
    for match in INVOKE_CALL.finditer(content):
        name = match.group(1)
        if name not in known_tools:
            continue
        calls.append({"name": name, "arguments": {key: _xml_value(value, _parameter_schema(schemas, name, key))
                                                  for key, value in INVOKE_PARAMETER.findall(match.group(2))}})
        cleaned = cleaned.replace(match.group(0), "", 1)
    return calls, INVOKE_WRAPPERS.sub("", cleaned) if calls else cleaned


def _kimi_calls(content: str, known_tools, schemas) -> tuple[list[dict], str]:
    calls, cleaned = [], content
    for match in KIMI_CALL.finditer(content):
        if match.group(1) in known_tools:
            calls.append({"name": match.group(1), "arguments": parse_arguments(match.group(2).strip() or "{}")})
            cleaned = cleaned.replace(match.group(0), "", 1)
    return calls, KIMI_MARKS.sub("", cleaned) if calls else cleaned


def _marked_json_calls(content: str, known_tools, schemas) -> tuple[list[dict], str]:
    calls, cleaned = [], content
    for match in MARKED_JSON.finditer(content):
        found = _calls_of(_json_value(match.group(1)), known_tools)
        if found:
            calls += found
            cleaned = cleaned.replace(match.group(0), "", 1)
    return calls, cleaned


def _openai_shaped(data: dict, known_tools) -> list[dict]:
    """{"type": "function", "function": {...}}, {"tool_calls": [...]} or a list of them, written as the answer."""
    items = data.get("tool_calls") if isinstance(data.get("tool_calls"), list) else [data]
    found = []
    for item in items:
        inner = item.get("function") if isinstance(item, dict) else None
        call = _call(inner, known_tools) if isinstance(inner, dict) else None
        if call is None:
            return []
        found.append(call)
    return found


# --------------------------------------------------------------------------- #
# Model-family formats (used through engine/llm/catalogue/model_families.py profiles)
# --------------------------------------------------------------------------- #

def _call(data, known_tools, keys: tuple[str, ...] = ("arguments", "parameters")) -> dict | None:
    if not isinstance(data, dict) or not _known(data.get("name"), known_tools):
        return None
    raw = next((data[key] for key in keys if key in data), {})
    if not isinstance(raw, (dict, str)) and raw is not None:
        return None
    return {"name": data["name"], "arguments": parse_arguments(raw or {})}


def _json_value(text: str):
    """The first JSON value of text (object or list), tolerant of trailing text; None when there is none."""
    text = text.strip()
    for start, char in enumerate(text):
        if char in "[{":
            try:
                value, _ = json.JSONDecoder().raw_decode(text[start:])
                return value
            except (json.JSONDecodeError, RecursionError):
                return None
        if not char.isspace():
            return None
    return None


def _calls_of(value, known_tools) -> list[dict]:
    items = value if isinstance(value, list) else [value]
    found = [_call(item, known_tools) for item in items]
    return [call for call in found if call is not None]


PYTHON_TAG = re.compile(r"<\|python_tag\|>(.*?)(?:<\|eom_id\|>|<\|eot_id\|>|$)", re.DOTALL)


def _python_tag(content: str, known_tools) -> tuple[list[dict], str]:
    calls = []
    cleaned = content
    for match in PYTHON_TAG.finditer(content):
        for piece in re.split(r";\s*(?=\{)", match.group(1).strip()):
            calls += _calls_of(_json_value(piece), known_tools)
        cleaned = cleaned.replace(match.group(0), "")
    return calls, cleaned


def _json_parameters(content: str, known_tools) -> tuple[list[dict], str]:
    stripped = content.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", stripped, re.DOTALL)
    candidate = fenced.group(1) if fenced else stripped
    if not candidate.startswith(("{", "[")) or not candidate.endswith(("}", "]")):
        return [], content
    try:
        value = json.loads(candidate)
    except (json.JSONDecodeError, RecursionError):
        return [], content
    calls = _calls_of(value, known_tools)
    return calls, "" if calls else content


TOOL_CODE = re.compile(r"```(?:tool_code|python)\s*\n(.*?)\n?```", re.DOTALL)


def _tool_code(content: str, known_tools) -> tuple[list[dict], str]:
    calls = []
    cleaned = content
    for match in TOOL_CODE.finditer(content):
        try:
            tree = ast.parse(match.group(1).strip())
        except (SyntaxError, ValueError, RecursionError):
            continue
        found = []
        for statement in tree.body:
            node = statement.value if isinstance(statement, ast.Expr) else None
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.args \
                    or node.func.id not in known_tools:
                found = []
                break
            try:
                arguments = {k.arg: ast.literal_eval(k.value) for k in node.keywords if k.arg}
            except (ValueError, SyntaxError, TypeError, RecursionError):
                found = []
                break
            found.append({"name": node.func.id, "arguments": arguments})
        if found:
            calls += found
            cleaned = cleaned.replace(match.group(0), "")
    return calls, cleaned


DEEPSEEK_CALL = re.compile(r"<｜tool▁call▁begin｜>\s*(?:function\s*<｜tool▁sep｜>)?\s*(?P<name>[\w.-]+)\s*"
                           r"(?:<｜tool▁sep｜>)?\s*(?:```(?:json)?)?\s*(?P<args>\{.*?\})\s*(?:```)?\s*<｜tool▁call▁end｜>",
                           re.DOTALL)


def _deepseek_tags(content: str, known_tools) -> tuple[list[dict], str]:
    calls = []
    for match in DEEPSEEK_CALL.finditer(content):
        if match.group("name") in known_tools:
            calls.append({"name": match.group("name"), "arguments": parse_arguments(match.group("args"))})
    if not calls:
        return [], content
    cleaned = re.sub(r"<｜tool▁calls▁begin｜>.*?(?:<｜tool▁calls▁end｜>|$)", "", content, flags=re.DOTALL)
    return calls, DEEPSEEK_CALL.sub("", cleaned)


MISTRAL_ARGS = re.compile(r"(?P<name>[\w.-]+)\[ARGS\](?P<args>\{.*?\})(?=\s*(?:\[TOOL_CALLS\]|$))", re.DOTALL)


def _mistral_tool_calls(content: str, known_tools) -> tuple[list[dict], str]:
    if "[TOOL_CALLS]" not in content:
        return [], content
    head, _, tail = content.partition("[TOOL_CALLS]")
    calls = _calls_of(_json_value(tail), known_tools)
    if not calls:
        for match in MISTRAL_ARGS.finditer(tail.replace("[TOOL_CALLS]", " [TOOL_CALLS]")):
            if match.group("name") in known_tools:
                calls.append({"name": match.group("name"), "arguments": parse_arguments(match.group("args"))})
    return calls, head if calls else content


def _functools(content: str, known_tools) -> tuple[list[dict], str]:
    match = re.search(r"functools\s*(\[.*\])", content, re.DOTALL)
    if not match:
        return [], content
    calls = _calls_of(_json_value(match.group(1)), known_tools)
    return calls, content[:match.start()] if calls else content


HARMONY_CALL = re.compile(r"(?:<\|channel\|>\s*\w+\s*)?to=functions\.(?P<name>[\w.-]+)[^<]*?(?:<\|constrain\|>\s*\w+\s*)?"
                          r"<\|message\|>\s*(?P<args>\{.*?\})\s*(?:<\|call\|>|$)", re.DOTALL)


def _harmony(content: str, known_tools) -> tuple[list[dict], str]:
    calls = []
    for match in HARMONY_CALL.finditer(content):
        if match.group("name") in known_tools:
            calls.append({"name": match.group("name"), "arguments": parse_arguments(match.group("args"))})
    return calls, HARMONY_CALL.sub("", content) if calls else content


FAMILY_FORMATS = {
    "python_tag": _python_tag, "json_parameters": _json_parameters, "tool_code": _tool_code,
    "deepseek_tags": _deepseek_tags, "mistral_tool_calls": _mistral_tool_calls, "functools": _functools,
    "harmony": _harmony,
}


# --------------------------------------------------------------------------- #
# Text SEARCH/REPLACE edit blocks (agent.text_edit_blocks, engine/agents/loop/edit_blocks.py)
# --------------------------------------------------------------------------- #

TEXT_EDIT_BLOCK = "edit_block"                          # telemetry detail of the calls read this way
EDIT_FENCE = re.compile(r"^\s*```edit[ \t:]+(?P<path>\S.*?)\s*$")
SEARCH_MARK = re.compile(r"^\s*<{5,9}\s*SEARCH\s*$")
DIVIDER_MARK = re.compile(r"^\s*={5,9}\s*$")
REPLACE_MARK = re.compile(r"^\s*>{5,9}\s*REPLACE\s*$")
FENCE_END = re.compile(r"^\s*```\s*$")
EDIT_BLOCK_TOOLS = ("edit_file", "multi_edit")


def _edit_block(lines: list[str], start: int) -> tuple[list[tuple[str, str]], int | None]:
    """
    ((old, new) pairs, index of the closing fence) of the block whose opening fence is at start - 1; ([], None) when
    the block is malformed: markers out of order, a pair left open, no closing fence, or no pair at all. Lines between
    pairs are ignored; a ``` line inside a pair is content (a nested fence), only the one after the pairs closes.
    """
    pairs: list[tuple[str, str]] = []
    state = "between"
    old: list[str] = []
    new: list[str] = []
    for index in range(start, len(lines)):
        line = lines[index]
        if state == "between":
            if FENCE_END.match(line):
                return (pairs, index) if pairs else ([], None)
            if SEARCH_MARK.match(line):
                state, old = "search", []
        elif state == "search":
            if DIVIDER_MARK.match(line):
                state, new = "replace", []
            elif SEARCH_MARK.match(line) or REPLACE_MARK.match(line):
                return [], None
            else:
                old.append(line)
        elif REPLACE_MARK.match(line):
            old_text, new_text = "\n".join(old), "\n".join(new)
            if old_text and not new_text.strip():
                old_text += "\n"                            # a deletion takes the line break with it
            pairs.append((old_text, new_text))
            state = "between"
        elif SEARCH_MARK.match(line) or DIVIDER_MARK.match(line):
            return [], None
        else:
            new.append(line)
    return [], None


def parse_edit_blocks(content: str, known_tools) -> tuple[list[dict], str]:
    """
    (edit_file / multi_edit calls, cleaned text) for the fenced edit blocks written in the answer:

        ```edit path/to/file
        <<<<<<< SEARCH
        exact lines to replace
        =======
        new lines
        >>>>>>> REPLACE
        ```

    Several pairs for one file (in one block or several) make one multi_edit call when that tool is known, else one
    edit_file call each, in order; files keep their order of first appearance. A malformed block stays in the text
    unchanged (nothing is guessed). Without edit_file among known_tools nothing is recognised.
    """
    if not isinstance(content, str) or "```edit" not in content or "edit_file" not in known_tools:
        return [], content
    lines = content.split("\n")
    edits: dict[str, list[tuple[str, str]]] = {}
    kept: list[str] = []
    index = 0
    while index < len(lines):
        fence = EDIT_FENCE.match(lines[index])
        pairs, end = _edit_block(lines, index + 1) if fence else ([], None)
        if end is None:
            kept.append(lines[index])
            index += 1
            continue
        edits.setdefault(fence.group("path").strip().strip("`'\""), []).extend(pairs)
        index = end + 1
    calls: list[dict] = []
    for path, pairs in edits.items():
        if len(pairs) > 1 and "multi_edit" in known_tools:
            calls.append({"name": "multi_edit", "arguments": {
                "path": path, "edits": [{"old_text": old, "new_text": new} for old, new in pairs]}})
        else:
            calls += [{"name": "edit_file", "arguments": {"path": path, "old_text": old, "new_text": new}}
                      for old, new in pairs]
    return (calls, "\n".join(kept).strip()) if calls else ([], content)
