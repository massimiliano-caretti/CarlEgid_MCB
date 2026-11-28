"""
I213 M6: the fine-tuning jobs through `carlegid mcp-serve` with the official MCP SDK client (`mcp`, skipped when it is
not installed) over stdio: the real CLI server in front of a real engine in process (tests/support/
mcp_finetune_double.py; only the machine and the trainer are fakes, tests/support/finetune_fakes.py: no GPU, no
training, no download).

  2025-11-25 (ClientSession, the handshake)  list (annotations, per-operation schemas), plan, start (asked with
             elicitation) -> status -> stop -> status (results as resource links, resources/read), the refusal paths:
             no answer, decline, an unknown and an expired job handle (tool errors), a resource that is not a result
  2026-07-28 (Client, server/discover) with the io.modelcontextprotocol/tasks extension declared (a ClientExtension
             of the test: the SDK has the claim mechanism, not this extension): start answers a task (taskId = the
             job handle) after its input_required permission round, tasks/get, tasks/update, tasks/cancel = stop
             until "cancelled"; without the extension declared start is an ordinary result and tasks/get is -32021
  read-only  finetune_run not allowed: not listed, a call is -32602; the chat in "Plan first" mode: start refused
  restart    a job handle still answers after the engine (and mcp-serve) restarted, and resume continues the run
  network    the doubles run under the suite's network guard: no connection leaves the machine (no download)

Each case starts the double (a few seconds: build_services); the whole module stays well under a minute.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Literal

import pytest

mcp = pytest.importorskip("mcp")
anyio = pytest.importorskip("anyio")
types = pytest.importorskip("mcp.types")

from mcp import Client, ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.extension import ClientExtension, ResultClaim  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from mcp.shared.exceptions import MCPError  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DOUBLE = ROOT / "tests" / "support" / "mcp_finetune_double.py"
TASKS = "io.modelcontextprotocol/tasks"


@pytest.fixture(autouse=True)
def _offline(tmp_path):
    """Every double of the test ran under the network guard and nothing tried to leave the machine."""
    yield
    reports = list(tmp_path.rglob("network_guard.json"))
    assert reports and all(json.loads(report.read_text()) == [] for report in reports)


def _parameters(folder: Path, mode: str = "on", **env) -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=[str(DOUBLE), str(folder), mode],
                                 env={**os.environ, **env}, cwd=str(ROOT))


class Answer:
    """The elicitation callback: what the 'user' answers to the permission dialog."""

    def __init__(self):
        self.mode, self.asked = "allow", []

    async def __call__(self, context, params):
        self.asked.append(params.message)
        if self.mode == "silent":
            await anyio.sleep(3)                               # longer than the double's permission timeout
        if self.mode == "decline":
            return types.ElicitResult(action="decline")
        return types.ElicitResult(action="accept", content={"decision": "allow_once"})


def _start_args(folder: Path) -> dict:
    from tests.support.finetune_fakes import model_folders

    base, data = model_folders(folder / "models")
    return {"operation": "start", "args": {"name": "toy", "base_model": str(base), "data": str(data)}}


async def _status(call, handle: str) -> dict:
    result = await call("finetune_read", {"operation": "status", "args": {"handle": handle}})
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def _until(call, handle: str, predicate, seconds: float = 20.0) -> dict:
    deadline = time.monotonic() + seconds
    while True:
        row = await _status(call, handle)
        if predicate(row) or time.monotonic() > deadline:
            return row
        await anyio.sleep(0.2)


def _expire(run_dir: str) -> None:
    job = Path(run_dir) / "job.json"
    data = json.loads(job.read_text())
    for entry in data["handles"]:
        entry["expires_at"] = 0
    job.write_text(json.dumps(data))


# --------------------------------------------------------------------------- #
# 2025-11-25
# --------------------------------------------------------------------------- #

def test_the_handshake_revision_start_status_stop_results_and_refusals(tmp_path):
    answer = Answer()

    async def scenario():
        async with stdio_client(_parameters(tmp_path, CARLEGID_DOUBLE_PERMISSION_TIMEOUT="1")) as streams:
            async with ClientSession(*streams, elicitation_callback=answer) as session:
                initialized = await session.initialize()
                assert initialized.protocol_version == "2025-11-25"
                assert initialized.capabilities.resources is not None
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert set(tools) == {"finetune_read", "finetune_run"}
                run_tool = tools["finetune_run"]
                assert run_tool.annotations.read_only_hint is False and run_tool.annotations.destructive_hint is False
                assert "valid 30 days" in run_tool.description
                branches = {branch["if"]["properties"]["operation"]["const"]: branch["then"]
                            for branch in run_tool.input_schema["allOf"]}
                assert branches["start"]["properties"]["args"]["required"] == ["base_model", "data"]
                start = _start_args(tmp_path)
                plan = await session.call_tool("finetune_read", {"operation": "plan", "args": start["args"]})
                assert not plan.is_error and plan.structured_content["plan"]["ok"] is True

                answer.mode = "silent"                                     # no answer: a refusal
                refused = await session.call_tool("finetune_run", start)
                assert refused.is_error
                answer.mode = "decline"
                declined = await session.call_tool("finetune_run", start)
                assert declined.is_error and len(answer.asked) == 2

                answer.mode = "allow"
                started = await session.call_tool("finetune_run", start)
                assert not started.is_error, started.content[0].text
                job = started.structured_content["job"]
                assert job.startswith("ftj_") and len(job) > 40 and started.structured_content["record"]["status"]
                running = await _until(session.call_tool, job, lambda row: (row.get("step") or 0) >= 3)
                assert running["status"] == "running" and running["tokens_per_s"] > 0
                assert running["total_steps"] > running["step"] and running["eta_s"] is not None
                assert running["temperature_c"] == {"GPU": 64.0} and running["memory_mb"]["estimated"]
                stopped = await session.call_tool("finetune_run", {"operation": "stop", "args": {"handle": job}})
                assert not stopped.is_error and stopped.structured_content["requested"] is True
                row = await _until(session.call_tool, job, lambda row: row["status"] == "stopped")
                assert row["stop_requested"] and row["latest_checkpoint"]
                kinds = {item["kind"]: item for item in row["results"]}
                assert set(kinds) == {"adapter", "merged_gguf", "metrics", "loss_chart", "plan"}

                result = await session.call_tool("finetune_read", {"operation": "status", "args": {"handle": job}})
                links = {item.uri: item for item in result.content if item.type == "resource_link"}
                embedded = [item for item in result.content if item.type == "resource"]
                assert len(links) == 5 and all(link.size is not None and link.mime_type for link in links.values())
                assert {item.resource.mime_type for item in embedded} == {"application/json"}   # metrics, plan
                metrics = await session.read_resource(kinds["metrics"]["uri"])
                assert json.loads(metrics.contents[0].text)["tokens_per_s"] == 1200.0
                chart = await session.read_resource(kinds["loss_chart"]["uri"])
                assert chart.contents[0].mime_type == "image/png" and chart.contents[0].blob
                gguf = await session.read_resource(kinds["merged_gguf"]["uri"])
                assert "not sent over MCP" in gguf.contents[0].text              # never a blob of a model
                adapter = await session.read_resource(kinds["adapter"]["uri"])
                assert {item["name"] for item in json.loads(adapter.contents[0].text)["files"]} == {
                    "adapter_config.json", "adapter_model.safetensors"}
                listed = await session.list_resources()
                assert {str(item.uri) for item in listed.resources} == {item["uri"] for item in row["results"]}
                with pytest.raises(MCPError) as caught:
                    await session.read_resource((tmp_path / "models" / "base" / "config.json").as_uri())
                assert caught.value.code == -32602

                unknown = await session.call_tool("finetune_read", {"operation": "status",
                                                                    "args": {"handle": "ftj_" + "x" * 43}})
                assert unknown.is_error and "unknown handle" in unknown.content[0].text
                _expire(started.structured_content["run_dir"])
                expired = await session.call_tool("finetune_run", {"operation": "stop", "args": {"handle": job}})
                assert expired.is_error and "expired" in expired.content[0].text

    anyio.run(scenario)


# --------------------------------------------------------------------------- #
# 2026-07-28 and the tasks extension
# --------------------------------------------------------------------------- #

class TaskCreated(types.Result):
    result_type: Literal["task"]
    task_id: str
    status: str
    status_message: str | None = None
    created_at: str | None = None
    ttl_ms: int | None = None
    poll_interval_ms: int | None = None


class TaskParams(types.RequestParams):
    task_id: str


class UpdateParams(TaskParams):
    input_responses: dict = {}


class GetTask(types.Request[TaskParams, Literal["tasks/get"]]):
    method: Literal["tasks/get"] = "tasks/get"
    params: TaskParams


class UpdateTask(types.Request[UpdateParams, Literal["tasks/update"]]):
    method: Literal["tasks/update"] = "tasks/update"
    params: UpdateParams


class CancelTask(types.Request[TaskParams, Literal["tasks/cancel"]]):
    method: Literal["tasks/cancel"] = "tasks/cancel"
    params: TaskParams


class TaskState(types.Result):
    task_id: str
    status: str
    status_message: str | None = None
    ttl_ms: int | None = None
    input_requests: dict | None = None
    result: dict | None = None


class Tasks(ClientExtension):
    """
    The client side of the tasks extension on the SDK's claim mechanism: the extension is declared in every
    request's clientCapabilities and a resultType "task" parses as TaskCreated. The test drives the rounds itself
    (session.call_tool with allow_claimed), so the resolver, which would have to wait for the job's end, is not used.
    """

    identifier = TASKS

    def __init__(self):
        self.created: list[TaskCreated] = []

    def claims(self):
        async def resolve(result: TaskCreated, context) -> types.CallToolResult:
            self.created.append(result)
            return types.CallToolResult(content=[types.TextContent(type="text", text=result.task_id)])

        return [ResultClaim(result_type="task", model=TaskCreated, resolve=resolve)]


def test_the_2026_revision_with_the_tasks_extension(tmp_path):
    answer = Answer()

    async def scenario():
        async with Client(_parameters(tmp_path), elicitation_callback=answer, extensions=[Tasks()]) as client:
            assert client.session.protocol_version == "2026-07-28"
            session = client.session
            start = _start_args(tmp_path)
            first = await session.call_tool("finetune_run", start, allow_input_required=True, allow_claimed=True)
            assert isinstance(first, types.InputRequiredResult)                     # the permission, before a task
            (key,) = first.input_requests
            allowed = types.ElicitResult(action="accept", content={"decision": "allow_once"})
            task = await session.call_tool("finetune_run", start, input_responses={key: allowed},
                                           request_state=first.request_state, allow_input_required=True,
                                           allow_claimed=True)
            assert isinstance(task, TaskCreated), task
            assert task.task_id.startswith("ftj_") and task.status == "working"
            assert task.ttl_ms == 30 * 24 * 3600 * 1000 and task.poll_interval_ms
            got = await session.send_request(GetTask(params=TaskParams(task_id=task.task_id)), TaskState)
            assert got.status == "working" and got.status_message
            await _until(client.call_tool, task.task_id, lambda row: (row.get("step") or 0) >= 2)
            await session.send_request(UpdateTask(params=UpdateParams(task_id=task.task_id,
                                                                      input_responses={"nothing": {}})),
                                       types.EmptyResult)                          # not outstanding: ignored
            await session.send_request(CancelTask(params=TaskParams(task_id=task.task_id)), types.EmptyResult)
            # finetune_run's default policy asks for every operation: the stop's dialog is the task's pending
            # confirmation, shown by tasks/get and answered with tasks/update
            got = await session.send_request(GetTask(params=TaskParams(task_id=task.task_id)), TaskState)
            assert got.status == "input_required", got
            (key,) = got.input_requests
            assert key.startswith("permission-") and got.input_requests[key]["method"] == "elicitation/create"
            await session.send_request(UpdateTask(params=UpdateParams(task_id=task.task_id, input_responses={
                key: {"action": "accept", "content": {"decision": "allow_once"}}})), types.EmptyResult)
            deadline = time.monotonic() + 20
            while got.status != "cancelled" and time.monotonic() < deadline:
                await anyio.sleep(0.2)
                got = await session.send_request(GetTask(params=TaskParams(task_id=task.task_id)), TaskState)
            assert got.status == "cancelled"
            with pytest.raises(MCPError) as caught:
                await session.send_request(GetTask(params=TaskParams(task_id="ftj_" + "y" * 43)), TaskState)
            assert caught.value.code == -32602 and "not found" in caught.value.message
            row = await _status(client.call_tool, task.task_id)
            _expire(str(Path(row["results"][0]["uri"][len("file://"):]).parent))
            with pytest.raises(MCPError) as caught:
                await session.send_request(GetTask(params=TaskParams(task_id=task.task_id)), TaskState)
            assert caught.value.code == -32602 and "expired" in caught.value.message

    anyio.run(scenario)


def test_without_the_extension_start_is_an_ordinary_result(tmp_path):
    answer = Answer()

    async def scenario():
        async with Client(_parameters(tmp_path), elicitation_callback=answer) as client:
            assert client.session.protocol_version == "2026-07-28"
            started = await client.call_tool("finetune_run", _start_args(tmp_path))
            assert not started.is_error and started.result_type == "complete"
            job = started.structured_content["job"]
            with pytest.raises(MCPError) as caught:
                await client.session.send_request(GetTask(params=TaskParams(task_id=job)), TaskState)
            assert caught.value.code == -32021
            assert not (await client.call_tool("finetune_run", {"operation": "stop",
                                                                 "args": {"handle": job}})).is_error

    anyio.run(scenario)


# --------------------------------------------------------------------------- #
# Read-only mode, restart
# --------------------------------------------------------------------------- #

def test_read_only_modes_refuse(tmp_path):
    async def scenario():
        async with stdio_client(_parameters(tmp_path / "a", "readonly")) as streams:
            async with ClientSession(*streams, elicitation_callback=Answer()) as session:
                await session.initialize()
                assert {tool.name for tool in (await session.list_tools()).tools} == {"finetune_read"}
                with pytest.raises(MCPError) as caught:
                    await session.call_tool("finetune_run", _start_args(tmp_path / "a"))
                assert caught.value.code == -32602
        answer = Answer()
        async with stdio_client(_parameters(tmp_path / "b", CARLEGID_DOUBLE_PLAN_MODE="1")) as streams:
            async with ClientSession(*streams, elicitation_callback=answer) as session:
                await session.initialize()
                refused = await session.call_tool("finetune_run", _start_args(tmp_path / "b"))
                assert refused.is_error and answer.asked == []                  # refused before any dialog
                listed = await session.call_tool("finetune_read", {"operation": "list"})
                assert not listed.is_error and listed.structured_content["runs"] == []

    anyio.run(scenario)


def test_a_job_handle_survives_an_engine_restart_and_resume_continues(tmp_path):
    answer = Answer()

    async def first() -> str:
        async with stdio_client(_parameters(tmp_path)) as streams:
            async with ClientSession(*streams, elicitation_callback=answer) as session:
                await session.initialize()
                started = await session.call_tool("finetune_run", _start_args(tmp_path))
                job = started.structured_content["job"]
                await _until(session.call_tool, job, lambda row: (row.get("step") or 0) >= 2)
                await session.call_tool("finetune_run", {"operation": "stop", "args": {"handle": job}})
                await _until(session.call_tool, job, lambda row: row["status"] == "stopped")
                return job

    async def second(job: str) -> None:
        async with stdio_client(_parameters(tmp_path)) as streams:               # a new engine on the same data
            async with ClientSession(*streams, elicitation_callback=answer) as session:
                await session.initialize()
                row = await _status(session.call_tool, job)
                assert row["status"] == "stopped" and row["job_expires_at"]
                resumed = await session.call_tool("finetune_run", {"operation": "resume", "args": {"handle": job}})
                assert not resumed.is_error, resumed.content[0].text
                assert resumed.structured_content["job"] != job and resumed.structured_content["from_checkpoint"]
                row = await _until(session.call_tool, resumed.structured_content["job"],
                                   lambda row: row["status"] == "running")
                assert row["status"] == "running"
                await session.call_tool("finetune_run", {"operation": "stop", "args": {"handle": job}})

    async def scenario():
        await second(await first())

    anyio.run(scenario)
