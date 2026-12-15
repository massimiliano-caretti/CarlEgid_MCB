"""
Log correlation (engine/core/log_context.py): every line of a turn carries its turn and chat ids, two turns running
together never mix, scheduler jobs and sub-agents carry their own ids, secrets are masked, and the cost per line.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import time
from types import SimpleNamespace

import pytest

from engine.core import log_context
from engine.core.log_context import ContextFilter, RedactionFilter
from engine.core.logging_setup import LOG_FORMAT

SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2


class Lines(logging.Handler):
    """The formatted lines, through the same filters and format as the engine's stdout handler."""

    def __init__(self):
        super().__init__()
        self.setFormatter(logging.Formatter(LOG_FORMAT))
        self.addFilter(ContextFilter())
        self.addFilter(RedactionFilter())
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def lines():
    handler = Lines()
    root = logging.getLogger()
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        yield handler.lines
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


def ids(line: str) -> dict:
    found = re.search(r"\| \[([^\]]*)\] ", line)
    return dict(part.split("=", 1) for part in found.group(1).split()) if found else {}


def test_every_line_of_a_turn_carries_its_ids_and_two_turns_never_mix(services, lines):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.core import stream_events as ev

    runner = ChatRunner(services)
    log = logging.getLogger("engine.test.turn")

    async def fake_turn(request, conversation, emit):
        async def helper():                                 # a task created by the turn inherits its ids
            log.info("helper of %s", request.message)
        for step in range(3):
            log.info("step %d of %s", step, request.message)
            await asyncio.sleep(0)                          # the two turns interleave
        await asyncio.create_task(helper())
        await emit(ev.done())

    async def drain(stream):
        return [sse async for sse in stream]

    async def scenario():
        runner._run_turn = fake_turn
        await asyncio.gather(drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message="alpha"))),
                             drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message="beta"))))
        log.info("outside any turn")

    asyncio.run(scenario())
    by_turn: dict[str, set] = {"alpha": set(), "beta": set()}
    counted = {"alpha": 0, "beta": 0}
    for line in lines:
        if "engine.test.turn" not in line:
            continue
        if line.endswith("outside any turn"):
            assert ids(line) == {}
            continue
        found = ids(line)
        assert found.get("t") and found.get("c"), line
        by_turn[line.split()[-1]].add((found["t"], found["c"]))
        counted[line.split()[-1]] += 1
    assert counted == {"alpha": 4, "beta": 4}
    assert len(by_turn["alpha"]) == 1 and len(by_turn["beta"]) == 1     # one id pair per turn
    assert by_turn["alpha"].isdisjoint(by_turn["beta"])


def test_a_scheduler_job_carries_its_job_id(lines):
    from engine.assistant.scheduler.scheduler_service import SchedulerService

    log = logging.getLogger("engine.test.job")

    async def job():
        log.info("job line")

    async def scenario():
        scheduler = SimpleNamespace(_job_tasks=set())
        await SchedulerService._spawn(scheduler, job(), job_id="backup")
        await SchedulerService._spawn(scheduler, job())            # no id given: a fresh one

    asyncio.run(scenario())
    found = [ids(line) for line in lines if "engine.test.job" in line]
    assert found[0] == {"j": "backup"} and found[1]["j"] and found[1]["j"] != "backup"


def test_a_sub_agent_loop_carries_its_name_then_restores_the_context(lines):
    from engine.agents.loop.agent_loop import AgentLoop

    log = logging.getLogger("engine.test.agent")

    async def steps():
        log.info("sub-agent step")
        return "report"

    async def no_hook():
        return ""                                          # no subagent_start hook blocks the run

    loop = SimpleNamespace(_services=None, _config=SimpleNamespace(agent_label="researcher", stream_to_user=False),
                           _notify_safe_point_hook=lambda name: None, _run_steps=steps, _subagent_start_hooks=no_hook,
                           _trace=SimpleNamespace(flush=lambda: None, event=lambda *a, **k: None))

    async def scenario():
        with log_context.scope(turn_id="turn0001"):
            assert await AgentLoop.run(loop) == "report"
            log.info("main agent again")

    asyncio.run(scenario())
    found = {line.split("| ")[-1]: ids(line) for line in lines if "engine.test.agent" in line}
    assert found["[t=turn0001 a=researcher] sub-agent step"] == {"t": "turn0001", "a": "researcher"}
    assert found["[t=turn0001] main agent again"] == {"t": "turn0001"}


def test_a_secret_is_masked_in_the_message_and_in_the_traceback(lines):
    log = logging.getLogger("engine.test.secret")
    log.warning("call failed with token %s", SECRET)
    try:
        raise RuntimeError(f"bad key {SECRET}")
    except RuntimeError:
        log.exception("request failed")
    text = "\n".join(lines)
    assert SECRET not in text
    assert "[REDACTED secret]" in text and "request failed" in text and "RuntimeError: bad key" in text


def test_a_line_without_secret_or_context_is_unchanged(lines):
    logging.getLogger("engine.test.plain").info("loaded %d models", 3)
    assert lines[-1].endswith("| engine.test.plain | loaded 3 models")


def test_per_line_overhead_of_the_filters():
    """Measured (no hard number from the suite's load): the filters add tens of microseconds per line."""
    def per_line(filters: list) -> float:
        handler = logging.StreamHandler(io.StringIO())
        handler.setFormatter(logging.Formatter(LOG_FORMAT if filters else LOG_FORMAT.replace("%(context)s", "")))
        for item in filters:
            handler.addFilter(item)
        log = logging.getLogger("engine.test.cost")
        log.handlers, log.propagate, log.level = [handler], False, logging.INFO
        try:
            with log_context.scope(turn_id="abcdef12", conversation_id="0123456789abcdef"):
                started = time.perf_counter()
                for index in range(2000):
                    log.info("Model call finished: %d tokens in %.2f s with %s", index, 1.5, "qwen3-coder:30b")
                return (time.perf_counter() - started) / 2000
        finally:
            log.handlers, log.propagate = [], True

    plain, filtered = per_line([]), per_line([ContextFilter(), RedactionFilter()])
    print(f"log line: {plain * 1e6:.1f} us plain, {filtered * 1e6:.1f} us with context + redaction")
    assert filtered - plain < 0.002                                   # far below a millisecond per line
