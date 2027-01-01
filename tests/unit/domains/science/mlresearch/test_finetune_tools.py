"""
I213 M2: the two outcome-shaped fine-tuning tools. Their MCP shape (annotations per tool, outputSchema an object at
the root covering every operation), every success path's structuredContent valid in STRICT mode against its
operation's schema and the tool's, the stop asked through the run's files (and cleared by a resume), compare, the
plan saying whether the export's sample was read, and the owner-only refusals. Fakes as in test_ml_train_lora.py.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record
from engine.tools.framework.validation import OUTPUT_STRICT, check_structured
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora, run, shells, start_args  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context, no_gpu   # noqa: F401


def strict(tool, result, operation: str):
    checked = check_structured(tool, result, OUTPUT_STRICT, operation)
    assert checked.ok, checked.output
    assert checked.structured["operation"] == operation
    return checked


def test_the_mcp_shape_of_the_two_tools():
    read, write = FinetuneReadTool().definition(), FinetuneRunTool().definition()
    assert read.annotations.read_only_hint is True and read.annotations.open_world_hint is False
    assert write.annotations.read_only_hint is False and write.annotations.destructive_hint is False
    assert write.annotations.open_world_hint is False and write.annotations.idempotent_hint is False
    for definition, operations in ((read, {"plan", "status", "list", "compare", "checkpoints"}),
                                   (write, {"start", "resume", "stop", "export"})):
        assert definition.output_schema["type"] == "object" and "oneOf" not in definition.output_schema
        assert set(definition.output_schema["properties"]["operation"]["enum"]) == operations
    assert FinetuneRunTool().requires_confirmation({"operation": "start"}, None)
    assert not FinetuneRunTool().requires_confirmation({"operation": "stop"}, None)


def _active(services, handle: str, status: str = files.RUNNING) -> object:
    root = run_record.runs_root(services.settings)
    run_dir = root / handle
    (run_dir / files.CHECKPOINTS / "checkpoint-10").mkdir(parents=True)
    files.write_json(run_dir / files.RUN, {"status": status, "supervisor_pid": os.getpid()})
    files.write_json(run_dir / files.PLAN, {"python": "/env/bin/python", "limits": {"poll_s": 2}})
    files.write_json(run_dir / files.PROGRESS, {"step": 10, "loss": 0.5, "tokens": 800})
    return run_dir


def test_every_success_path_is_structured_and_valid(services, lora, folders, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    base, data = folders
    plan = strict(FinetuneReadTool(), run({"operation": "plan", "args": {"base_model": str(base), "data": str(data)}},
                                          context), "plan")
    assert plan.structured["plan"]["ok"] and "no manifest.json" in plan.structured["sample_unread"]
    start = strict(FinetuneRunTool(), run(start_args(base, data), context), "start")
    handle = start.structured["handle"]
    strict(FinetuneReadTool(), run({"operation": "status", "args": {"handle": handle}}, context), "status")
    listed = strict(FinetuneReadTool(), run({"operation": "list"}, context), "list")
    assert [row["handle"] for row in listed.structured["runs"]] == [handle]
    other = _active(services, "other-1", files.STOPPED)
    compared = strict(FinetuneReadTool(), run({"operation": "compare", "args": {"handles": [handle, other.name]}},
                                              context), "compare")
    assert [row["handle"] for row in compared.structured["runs"]] == [handle, "other-1"]
    resumed = strict(FinetuneRunTool(), run({"operation": "resume", "args": {"handle": "other-1"}}, context), "resume")
    assert resumed.structured["from_checkpoint"] == "checkpoint-10"


def test_stop_asks_the_supervisor_and_a_resume_clears_it(services, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    run_dir = _active(services, "toy-1")
    stopped = strict(FinetuneRunTool(), run({"operation": "stop", "args": {"handle": "toy-1"}}, context), "stop")
    assert stopped.structured["requested"] is True and files.read_json(run_dir / files.STOP_REQUEST)["reason"]
    files.write_json(run_dir / files.RUN, {"status": files.STOPPED, "reason": "stopped by the owner"})
    again = run({"operation": "stop", "args": {"handle": "toy-1"}}, context)
    assert not again.ok and "not running" in again.output
    assert run({"operation": "resume", "args": {"handle": "toy-1"}}, context).ok
    assert not (run_dir / files.STOP_REQUEST).exists()
    assert not run({"operation": "stop", "args": {"handle": "../x"}}, context).ok


def test_compare_and_status_name_a_missing_run(services, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    _active(services, "toy-1")
    for call in ({"operation": "status", "args": {"handle": "nope"}},
                 {"operation": "compare", "args": {"handles": ["toy-1", "nope"]}}):
        result = run(call, context)
        assert not result.ok and "nope" in result.output


@pytest.mark.parametrize("call", [{"operation": "stop", "args": {"handle": "toy-1"}},
                                  {"operation": "resume", "args": {"handle": "toy-1"}}])
def test_a_network_user_never_stops_or_resumes(services, shells, tmp_path, call):
    _active(services, "toy-1")
    context, _ = _context(services, restricted=True, project_root=tmp_path)
    result = run(call, context)
    assert not result.ok and "owner" in result.output and shells[0] == []


def test_the_operations_are_not_in_ml_train_any_more():
    from engine.domains.science.mlresearch.tools import MlTrainTool

    assert not {"lora_plan", "lora_start"} & set(MlTrainTool.operations)
    assert asyncio.run(FinetuneRunTool().run({"operation": "nope"}, None)).ok is False


# --------------------------------------------------------------------------- #
# I213 M5 / D116: offered by carlegid mcp-serve
# --------------------------------------------------------------------------- #

def test_mcp_serve_offers_them_only_when_named_and_the_run_tool_only_when_allowed(services):
    from engine.integrations import mcp_server

    services.settings.integrations["mcp_serve"] = {"tools": ["finetune_read", "finetune_run"]}
    assert set(mcp_server.exposed_tools(services)) == {"finetune_read"}       # finetune_run changes things
    services.settings.integrations["mcp_serve"] = {"tools": ["finetune_read", "finetune_run"],
                                                   "allow_modifying": ["finetune_run"]}
    offered = mcp_server.exposed_tools(services)
    assert set(offered) == {"finetune_read", "finetune_run"}
    described = {item["name"]: item for item in mcp_server.describe(offered)}
    assert described["finetune_read"]["annotations"]["readOnlyHint"] is True
    assert described["finetune_run"]["annotations"]["destructiveHint"] is False
    assert described["finetune_run"]["outputSchema"]["type"] == "object"
    services.settings.integrations["mcp_serve"] = {}
    assert "finetune_read" not in mcp_server.exposed_tools(services)           # never by default


def test_an_mcp_list_call_returns_its_structured_result(services, tmp_path):
    from engine.integrations import mcp_server

    _active(services, "toy-1", files.STOPPED)
    services.settings.integrations["mcp_serve"] = {"tools": ["finetune_read"]}
    conversation = {**services.conversations.create_conversation(), "code_folder": str(tmp_path)}

    async def emit(event):
        return None
    result = asyncio.run(mcp_server.run_call(services, conversation, None, "finetune_read", {"operation": "list"},
                                             emit))
    assert result.ok, result.output
    assert result.structured["operation"] == "list" and result.structured["runs"][0]["handle"] == "toy-1"
