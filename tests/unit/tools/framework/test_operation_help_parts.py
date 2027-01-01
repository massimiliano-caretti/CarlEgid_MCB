"""
operation_help in parts (engine/tools/framework/operations.py): an operation whose detail exceeds MAX_HELP_CHARS
(fiscal_files create_invoice, October 2026) comes in parts that each fit and together carry its whole argument
schema; every operation that fits is returned exactly as before.
"""

from __future__ import annotations

import json
import re

from engine.tools.framework.operations import MAX_HELP_CHARS, operation_help, operation_keys, operation_specs


def _rebuild(lines: list[str]) -> dict:
    """The schema the block lines describe ("args: {...}", "args.invoice.supplier: {...}")."""
    root: dict = {}
    for line in lines:
        path, _, dump = line.partition(": ")
        names = path.split(".")[1:]
        if not names:
            root.update(json.loads(dump))
            continue
        node = root
        for name in names[:-1]:
            node = node.setdefault("properties", {})[name]
        node.setdefault("properties", {})[names[-1]] = json.loads(dump)
    return root


def test_create_invoice_schema_is_whole_through_its_parts(services):
    tool = services.tools.get("fiscal_files")
    spec = operation_specs(tool)["create_invoice"]
    first = operation_help(tool, "create_invoice")
    total = int(re.search(r"part 1 of (\d+)", first).group(1))
    assert total > 1 and "next: find_tools 'fiscal_files create_invoice 2'" in first
    parts = [operation_help(tool, "create_invoice", index) for index in range(1, total + 1)]
    assert all(len(part) <= MAX_HELP_CHARS and not part.endswith(" ...") for part in parts)
    assert parts[-1].split("\n")[1].endswith("(last):")
    lines = [line for part in parts for line in part.split("\n")[2:]]
    assert _rebuild(lines) == spec.args
    assert operation_help(tool, "create_invoice", total + 5) == parts[-1]         # past the end: the last part


def test_find_tools_query_names_the_part(services):
    import asyncio

    from engine.tools.framework.base import ToolContext
    from engine.tools.orchestration.turn_control import FindToolsTool

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          active_tools=["find_tools"])
    result = asyncio.run(FindToolsTool().run({"query": "fiscal_files create_invoice 2"}, context))
    assert "part 2 of" in result.output


def test_operations_that_fit_are_unchanged_byte_for_byte(services):
    checked, parted = 0, []
    for tool in services.tools.all():
        specs = operation_specs(tool)
        key, _ = operation_keys(tool)
        for operation, spec in specs.items():
            before = f"{tool.name} {key}={operation!r}: {spec.summary or '(no summary)'}\nArguments (JSON Schema): " + \
                json.dumps(spec.args, ensure_ascii=False, separators=(",", ":"))
            if spec.output_schema:
                before += "\nResult (JSON Schema): " + json.dumps(spec.output_schema, ensure_ascii=False,
                                                                  separators=(",", ":"))
            if len(before) <= MAX_HELP_CHARS:
                assert operation_help(tool, operation) == before
                assert operation_help(tool, operation, 3) == before          # a part number changes nothing
                checked += 1
            else:
                parted.append(f"{tool.name} {operation}")
    assert checked > 200 and parted == ["fiscal_files create_invoice"]
