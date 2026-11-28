"""
A project's .mcp.json through the real ChatRunner, two turns (engine/agents/chat/turn_phases/tools.py): the owner's
first turn in the folder asks the one dialog, the second turn does not ask again and both turns answer; a network
user's turn never asks.
"""

from __future__ import annotations

import asyncio
import json


def test_two_turns_ask_once_and_a_network_turn_never_asks(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("print(1)\n", encoding="utf-8")
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"files": {"command": "npx", "args": ["x"]}}}))
    asked: list[str] = []

    async def request(conversation_id, tool, arguments, summary, emit, **options):
        asked.append(tool)
        options["report"]["answered"] = True
        return False                                               # denied: nothing starts

    services.permissions.request = request
    services.settings.agent.instruction_lint = False
    runner, fake, _ = runner_with_small_model(services, root, enabled=False)

    async def scenario(restricted: bool):
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(root))
        answers = []
        for text in ("Fix app.py", "And again?"):
            fake.scripts = [{"message": {"content": "Done."}, "done": True}]
            events = await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation["id"], message=text, model=MODEL, language="en", restricted=restricted)))
            answers.append(any(event.get("type") == "done" for event in events))
        return answers

    from engine.integrations.mcp_project import load_consents

    assert asyncio.run(scenario(restricted=True)) == [True, True] and asked == []
    assert load_consents(services.settings) == {}
    assert asyncio.run(scenario(restricted=False)) == [True, True]
    assert asked == ["project_mcp_servers"]                         # one dialog for the two turns
    (record,) = load_consents(services.settings).values()
    assert record["approved"] is False and record["servers"] == ["files"]
