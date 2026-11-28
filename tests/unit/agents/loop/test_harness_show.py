"""
CarlEgid shows what she wrote instead of showing it (engine/agents/loop/harness_show.py, agent.harness_show), through
the chat with a scripted model: live 2026-11-05 17:43 the answer was `[{"url": ".../work-481.wav"}]`.
"""

from __future__ import annotations

import json

from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.loop.test_loop_agent_claim import _answers, _turn, answer


def _chat(services, tmp_path, monkeypatch):
    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("show_to_user", "read_file")]
    services.tool_selector.select = select
    services.settings.agent.harness_show = True
    return runner, fake, seen, services.conversations.create_conversation(model="test")


def test_the_arguments_written_as_json_are_shown_by_carlegid(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    folder = services.settings.paths.workspace_dir / chat["id"]
    folder.mkdir(parents=True, exist_ok=True)
    piece = folder / "work-481.wav"
    piece.write_bytes(b"RIFF0000WAVE")
    events = _turn(runner, fake, chat, "mi fai ascoltare qui una melodia che hai composto ?",
                   [answer(json.dumps([{"url": str(piece)}])), answer("Eccola, buon ascolto!")])
    tools = [m for m in services.conversations.list_messages(chat["id"]) if m["role"] == "tool"]
    assert [m.get("tool_name") for m in tools] == ["show_to_user"]
    assert any(e["type"] == "message_withdrawn" for e in events)
    saved = _answers(services, chat)
    assert saved[-1] == "Eccola, buon ascolto!" and all(str(piece) not in text for text in saved)
    assert any("CarlEgid showed it to the person itself" in str(m.get("content")) for m in seen[-1]["messages"])


def test_off_the_answer_stays_as_it_was(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    services.settings.agent.harness_show = False
    folder = services.settings.paths.workspace_dir / chat["id"]
    folder.mkdir(parents=True, exist_ok=True)
    piece = folder / "work-481.wav"
    piece.write_bytes(b"RIFF0000WAVE")
    _turn(runner, fake, chat, "ciao", [answer(f"Ecco {piece}")])
    assert not [m for m in services.conversations.list_messages(chat["id"]) if m["role"] == "tool"]
