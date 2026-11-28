"""
Fakes of the agent-task tests of the remote channels (tests/unit/integrations/channels/test_agent_tasks.py,
test_approval_relay.py, test_slack.py, test_teams.py, test_linear.py): an in-memory channel that records what it
sends (optionally with edits and files), a scripted runner that can wait for a permission decision, the pairing of a
channel with an owner account, and a wait helper. No network.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from engine.integrations.channels.common import Inbound
from tests.support.examples.channel import LoopbackChannel


class TaskChannel(LoopbackChannel):
    """A loopback channel that is 'running' without polling, records texts, edits and files."""
    supports_edit = False
    supports_files = False

    def __init__(self, services, runner=None, name: str = "loopback", edit: bool = False, files: bool = False, **kwargs):
        super().__init__(services, runner, **kwargs)
        self.name, self.label = name, name.title()
        self.config = dict(services.settings.integrations.get(name) or {})
        self.supports_edit, self.supports_files = edit, files
        self.edits: list[tuple[str, str]] = []
        self.files: list[tuple[str, str]] = []
        self.up = True

    @property
    def running(self) -> bool:
        return self.up

    async def send_status(self, address: Any, text: str) -> Any:
        await self.send_text(address, text)
        return f"status-{len(self.mailbox.sent)}"

    async def edit_status(self, address: Any, handle: Any, text: str) -> None:
        self.edits.append((str(handle), text))

    async def send_file(self, address: Any, file, caption: str = "") -> None:
        self.files.append((str(address), file.name))

    def texts(self) -> list[str]:
        return [text for _, text in self.mailbox.sent]


def pair(adapter, owner: str = "max", user_id: str | None = None) -> None:
    """The channel paired with the account `owner` (its direct chat has the same address), as the owner."""
    state = adapter.load_state()
    state.enabled, state.peer_id, state.address, state.peer_name, state.owner_user_id = True, owner, owner, owner.title(), user_id
    adapter.save_state(state)


def tasks_on(adapter, **tasks: Any) -> None:
    adapter.config = {**adapter.config, "max_messages_per_minute": 100, "tasks": {"enabled": True, **tasks}}


def message(sender: str, text: str, address: str | None = None, direct: bool = True) -> Inbound:
    return Inbound(sender_id=sender, address=address or sender, text=text, sender_name=sender.title(), direct=direct)


class ScriptedRunner:
    """
    A chat runner whose turns stream fixed events; a permission request waits (when `wait` is set) until the
    permission manager's resolve() is called for it, then the turn ends with the answer.
    """

    def __init__(self, services, events=None, answer: str = "Done: the tests pass.", wait: bool = False,
                 attachments: list[dict] | None = None, step_delay: float = 0.0):
        self.step_delay = step_delay
        self.services, self.requests, self.answer, self.wait = services, [], answer, wait
        self.events = list(events or [])
        self.attachments = attachments
        self.decisions: list[tuple[str, str]] = []
        self.resolved = asyncio.Event() if wait else None
        services.permissions.resolve = self._resolve

    def _resolve(self, request_id: str, decision: str) -> bool:
        self.decisions.append((request_id, decision))
        if self.resolved is not None:
            self.resolved.set()
        return True

    def validate(self, request) -> None:
        pass

    async def stream_turn(self, request):
        self.requests.append(request)
        for event in self.events:
            await asyncio.sleep(self.step_delay)
            yield f"data: {json.dumps(event)}\n\n"
            if event.get("type") == "permission_request" and self.resolved is not None:
                await self.resolved.wait()
                self.resolved.clear()
                yield f"data: {json.dumps({'type': 'permission_resolved', 'request_id': event['request_id']})}\n\n"
        self.services.conversations.add_message(request.conversation_id, "assistant", self.answer,
                                                attachments=self.attachments)
        yield f"data: {json.dumps({'type': 'message_start'})}\n\n"
        yield f"data: {json.dumps({'type': 'token', 'text': self.answer})}\n\n"
        yield 'data: {"type": "done"}\n\n'


async def until(condition, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.01)


async def idle(adapter) -> None:
    """Every queued task of the adapter has run."""
    await until(lambda: adapter._task_queue is None or (adapter._task_queue.empty()
                                                        and not getattr(adapter, "_task_running", False)))
