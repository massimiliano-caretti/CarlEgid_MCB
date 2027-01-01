"""
I213 M6: schema conformance of the fine-tuning tools as `carlegid mcp-serve` describes them (every operation's input
and structured output against the MCP descriptor's per-operation schemas, JSON Schema 2020-12; annotations), the
jobs() table, the result event (job, resource links), the chat's read-only mode in an MCP call, resources/read of
the results only, and the task view of a status row (carlegid_cli/mcp_tasks.py). Fakes: tests/support/finetune_fakes.py.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

jsonschema = pytest.importorskip("jsonschema")

from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool  # noqa: E402
from engine.domains.science.mlresearch.training import run_files as files  # noqa: E402
from engine.integrations import mcp_resources, mcp_server  # noqa: E402
from tests.support.finetune_fakes import FakeTrainer, fake_machine, model_folders, write_results  # noqa: E402
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "integrations" / "cli"))
from carlegid_cli import mcp_tasks  # noqa: E402

OFFER = {"tools": ["finetune_read", "finetune_run"], "allow_modifying": ["finetune_run"]}


@pytest.fixture
def machine(services, monkeypatch):
    fake_machine(monkeypatch.setattr)
    trainer = FakeTrainer(steps=3, step_s=0.01)
    monkeypatch.setattr(services.shells, "start_background", trainer.start_background)
    services.settings.integrations["mcp_serve"] = dict(OFFER)
    return trainer


def _described(services) -> dict[str, dict]:
    return {item["name"]: item for item in mcp_server.describe(mcp_server.exposed_tools(services))}


def _valid(schema: dict, value: dict) -> bool:
    return jsonschema.Draft202012Validator(schema).is_valid(value)


def test_descriptors_carry_every_operation_and_the_annotations(services, machine):
    described = _described(services)
    read, run = described["finetune_read"], described["finetune_run"]
    assert read["annotations"] == {"readOnlyHint": True, "openWorldHint": False}
    assert run["annotations"] == {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False,
                                  "openWorldHint": False}
    for item, operations in ((read, {"plan", "status", "list", "compare", "checkpoints"}),
                             (run, {"start", "resume", "stop", "export"})):
        assert item["inputSchema"]["type"] == "object" and item["outputSchema"]["type"] == "object"
        for kind in ("inputSchema", "outputSchema"):
            assert {branch["if"]["properties"]["operation"]["const"] for branch in item[kind]["allOf"]} == operations
        jsonschema.Draft202012Validator.check_schema(item["inputSchema"])
        jsonschema.Draft202012Validator.check_schema(item["outputSchema"])
        assert "30 days" in item["description"]
    assert FinetuneRunTool().schema()["function"]["description"] == FinetuneRunTool.description     # model: unchanged
    assert _valid(run["inputSchema"], {"operation": "stop", "args": {"handle": "toy"}})
    assert not _valid(run["inputSchema"], {"operation": "start", "args": {"base_model": "/m"}})    # no data
    assert not _valid(read["inputSchema"], {"operation": "compare", "args": {"handles": ["one"]}})
    assert mcp_server.jobs(mcp_server.exposed_tools(services)) == {"finetune_run": {
        "operations": ["start", "resume"], "prefix": "ftj_", "status": {"tool": "finetune_read", "operation": "status"},
        "cancel": {"tool": "finetune_run", "operation": "stop"}}}
    services.settings.integrations["mcp_serve"] = {"tools": ["finetune_run"], "allow_modifying": ["finetune_run"]}
    assert mcp_server.jobs(mcp_server.exposed_tools(services)) == {}          # nobody could follow it: no task


def test_every_success_conforms_to_the_mcp_output_schema(services, machine, tmp_path):
    described = _described(services)
    context, _ = _context(services, project_root=tmp_path)
    base, data = model_folders(tmp_path)
    args = {"base_model": str(base), "data": str(data)}

    def call(tool, arguments):
        result = asyncio.run(tool.run(arguments, context))
        assert result.ok, result.output
        assert _valid(described[tool.name]["inputSchema"], arguments)
        assert _valid(described[tool.name]["outputSchema"], result.structured), result.structured
        return result

    call(FinetuneReadTool(), {"operation": "plan", "args": args})
    started = call(FinetuneRunTool(), {"operation": "start", "args": args})
    job = started.structured["job"]
    event = mcp_server.result_event("finetune_run", started)
    assert event["job"]["job"] == job and event["job"]["ttl_s"] == 30 * 86400
    machine.threads[-1].join(5)
    status = call(FinetuneReadTool(), {"operation": "status", "args": {"handle": job}})
    assert status.structured["status"] == files.FINISHED and status.structured["job_expires_at"]
    assert {item["kind"] for item in status.resources} == {"adapter", "merged_gguf", "metrics", "loss_chart", "plan"}
    assert "resources" in mcp_server.result_event("finetune_read", status)
    call(FinetuneReadTool(), {"operation": "list"})
    call(FinetuneReadTool(), {"operation": "compare", "args": {"handles": [job, started.structured["handle"]]}})
    run_dir = Path(started.structured["run_dir"])
    (run_dir / files.CHECKPOINTS / "checkpoint-3").mkdir(parents=True)
    files.update_json(run_dir / files.RUN, status=files.STOPPED)
    resumed = call(FinetuneRunTool(), {"operation": "resume", "args": {"handle": job}})
    machine.threads[-1].join(5)
    files.update_json(run_dir / files.RUN, status=files.RUNNING)
    call(FinetuneRunTool(), {"operation": "stop", "args": {"handle": resumed.structured["job"]}})
    bad = {**status.structured, "results": [{"uri": 1}]}
    assert not _valid(described["finetune_read"]["outputSchema"], bad)        # the per-operation shape is checked


def test_an_mcp_call_in_a_read_only_chat_is_refused_before_any_dialog(services, machine, tmp_path):
    base, data = model_folders(tmp_path)
    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], plan_mode=True)
    conversation = services.conversations.get_conversation(conversation["id"])
    events = []

    async def emit(event):
        events.append(event)

    result = asyncio.run(mcp_server.run_call(services, conversation, None, "finetune_run", {
        "operation": "start", "args": {"base_model": str(base), "data": str(data)}}, emit))
    assert not result.ok and not [event for event in events if event.type == "permission_request"]
    assert machine.started == []
    listed = asyncio.run(mcp_server.run_call(services, conversation, None, "finetune_read", {"operation": "list"},
                                             emit))
    assert listed.ok                                                           # reading is what plan mode allows


def test_resources_read_only_the_results(services, machine, tmp_path):
    from engine.domains.science.mlresearch.training import run_record

    run_dir = run_record.runs_root(services.settings) / "toy-1"
    files.write_json(run_dir / files.RUN, {"status": files.FINISHED})
    files.write_json(run_dir / files.PLAN, {"plan": {}})
    write_results(run_dir)
    (run_dir / "secret.txt").write_text("not a result")
    listed = mcp_resources.listed(services)
    assert len(listed) == 5 and all(set(item) == {"uri", "name", "title", "mimeType", "size"} for item in listed)
    plan = mcp_resources.read(services, (run_dir / files.PLAN).as_uri())
    assert plan[0]["mimeType"] == "application/json" and "plan" in plan[0]["text"]
    assert "not sent over MCP" in mcp_resources.read(services, (run_dir / "merged.Q4_K_M.gguf").as_uri())[0]["text"]
    for uri in ((run_dir / "secret.txt").as_uri(), (run_dir / "adapter" / "adapter_model.safetensors").as_uri(),
                (run_dir / ".." / "toy-1" / "secret.txt").as_uri(), (tmp_path / "x.json").as_uri(),
                "https://example.org/plan.json", "file://host/etc/passwd", run_dir.as_uri()):
        with pytest.raises(mcp_resources.ResourceNotFound):
            mcp_resources.read(services, uri)


@pytest.mark.parametrize("row, status", [
    ({"status": "running"}, "working"), ({"status": "waiting"}, "working"), ({"status": "finished"}, "completed"),
    ({"status": "stopped", "stop_requested": True}, "cancelled"), ({"status": "stopped"}, "completed"),
    ({"status": "resumable"}, "completed"), ({"status": "failed"}, "completed"),
    # a row with its own task_state (ask_agent): the job's `status` is the agent's and is not read
    ({"status": "running", "task_state": "cancelled"}, "cancelled"), ({"status": "COMPLETE", "task_state": "working"},
                                                                     "working"),
    ({"status": "waiting", "task_state": "completed"}, "completed"), ({"status": "x", "task_state": "failed"},
                                                                      "completed")])
def test_the_task_status_of_a_run(row, status):
    assert mcp_tasks.task_status(row) == status


def test_task_methods_need_the_extension_declared():
    bridge = mcp_tasks.TaskBridge(era=None)
    with pytest.raises(mcp_tasks.RpcError) as caught:
        bridge.handle("tasks/get", {"taskId": "ftj_x"}, {"extensions": {}}, {})
    assert caught.value.code == mcp_tasks.MISSING_REQUIRED_CLIENT_CAPABILITY
    assert caught.value.data == {"requiredCapabilities": {"extensions": {mcp_tasks.TASKS_EXTENSION: {}}}}
    assert bridge.as_task("finetune_run", {"operation": "start"}, {"ok": True, "job": {"job": "ftj_x"}}, {}) is None
