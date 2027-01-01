"""
The per-provider JSON Schema subset of the function-calling tools (engine/tools/framework/schema_subset.py): keywords
Ollama drops are moved into the descriptions, llama.cpp and the steering backend keep the schema, and a schema with
nothing to move is sent byte-identical (the same objects).
"""

from __future__ import annotations

import json
import logging

from engine.tools.framework.definition import ToolDefinition, function_tool
from engine.tools.framework.schema_subset import LLAMACPP, OLLAMA, STEERING, provider_tools

PLAIN = function_tool(ToolDefinition("read_file", "Reads a file.", {
    "type": "object", "properties": {"path": {"type": "string", "description": "File"},
                                     "mode": {"type": "string", "enum": ["a", "b"]},
                                     "items": {"type": "array", "items": {"type": "integer", "minimum": 0}},
                                     "choice": {"anyOf": [{"type": "string"}, {"type": "integer"}]}},
    "required": ["path"]}))
RICH = function_tool(ToolDefinition("fetch", "Fetches pages.", {
    "type": "object", "title": "Fetch", "additionalProperties": False,
    "properties": {
        "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10, "description": "How many"},
        "since": {"type": "string", "format": "date-time"},
        "box": {"type": "object", "properties": {"w": {"type": "number", "exclusiveMinimum": 0, "title": "W"}}},
        "kind": {"oneOf": [{"type": "string"}, {"type": "null"}], "description": "Kind"},
        "label": {"type": "string", "title": "Label"}},
    "oneOf": [{"required": ["limit"]}, {"required": ["since"]}]}))


def test_ollama_keeps_a_schema_without_dropped_keywords_byte_identical():
    tools = [PLAIN]
    assert provider_tools(tools, OLLAMA) is tools                # items keep everything: Ollama decodes them as any
    only_annotations = function_tool(ToolDefinition("x", "X.", {"type": "object", "additionalProperties": False,
                                                                 "properties": {"a": {"type": "string", "title": "A"}}}))
    assert provider_tools([only_annotations], OLLAMA)[0] is only_annotations


def test_ollama_moves_the_dropped_keywords_into_the_descriptions(caplog):
    before = json.dumps(RICH)
    with caplog.at_level(logging.INFO, logger="engine.llm.backends.schema_subset"):
        adapted = provider_tools([PLAIN, RICH], OLLAMA)
        provider_tools([RICH], OLLAMA)
    assert adapted[0] is PLAIN and json.dumps(RICH) == before    # never mutates the declaration
    function = adapted[1]["function"]
    properties = function["parameters"]["properties"]
    assert properties["limit"] == {"type": "integer", "description": "How many (minimum 1; maximum 30; default: 10)"}
    assert properties["since"] == {"type": "string", "description": "format: date-time"}
    assert properties["box"]["properties"]["w"] == {"type": "number", "description": "greater than 0"}
    assert properties["kind"] == {"description": 'Kind (exactly one of: {"type":"string"} | {"type":"null"})'}
    assert properties["label"] is RICH["function"]["parameters"]["properties"]["label"]      # title only: unchanged
    assert set(function["parameters"]) == {"type", "properties"}
    assert function["description"] == 'Fetches pages. (exactly one of: {"required":["limit"]} | {"required":["since"]})'
    logged = [record.getMessage() for record in caplog.records if "fetch" in record.getMessage()]
    assert len(logged) == 1 and "moved into the descriptions" in logged[0]                # once per tool


def test_llamacpp_and_steering_keep_every_keyword(caplog):
    tools = [PLAIN, RICH]
    with caplog.at_level(logging.INFO, logger="engine.llm.backends.schema_subset"):
        assert provider_tools(tools, LLAMACPP) is tools
    assert provider_tools(tools, STEERING) is tools
    assert provider_tools(tools, OLLAMA, enabled=False) is tools
    grammar = function_tool(ToolDefinition("g", "G.", {"type": "object", "properties": {
        "tags": {"type": "array", "items": {"type": "string"}, "uniqueItems": True}}}))
    with caplog.at_level(logging.INFO, logger="engine.llm.backends.schema_subset"):
        assert provider_tools([grammar], LLAMACPP)[0] is grammar
    assert any("uniqueItems" in record.getMessage() and "grammar" in record.getMessage() for record in caplog.records)


def test_the_backends_apply_their_subset():
    from engine.llm.backends.llamacpp.openai_bridge import openai_payload
    from engine.llm.backends.ollama_client import OllamaClient

    client = OllamaClient("http://localhost:11434")
    payload = client._chat_payload("m", [], [PLAIN, RICH], None, {}, stream=False)
    assert payload["tools"][0] is PLAIN and "minimum 1" in json.dumps(payload["tools"][1])
    client.schema_subset = False
    assert client._chat_payload("m", [], [PLAIN, RICH], None, {}, stream=False)["tools"][1] is RICH
    assert openai_payload("m", [], [PLAIN, RICH], None, {}, stream=False)["tools"] == [PLAIN, RICH]
