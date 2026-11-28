"""
S4: notebooks show a turn's trace and run with a seed. Through the real engine: a turn sent with a seed has every model
call sampled with it (the options the model server receives), the trace route gives the timeline without the prompts,
carlegid_sdk.trace shows it (rows, seeds, text, HTML); repeatable(seed=) puts the seed in the turn's request.
"""

from __future__ import annotations

import asyncio
import json

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts carlegid_sdk on the path)

from carlegid_sdk import TraceView, repeatable, trace
from carlegid_sdk.notebook import TRACE_COLUMNS


def test_repeatable_carries_the_seed_into_the_request():
    options = repeatable(seed=1234)
    assert options.extra["seed"] == 1234 and options.extra["freeze_memory"] is True
    assert options.body("hi", None)["seed"] == 1234
    assert "seed" not in repeatable().extra
    with pytest.raises(ValueError):
        repeatable(seed=-1)


def test_a_seeded_turn_samples_with_its_seed_and_its_trace_shows_it(services, tmp_path):
    from fastapi.testclient import TestClient

    from engine.agents.chat.runner import ChatTurnRequest
    from engine.main import create_app
    from tests.clients.test_sdk_own_tools import EngineTransport
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    services.settings.agent.trace = "always"
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project)
    sent_options: list[dict] = []
    stream = fake.chat_stream

    def recording(model, messages, tools=None, options=None, **kwargs):
        sent_options.append(dict(options or {}))
        return stream(model, messages, tools=tools, options=options, **kwargs)
    fake.chat_stream = services.ollama.chat_stream = recording

    async def select(*args, **kwargs):
        return [services.tools.get("read_file")]
    services.tool_selector.select = select
    fake.scripts = [call("read_file", path="calc.py"), {"message": {"content": "Read."}, "done": True}]
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))

    async def drain():
        async for _ in runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="read calc.py",
                                                          model=MODEL, language="en", verification="light", seed=77)):
            pass
    asyncio.run(drain())
    assert len(sent_options) >= 2 and all(options.get("seed") == 77 for options in sent_options)

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        engine = EngineTransport(client)
        view = asyncio.run(trace(engine, conversation["id"]))
        raw = client.get(f"/api/traces/{conversation['id']}/latest").text
    assert isinstance(view, TraceView) and view.seeds and set(view.seeds) == {77}
    assert not any("messages" in record or "tools" in record for record in view.records)
    assert any(json.loads(line).get("messages") for line in raw.splitlines())      # the file keeps the prompts
    kinds = [row["type"] for row in view.rows]
    assert "call" in kinds and "tool" in kinds and kinds[0] == "sample"
    tool_row = next(row for row in view.rows if row["type"] == "tool")
    assert tool_row["what"] == "read_file" and tool_row["note"] == "ok"
    assert str(view).splitlines()[0].split("\t") == list(TRACE_COLUMNS) and "<table>" in view._repr_html_()


def test_a_missing_trace_is_a_clear_404(services):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/traces/nochat/latest/timeline").status_code == 404
