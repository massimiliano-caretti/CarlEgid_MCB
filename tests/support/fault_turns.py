"""
Helpers of the fault-injection scenarios (tests/integration/robustness): whole chat turns through ChatRunner on the
`services` fixture, with a fake model, injected OS / server errors and real (short) child processes.

  offline_turns(services, tools)   the engine offline (tests/unit/agents/runs/test_crash_resume.offline) with the
                                   turn's tools chosen and their permission dialogs answered "allow"
  answer_by_marker(services, ...)  a fake model that answers from a marker in the last user message (concurrent
                                   turns: the order of the calls is not fixed, the answer still is)
  run_turn / start_turn            a whole turn's stream events, or a running turn read up to an event
  live_processes(marker)           the host processes whose command line holds `marker` (pid namespaces of the
                                   sandbox included: their pid files would hold the namespace's own numbers)
  temp_leftovers(folder)           half-written files the atomic writer would leave (never any)
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

from engine.agents.chat.request import ChatTurnRequest
from engine.core.atomic_write import TEMP_SUFFIX
from tests.unit.agents.runs.test_crash_resume import MODEL, ScriptedModel, offline

MARKER_SECONDS = "86{}.5"                 # `sleep 86<n>.5`: a command line no other program on the machine has


def offline_turns(services, scripts, tools=("read_file",)) -> ScriptedModel:
    """The engine offline with `scripts` as the model's answers; `tools` offered to every turn, without dialogs."""
    scripted = offline(services, scripts)
    chosen = [services.tools.get(name) for name in tools]

    async def select(*args, **kwargs):
        return chosen
    services.tool_selector.select = select
    for name in tools:
        services.permissions.set_policy(name, "auto")
    return scripted


def answer_by_marker(services, answers: dict[str, list], delay_s: float = 0.0) -> dict[str, list]:
    """
    The model answers the script of the first marker found in the last user message, one script per call of that
    marker's turn ({"ANNA": [[chunk...], [chunk...]]}). Returns the messages each marker's calls received.
    """
    seen: dict[str, list] = {marker: [] for marker in answers}
    pending = {marker: list(scripts) for marker, scripts in answers.items()}

    def chat_stream(model, messages, tools=None, think=None, options=None):
        last = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        marker = next(name for name in answers if name in str(last))
        seen[marker].append(messages)
        script = pending[marker].pop(0) if pending[marker] else [{"message": {"content": f"{marker} done."},
                                                                  "done": True}]

        async def stream():
            await asyncio.sleep(delay_s)                  # both turns are inside a model call at the same time
            for chunk in script:
                if callable(chunk):
                    await chunk()
                else:
                    yield chunk
        return stream()

    services.ollama.chat_stream = chat_stream
    return seen


def request(message: str = "Read notes.txt and summarise it", conversation_id: str | None = None,
            **extra) -> ChatTurnRequest:
    return ChatTurnRequest(conversation_id=conversation_id, message=message, model=MODEL, effort="fast",
                           language="en", **extra)


async def drain(stream) -> list[dict]:
    return [json.loads(sse[6:]) async for sse in stream]


def run_turn(runner, turn_request: ChatTurnRequest) -> list[dict]:
    """The events of one whole turn, on a fresh event loop."""
    return asyncio.run(drain(runner.stream_turn(turn_request)))


def of_type(events: list[dict], kind: str) -> list[dict]:
    return [event for event in events if event["type"] == kind]


def conversation_of(events: list[dict]) -> str:
    return events[0]["conversation"]["id"]


def messages(services, conversation_id: str) -> list[dict]:
    return services.conversations.list_messages(conversation_id)


def sleeper(marker: int, seconds_file: Path | None = None) -> str:
    """A shell line that starts a grandchild `sleep` with a unique command line and waits for it."""
    started = f'echo started > "{seconds_file}"; ' if seconds_file else ""
    return f"{started}sleep {MARKER_SECONDS.format(marker)} & echo started; wait"


def live_processes(marker: int) -> list[int]:
    """Host pids (not zombies) whose command line is `sleep 86<marker>.5`."""
    wanted = f"sleep\0{MARKER_SECONDS.format(marker)}"
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "cmdline").read_bytes().rstrip(b"\0").decode(errors="replace") != wanted:
                continue
            if (entry / "stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                continue
        except OSError:
            continue                                      # gone while reading
        found.append(int(entry.name))
    return found


def wait_until(predicate, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return bool(predicate())


def kill_leftovers(marker: int) -> None:
    """Test hygiene: a failing test never leaves its sleeper behind."""
    for pid in live_processes(marker):
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def temp_leftovers(folder: Path) -> list[Path]:
    return [path for path in folder.rglob(f"*{TEMP_SUFFIX}")] if folder.exists() else []
