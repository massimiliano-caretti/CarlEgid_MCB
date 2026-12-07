"""
`carlegid mcp-serve`, revision 2026-07-28: the `io.modelcontextprotocol/tasks` extension (SEP-2663, checked against
modelcontextprotocol.io/seps/2663-tasks-extension and tasks.extensions.modelcontextprotocol.io on 2026-11-14), for
the long-running jobs of the engine (I213 M3: the fine-tuning runs, engine/integrations/mcp_server.py jobs()).

The base, for EVERY revision, is the tool itself: finetune_run start answers at once with an opaque job handle, then
finetune_read status / finetune_run stop take it. On top of that, ONLY when a 2026-07-28 request declares the
extension (params._meta clientCapabilities.extensions["io.modelcontextprotocol/tasks"]; "A server MUST NOT return
CreateTaskResult to a client that did not include the extension capability on its request"):

  tools/call of a job operation (the engine's `jobs`: finetune_run start / resume) -> its permission dialog first, as an
                 input_required round trip ("SHOULD resolve all MRTR exchanges synchronously before responding with a
                 CreateTaskResult"), then, when the call started a job, a CreateTaskResult {resultType: "task", taskId
                 = the job handle, status "working", statusMessage, createdAt, lastUpdatedAt, ttlMs = the handle's
                 lifetime, pollIntervalMs}. The task is durable before the answer (the engine wrote job.json), and it
                 is persisted by the engine, not here: tasks/get works after a restart of the CLI or of the engine.
                 A refused or failed call stays an ordinary CallToolResult (no task was created).
  tasks/get      {taskId} -> the Task from the job's status call (the engine's finetune_read status, through the same
                 permission path as any call): ACTIVE states -> working (statusMessage = the progress line);
                 finished, stopped by a guard, interrupted (resumable) -> completed with `result` = the status call's
                 CallToolResult; failed / refused -> completed with an isError result ("failed" is only for protocol
                 faults); stopped by the owner (finetune_run stop, tasks/cancel) -> cancelled.
                 A pending confirmation of the task (below) -> input_required with its inputRequests.
  tasks/update   {taskId, inputResponses} -> an empty acknowledgement; the response to the task's pending
                 confirmation (its key) resolves the engine's dialog (anything but an accepted, offered choice is a
                 refusal); responses to keys that are not outstanding are ignored, as the SEP asks.
  tasks/cancel   {taskId} -> the job's cancel call (finetune_run stop: a checkpoint, then the GPU freed) starts in the
                 engine through the same permission path as any call, then an empty acknowledgement (cooperative: a
                 job that already ended is acknowledged too). When that call raises a permission dialog (today
                 finetune_run's default policy is "ask" for every operation), the dialog becomes the task's pending
                 confirmation: tasks/get shows it as input_required (a form elicitation, key "permission-<n>", never
                 reused), tasks/update answers it. Without form elicitation declared, or with no answer within the
                 permission timeout, or when the client closes stdin, it is denied and the job runs on.
  errors         an unknown or expired taskId: -32602 ("Failed to retrieve task: Task not found / has expired"); one of
                 these methods from a request that does not declare the extension: -32021 (Missing Required Client
                 Capability) with data.requiredCapabilities.

ask_agent (engine/integrations/mcp_agents.py, 2026-12-01) is the second job tool: its mcp_job names no operation
(every call that answers a job handle is a task) and a `background` argument, which the CLI sets to true itself
(engine_arguments) when the request declares the extension and the client did not set it; the agent then runs in the
engine's background and the call answers at once with its handle (aaj_...). tasks/get calls ask_agent_status and
tasks/cancel ask_agent_stop, both with {"handle"} alone (an empty operation in the jobs table). Their status row
carries `task_state` (working, completed, failed, cancelled), read first by task_status(), so the agent's own
`status` (COMPLETE, PARTIAL, ...) stays the agent's: failed -> completed with an isError result, as for a job above.
The result of a completed task is the status call's CallToolResult: the agent's result as ask_agent gives it
(structuredContent: agent, status, report, files, refused, plus the task fields). The jobs live in the engine
process: an engine restart forgets them (tasks/get: Task not found).

Progress notifications are never sent: a call here is open only for an instant, and the task's own status is the
progress (2026-07-28 has no session to notify outside a call). A dialog the engine raises inside a status call (an
owner policy "ask" on finetune_read) is denied. Pending confirmations live in this process only: when it ends, the
engine call ends with it and its dialog is refused there.
"""

from __future__ import annotations

import itertools
import threading
import time
from typing import TYPE_CHECKING, Any

from carlegid_cli.acp import DENY, INVALID_PARAMS, RpcError
from carlegid_cli.client import BackgroundStream, EngineError

if TYPE_CHECKING:
    from carlegid_cli.mcp_modern import ModernEra

TASKS_EXTENSION = "io.modelcontextprotocol/tasks"
MISSING_REQUIRED_CLIENT_CAPABILITY = -32021
TASK_METHODS = ("tasks/get", "tasks/update", "tasks/cancel")
POLL_INTERVAL_MS = 5000
ISO = "%Y-%m-%dT%H:%M:%SZ"
ACTIVE = ("waiting", "running", "paused", "starting")
TASK_STATES = ("working", "completed", "failed", "cancelled")     # a status row's own task_state (ask_agent)
ERRORED = ("failed", "refused")
FIRST_EVENT_S = 5.0                 # how long tasks/cancel waits for the stop call's dialog or result


class Pending:
    """A confirmation the task waits for: the engine's dialog, its input key, its choices and its call's events."""

    def __init__(self, key: str, question: dict, choices: tuple, stream: BackgroundStream):
        self.key, self.question, self.choices, self.stream = key, question, choices, stream
        self.timer: threading.Timer | None = None


def declares_tasks(capabilities: dict) -> bool:
    extensions = capabilities.get("extensions") if isinstance(capabilities, dict) else None
    return isinstance(extensions, dict) and isinstance(extensions.get(TASKS_EXTENSION), dict)


def target_arguments(target: dict, task_id: str) -> dict:
    """The arguments of a status / cancel call: {"operation", "args": {"handle"}}, or {"handle"} without operation."""
    operation = str(target.get("operation") or "")
    return {"operation": operation, "args": {"handle": task_id}} if operation else {"handle": task_id}


def _now() -> str:
    return time.strftime(ISO, time.gmtime())


def task_status(structured: dict) -> str:
    """The task status of a job's status row (module docstring)."""
    state = structured.get("task_state")
    if state in TASK_STATES:                       # the row says it: the job's own `status` is not read
        return "completed" if state == "failed" else str(state)
    status = str(structured.get("status") or "")
    if status in ACTIVE:
        return "working"
    if status == "stopped" and structured.get("stop_requested"):
        return "cancelled"
    return "completed"


class TaskBridge:
    """The tasks extension of one McpServer's modern era (module docstring)."""

    def __init__(self, era: "ModernEra"):
        self.era = era
        self._jobs: dict[str, dict] | None = None
        self._pending: dict[str, Pending] = {}       # task id -> the confirmation it waits for
        self._keys = itertools.count(1)
        self._lock = threading.Lock()

    def jobs(self, refresh: bool = False) -> dict[str, dict]:
        """The engine's job tools (GET /api/mcp-serve/tools "jobs"), asked once and again when a handle is unknown."""
        if self._jobs is None or refresh:
            answer = self.era.server.client.get("/api/mcp-serve/tools") or {}
            self._jobs = answer.get("jobs") if isinstance(answer.get("jobs"), dict) else {}
        return self._jobs

    # -- tools/call -> CreateTaskResult -------------------------------------------

    def engine_arguments(self, name: str, arguments: dict, capabilities: dict) -> dict:
        """
        The arguments a call sends to the engine: for a job tool with a `background` argument (ask_agent) and a
        request that declares the extension, that argument set to true unless the client set it (module docstring).
        """
        if not declares_tasks(capabilities):
            return arguments
        flag = (self.jobs().get(name) or {}).get("background")
        if not isinstance(flag, str) or not flag or flag in arguments:
            return arguments
        return {**arguments, flag: True}

    def as_task(self, name: str, arguments: dict, event: dict | None, capabilities: dict) -> dict | None:
        """The CreateTaskResult of a call that started a job, None for every other call (an ordinary result)."""
        if event is None or not event.get("ok") or not declares_tasks(capabilities):
            return None
        job = self.jobs().get(name)
        handle = (event.get("job") or {}).get("job")
        operations = job.get("operations") if job else None
        if not job or not handle or (operations and str(arguments.get("operation") or "") not in operations):
            return None
        info = event["job"]
        structured = event.get("structured") or {}
        record = structured.get("record") if isinstance(structured.get("record"), dict) else {}
        from carlegid_cli.mcp_modern import META_SERVER_INFO, SERVER_INFO

        return {"resultType": "task", "taskId": handle, "status": "working",
                "statusMessage": str(record.get("progress") or structured.get("progress") or structured.get("when")
                                     or "started"),
                "createdAt": str(info.get("issued_at") or _now()), "lastUpdatedAt": _now(),
                "ttlMs": int(info.get("ttl_s") or 0) * 1000 or None, "pollIntervalMs": POLL_INTERVAL_MS,
                "_meta": {META_SERVER_INFO: dict(SERVER_INFO)}}

    # -- tasks/* ------------------------------------------------------------------

    def handle(self, method: str, params: dict, capabilities: dict, info: dict) -> dict:
        if not declares_tasks(capabilities):
            raise RpcError(MISSING_REQUIRED_CLIENT_CAPABILITY, "Missing required client capability",
                           {"requiredCapabilities": {"extensions": {TASKS_EXTENSION: {}}}})
        task_id = params.get("taskId")
        if not isinstance(task_id, str) or not task_id:
            raise RpcError(INVALID_PARAMS, f"{method} needs a taskId")
        job = self._job_of(task_id)
        status_call = self._call(job["status"], task_id, info)
        structured = status_call.get("structured") if status_call.get("ok") else None
        if not isinstance(structured, dict):
            expired = "expired" in str(status_call.get("output") or "")
            raise RpcError(INVALID_PARAMS, f"Failed to retrieve task: Task {'has expired' if expired else 'not found'}")
        from carlegid_cli.mcp_modern import complete

        if method == "tasks/get":
            return complete(self._task(task_id, structured, status_call))
        if method == "tasks/cancel":
            self._cancel(job["cancel"], task_id, info, capabilities)
        else:
            self._update(task_id, params.get("inputResponses"))
        return complete({})

    def _job_of(self, task_id: str) -> dict:
        for refresh in (False, True):
            for job in self.jobs(refresh).values():
                if job.get("prefix") and task_id.startswith(job["prefix"]):
                    return job
        raise RpcError(INVALID_PARAMS, "Failed to retrieve task: Task not found")

    # -- the pending confirmation of a cancel -------------------------------------

    def _cancel(self, target: dict, task_id: str, info: dict, capabilities: dict) -> None:
        with self._lock:
            if task_id in self._pending:
                return                                     # a stop already waits for its confirmation
        body = {"conversation_id": self.era._conversation(info), "name": target["tool"],
                "arguments": target_arguments(target, task_id)}
        stream = BackgroundStream(self.era.server.client.stream_chat(body, path="/api/mcp-serve/call"))
        from carlegid_cli.mcp_modern import elicitation_allowed

        deadline = time.monotonic() + FIRST_EVENT_S
        while time.monotonic() < deadline:
            try:
                event = stream.next(timeout=0.2)
            except StopIteration:
                return
            if event is None:
                continue
            if event.get("type") == "permission_request":
                if elicitation_allowed(capabilities):
                    self._ask(task_id, event, stream)
                    return
                self.era.server.log("tasks/cancel: the request declares no elicitation: the stop is denied")
                self._decide(event, DENY)
            elif event.get("type") == "tool_result" and not event.get("ok"):
                self.era.server.log(f"tasks/cancel {task_id[:12]}...: {event.get('output')}")
        self._drain(stream)

    def _ask(self, task_id: str, event: dict, stream: BackgroundStream) -> None:
        from carlegid_cli.mcp_modern import MODERN_CHOICES, MODERN_DESTRUCTIVE_CHOICES

        choices = MODERN_DESTRUCTIVE_CHOICES if event.get("destructive") else MODERN_CHOICES
        pending = Pending(f"permission-{next(self._keys)}", event, choices, stream)
        pending.timer = threading.Timer(self.era.server.permission_timeout, self._expire, args=(task_id, pending))
        pending.timer.daemon = True
        with self._lock:
            self._pending[task_id] = pending
        pending.timer.start()

    def _input_requests(self, pending: Pending) -> dict:
        from carlegid_cli.mcp_serve import decision_schema, permission_message

        return {pending.key: {"method": "elicitation/create",
                              "params": {"mode": "form", "message": permission_message(pending.question),
                                         "requestedSchema": decision_schema(pending.choices, "2026-07-28")}}}

    def _update(self, task_id: str, responses: Any) -> None:
        from carlegid_cli.mcp_modern import decision_from

        with self._lock:
            pending = self._pending.get(task_id)
            if pending is None or not isinstance(responses, dict) or pending.key not in responses:
                return                                     # nothing outstanding under that key: ignored
            del self._pending[task_id]
        if pending.timer is not None:
            pending.timer.cancel()
        self._decide(pending.question, decision_from(responses[pending.key], pending.choices))
        self._drain(pending.stream)

    def _expire(self, task_id: str, pending: Pending) -> None:
        with self._lock:
            if self._pending.get(task_id) is not pending:
                return
            del self._pending[task_id]
        self.era.server.log("no answer to the stop's permission request: denied")
        self._decide(pending.question, DENY)
        self._drain(pending.stream)

    def _decide(self, question: dict, decision: str) -> None:
        try:
            self.era.server.client.resolve_permission(str(question.get("request_id") or ""), decision)
        except EngineError as exc:
            self.era.server.log(f"could not send the decision: {exc.detail}")

    def _drain(self, stream: BackgroundStream) -> None:
        """The rest of a call nobody waits for, read in the background; a further dialog is denied."""
        def run() -> None:
            while True:
                try:
                    event = stream.next(timeout=1.0)
                except StopIteration:
                    return
                if event is not None and event.get("type") == "permission_request":
                    self._decide(event, DENY)
        threading.Thread(target=run, daemon=True).start()

    def close(self) -> None:
        """stdin closed: every pending confirmation is refused."""
        with self._lock:
            pending, self._pending = list(self._pending.values()), {}
        for item in pending:
            if item.timer is not None:
                item.timer.cancel()
            self._decide(item.question, DENY)
            self._drain(item.stream)

    # -- engine calls -------------------------------------------------------------

    def _call(self, target: dict, task_id: str, info: dict) -> dict:
        """One engine call (status or cancel) in the modern chat; a dialog it raises is denied (docstring)."""
        body = {"conversation_id": self.era._conversation(info), "name": target["tool"],
                "arguments": target_arguments(target, task_id)}
        result: dict = {}
        try:
            for event in self.era.server.client.stream_chat(body, path="/api/mcp-serve/call"):
                if event.get("type") == "permission_request":
                    self.era.server.client.resolve_permission(str(event.get("request_id") or ""), DENY)
                elif event.get("type") == "tool_result":
                    result = event
        except EngineError as exc:
            raise RpcError(-32603, f"the engine did not answer: {exc.detail}") from exc
        return result

    def _task(self, task_id: str, structured: dict, status_call: dict) -> dict:
        status = task_status(structured)
        task: dict[str, Any] = {"taskId": task_id, "status": status,
                                "statusMessage": str(structured.get("progress") or structured.get("status") or ""),
                                "createdAt": str(structured.get("job_issued_at") or _now()), "lastUpdatedAt": _now(),
                                "ttlMs": None, "pollIntervalMs": POLL_INTERVAL_MS}
        issued, expires = structured.get("job_issued_at"), structured.get("job_expires_at")
        if isinstance(issued, str) and isinstance(expires, str):
            try:
                span = time.mktime(time.strptime(expires, ISO)) - time.mktime(time.strptime(issued, ISO))
                task["ttlMs"] = max(0, int(span * 1000))          # from creation (SEP-2663 Task.ttlMs)
            except ValueError:
                pass
        with self._lock:
            pending = self._pending.get(task_id)
        if pending is not None and status == "working":
            task["status"] = "input_required"
            task["statusMessage"] = "the stop waits for your permission"
            task["inputRequests"] = self._input_requests(pending)
        if status == "completed":
            result = self.era.server._call_result(status_call, "2026-07-28")
            state = structured.get("task_state")
            failed = state == "failed" if state in TASK_STATES else str(structured.get("status") or "") in ERRORED
            if failed:
                result["isError"] = True                  # the job failed: a tool error, never "failed"
            task["result"] = result
        return task
