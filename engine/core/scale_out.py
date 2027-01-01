"""
The seams of CarlEgid's in-process state (I217 M7, scale-out readiness: design and interfaces only; docs/SCALE_OUT.md).

CarlEgid runs as ONE worker and stays so: on one GPU more parallel model requests raise the latency of each. These
protocols name the five places where a second worker would need shared state, with the methods the rest of the engine
already calls on today's in-memory implementations. Nothing depends on them yet; tests/unit/core/test_scale_out.py
checks that today's classes still provide them (a renamed or removed method fails there), so a later shared backend
has a fixed contract to implement:

  TurnRegistry      ChatRunner            the running and queued chat turns, their stream, stop and interjections
  TurnEvents        TurnBroadcast         one turn's stream events fanned out to its listeners, with a replay copy
  PermissionBroker  PermissionManager     the pending permission requests and their answers
  JobScheduler      SchedulerService      system jobs, background jobs and the due user tasks
  ModelAdmission    ModelQueue            the model queue of one GPU host (it stays per host: residency is local)

engine.core imports no other engine package, so the types the methods carry are written as Any here.
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Awaitable, Callable, Protocol, runtime_checkable


@runtime_checkable
class TurnRegistry(Protocol):
    def stream_turn(self, request: Any, detach_on_disconnect: bool = True) -> AsyncIterator[str]: ...

    def resume_stream(self, conversation_id: str) -> AsyncIterator[str]: ...

    def active_conversations(self, user_id: str | None = None, all_users: bool = True) -> list[str]: ...

    def is_busy(self, conversation_id: str) -> bool: ...

    def stop(self, conversation_id: str) -> bool: ...

    async def stop_and_wait(self, conversation_id: str, timeout_s: float = 10) -> None: ...

    def interject(self, conversation_id: str, text: str, attachment_ids: list[str] | None = None) -> bool: ...

    def chat_state(self, conversation_id: str) -> str: ...

    async def shutdown(self) -> None: ...


@runtime_checkable
class TurnEvents(Protocol):
    async def emit(self, event: Any) -> None: ...

    def flush(self) -> None: ...

    def finish(self) -> None: ...

    def subscribe(self, replay: bool = False) -> Any: ...

    def observe(self) -> Any: ...

    def unsubscribe(self, queue: Any) -> None: ...

    def replay_events(self) -> list[Any]: ...


@runtime_checkable
class PermissionBroker(Protocol):
    async def request(self, conversation_id: str, tool_name: str, arguments: dict, summary: str, emit: Any,
                      **options: Any) -> bool: ...

    async def confirm_destructive(self, conversation_id: str, tool_name: str, arguments: dict, summary: str,
                                  preview: dict, emit: Any) -> str: ...

    def conversation_of(self, request_id: str) -> str | None: ...

    def resolve(self, request_id: str, decision: str) -> bool: ...

    def refuse_unanswerable(self, request_id: str) -> bool: ...

    def cancel_conversation(self, conversation_id: str) -> None: ...

    def begin_turn(self, conversation_id: str) -> None: ...


@runtime_checkable
class JobScheduler(Protocol):
    def add_system_job(self, name: str, interval_s: float, action: Callable[[], Awaitable[None]],
                       run_soon: bool = False) -> None: ...

    def start(self) -> None: ...

    async def stop(self) -> None: ...

    def is_running(self) -> bool: ...

    def system_jobs(self) -> list[dict]: ...

    def running_jobs(self, user_id: str | None) -> list[dict]: ...

    def start_background_job(self, title: str, kind: str, user_id: str | None, work: Any) -> str: ...


@runtime_checkable
class ModelAdmission(Protocol):
    async def acquire(self, model: str, user_id: str | None, on_queued: Any = None,
                      conversation_id: str | None = None) -> Any: ...

    async def release(self, ticket: Any) -> None: ...

    async def would_wait(self, model: str, user_id: str | None, conversation_id: str | None = None) -> str: ...

    def snapshot(self) -> dict: ...

    def queued_chats(self) -> set[str]: ...

    def waited(self) -> dict[str, float]: ...


SEAMS: dict[str, tuple[type, str]] = {          # protocol -> (the protocol, "module:Class" implementing it today)
    "TurnRegistry": (TurnRegistry, "engine.agents.chat.runner:ChatRunner"),
    "TurnEvents": (TurnEvents, "engine.agents.runs.turn_broadcast:TurnBroadcast"),
    "PermissionBroker": (PermissionBroker, "engine.security.permissions.permission_manager:PermissionManager"),
    "JobScheduler": (JobScheduler, "engine.assistant.scheduler.scheduler_service:SchedulerService"),
    "ModelAdmission": (ModelAdmission, "engine.llm.catalogue.model_queue:ModelQueue"),
}
