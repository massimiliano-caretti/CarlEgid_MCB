"""
RT-7, agent.stable_agent_prefix (engine/agents/specialists/agent_prefix.py, OFF by default): INF-3's stable prefix
extended to the agents, through the real specialist runner with the scripted model.

  - the tools of an agent's run keep the order of its previous run in the same chat (new ones after, the set never
    changes; another chat, agent or model has its own order);
  - the coder's repo map ranked for the task leaves its instructions for the run's note: two runs on different tasks
    open with byte-identical instructions, and the map still reaches the model;
  - coder_context.extend is extend_parts joined: off, the coder's prompt is byte-identical to before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.specialists import agent_prefix, coder_context
from tests.unit.agents.chat.test_agents_turns import first_request, setup
from tests.unit.agents.specialists.test_coder_context import _context


@pytest.fixture(autouse=True)
def fresh():
    agent_prefix.forget()
    yield
    agent_prefix.forget()


def tool(name: str):
    return SimpleNamespace(name=name)


def names(tools) -> list[str]:
    return [item.name for item in tools]


def test_tools_keep_the_order_of_the_agents_previous_run_in_the_chat():
    first = agent_prefix.stable_tools("c1", "coder", "m", [tool("read_file"), tool("edit_file"), tool("bash")])
    assert names(first) == ["read_file", "edit_file", "bash"]                         # nothing before: as given
    again = agent_prefix.stable_tools("c1", "coder", "m", [tool("analyze_image"), tool("bash"), tool("read_file"),
                                                            tool("edit_file")])
    assert names(again) == ["read_file", "edit_file", "bash", "analyze_image"]        # the new one after
    other = agent_prefix.stable_tools("c2", "coder", "m", [tool("bash"), tool("read_file")])
    assert names(other) == ["bash", "read_file"]                                       # another chat: its own
    assert agent_prefix.stable_tools(None, "coder", "m", first) is first
    assert agent_prefix.with_ranked_map("note", "") == "note" and agent_prefix.with_ranked_map("n", "map") == "n\n\nmap"


def coder_requests(services, context, fake, seen, task):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome

    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    start = len(seen)
    assert asyncio.run(run_specialist_outcome("coder", task, context)).report == "Done."
    return first_request(seen, start)


def test_the_coders_instructions_open_every_run_the_same_way(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    (project / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (project / "report.py").write_text("def render(rows):\n    return str(rows)\n", encoding="utf-8")
    context = _context(services, project)
    services.settings.agent.stable_agent_prefix = True
    first = coder_requests(services, context, fake, seen, "add a median() function to calc.py")
    second = coder_requests(services, context, fake, seen, "render the report rows as a table in report.py")
    system, again = first["messages"][0]["content"], second["messages"][0]["content"]
    assert system == again and "## Project map" not in system and "## Coding mode" in system
    later = "\n".join(str(message.get("content") or "") for message in first["messages"][1:])
    assert "## Project map" in later and "calc.py" in later                       # the map still reaches the model
    assert first["tools"] == second["tools"] and first["tools"]                   # names, in the same order


def test_off_the_coders_prompt_is_as_before(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services, project)
    assert not services.settings.agent.stable_agent_prefix
    system = coder_requests(services, context, fake, seen, "add a median() function to calc.py")["messages"][0]
    assert "## Project map" in system["content"]


def test_extend_is_extend_parts_joined(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services, project)

    async def sections(task, model, tools, context, services):
        return ["## Coding mode", "", "### Project notes", "## Project map\ncalc.py"]

    monkeypatch.setattr(coder_context, "_sections", sections)
    whole = asyncio.run(coder_context.extend("ROLE", "a task", None, [], context, services))
    stable, ranked = asyncio.run(coder_context.extend_parts("ROLE", "a task", None, [], context, services))
    assert (stable, ranked) == ("ROLE\n\n## Coding mode\n\n### Project notes", "## Project map\ncalc.py")
    assert whole == stable + "\n\n" + ranked
    services.settings.agent.coder_project_context = False
    assert asyncio.run(coder_context.extend_parts("ROLE", "t", None, [], context, services)) == ("ROLE", "")
