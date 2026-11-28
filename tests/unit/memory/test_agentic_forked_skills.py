"""
Skills that run as sub-agents (agent.forked_skills, engine/memory/agent_skills.py, engine/tools/personal/skills.py
RunSkillTool, engine/agents/loop/turn_tools.py offer_skill_tool):
  - `context: fork` / `agent:` in the SKILL.md frontmatter mark a skill; other skills are unchanged;
  - with the setting on a marked skill is listed with run_skill, never inlined; run_skill hands its instructions and
    the task to the specialist runner and returns only the result; Claude Code's agent names are mapped;
  - ChatRunner, multi-turn: run_skill offered with the skill names, the body never in the main requests, the result
    back as the tool result; off = requests byte-identical to the same skill without the keys.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.memory import agent_skills
from engine.memory.agent_skills import fork_agent, forked_skill_task, parse_skill_file
from tests.unit.memory.test_coding_agent_skills import fake_services, write_skill

MARKER = "UNIQUE-SKILL-BODY-7731"
FORKED = f"""---
name: audit-deps
description: audit the dependencies of the project and list the outdated or vulnerable ones
context: fork
agent: Explore
---
# Dependency audit {MARKER}

1. Read requirements files. Focus: $ARGUMENTS
2. Report each outdated package.
"""
PLAIN = FORKED.replace("context: fork\nagent: Explore\n", "")


def test_parse_marks_forked_skills():
    forked = parse_skill_file(FORKED)
    assert forked.fork and forked.agent == "Explore"
    assert parse_skill_file(FORKED.replace("agent: Explore\n", "")).fork          # context: fork alone
    assert parse_skill_file(FORKED.replace("context: fork\n", "")).fork           # agent: alone
    plain = parse_skill_file(PLAIN)
    assert not plain.fork and plain.agent == "" and plain.body == forked.body


def test_fork_agent_mapping():
    def skill(agent):
        return SimpleNamespace(agent=agent)
    known = {"coder", "explorer", "researcher", "my-agent"}.__contains__
    assert fork_agent(skill("Explore"), known) == "explorer"
    assert fork_agent(skill("Plan"), known) == "explorer"
    assert fork_agent(skill("general-purpose"), known) == "coder"
    assert fork_agent(skill(""), known) == "coder"
    assert fork_agent(skill("Researcher"), known) == "researcher"
    assert fork_agent(skill("my-agent"), known) == "my-agent"
    assert fork_agent(skill("unknown-one"), known) == "coder"


def test_task_carries_the_fenced_instructions_and_the_arguments():
    task = forked_skill_task(parse_skill_file(FORKED, path="/p/.claude/skills/audit-deps/SKILL.md"), "only numpy")
    assert agent_skills.SKILL_GUARD in task and "<<<SKILL INSTRUCTIONS" in task and MARKER in task
    assert "Focus: only numpy" in task and "$ARGUMENTS" not in task and task.rstrip().endswith("sees nothing else.")


def test_listed_with_run_skill_and_never_inlined_only_when_on(tmp_path):
    from engine.memory.skill_library import skills_prompt_section

    project = tmp_path / "proj"
    write_skill(project, ".claude/skills", "audit-deps", FORKED, script=False)
    query = "audit the dependencies of the project and list the outdated or vulnerable ones"
    off = fake_services(tmp_path)
    hits_off = asyncio.run(agent_skills.search(off, query, project))
    assert "fork" not in hits_off[0]                                    # the dict as before the feature
    assert MARKER in skills_prompt_section(hits_off)                    # inlined as any skill
    on = fake_services(tmp_path)
    on.settings.agent.forked_skills = True
    hits_on = asyncio.run(agent_skills.search(on, query, project))
    section = skills_prompt_section(hits_on)
    assert hits_on[0]["fork"] is True and MARKER not in section and "<<<SKILL INSTRUCTIONS" not in section
    assert "run_skill(name='audit-deps'" in section
    assert agent_skills.forked_skills(on, project, restricted=True) == []
    assert [s.name for s in agent_skills.forked_skills(on, project)] == ["audit-deps"]
    assert agent_skills.forked_skills(off, project) == []


def tool_context(services, project, **extra):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None
    return ToolContext(conversation_id="c", model_name="m", services=services, emit=emit, project_root=project, **extra)


def test_run_skill_tool(tmp_path, monkeypatch):
    from engine.agents.specialists import specialist_runner
    from engine.tools.personal.skills import RunSkillTool

    project = tmp_path / "proj"
    write_skill(project, ".claude/skills", "audit-deps", FORKED, script=False)
    services = fake_services(tmp_path)
    services.settings.agent.forked_skills = True
    services.settings.agent.max_tool_output_chars = 12000
    seen = []

    async def run_specialist(agent, task, context, isolation=None):
        seen.append((agent, task))
        return "numpy 1.2 is outdated", [tmp_path / "report.md"]

    monkeypatch.setattr(specialist_runner, "run_specialist", run_specialist)
    tool = RunSkillTool(["audit-deps"])
    assert tool.input_schema["properties"]["name"]["enum"] == ["audit-deps"]
    result = asyncio.run(tool.run({"name": "audit-deps", "task": "only numpy"}, tool_context(services, project)))
    assert result.ok and result.output.endswith("numpy 1.2 is outdated") and result.files == [tmp_path / "report.md"]
    assert seen[0][0] == "explorer" and "Focus: only numpy" in seen[0][1]
    assert MARKER not in result.output                                  # only the result comes back
    refused = asyncio.run(tool.run({"name": "audit-deps", "task": "x"}, tool_context(services, project,
                                                                                    agent_label="coder")))
    unknown = asyncio.run(tool.run({"name": "nope", "task": "x"}, tool_context(services, project)))
    hidden = asyncio.run(tool.run({"name": "audit-deps", "task": "x"}, tool_context(services, project, restricted=True)))
    assert not refused.ok and not unknown.ok and not hidden.ok and len(seen) == 1


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

QUERY = "audit the dependencies of the project and list the outdated or vulnerable ones"


def setup(services, tmp_path, monkeypatch, text, enabled):
    from engine.agents.specialists import specialist_runner
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    write_skill(project, ".claude/skills", "audit-deps", text, script=False)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "search_code", "delegate_task")]

    services.tool_selector.select = select
    services.settings.agent.forked_skills = enabled
    tools_seen: list = []
    stream = fake.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        tools_seen.append([t["function"]["name"] for t in tools or []])
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    specialist_calls = []

    async def run_specialist(agent, task, context, isolation=None):
        specialist_calls.append((agent, task))
        return "RESULT: numpy is outdated", []

    monkeypatch.setattr(specialist_runner, "run_specialist", run_specialist)
    return project, runner, fake, tools_seen, specialist_calls


def turn(runner, fake, conversation, message, script):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = list(script)
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                         model=MODEL, language="en", verification="off",
                                                         effort="auto"))))   # the difficulty decides: complex task
    return fake.calls[start:]


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    return conversation


def test_chat_runs_the_forked_skill_as_a_sub_agent(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake, tools_seen, specialist_calls = setup(services, tmp_path, monkeypatch, FORKED, True)
    conversation = chat(services, project)
    done = {"message": {"content": "Done."}, "done": True}
    calls = turn(runner, fake, conversation, QUERY, [{"message": {"content": "", "tool_calls": [{"function": {"name": "run_skill", "arguments": {"name": "audit-deps", "task": "all packages"}}}]}, "done": True}, done])
    assert all("run_skill" in names for names in tools_seen)
    assert specialist_calls and specialist_calls[0][0] == "explorer" and MARKER in specialist_calls[0][1]
    assert all(MARKER not in system_text(messages) for messages in calls)          # body never in the main prompt
    assert "run_skill(name='audit-deps'" in system_text(calls[0])
    assert "RESULT: numpy is outdated" in [m for m in calls[-1] if m.get("role") == "tool"][-1]["content"]
    assert calls[1][:len(calls[0])] == calls[0]
    later = turn(runner, fake, conversation, "what is the capital of Peru", [done])
    assert all(MARKER not in system_text(messages) for messages in later) and len(specialist_calls) == 1


def test_chat_off_is_byte_identical_to_a_plain_skill(services, tmp_path, monkeypatch):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    done = {"message": {"content": "Done."}, "done": True}
    project, runner, fake, tools_seen, _ = setup(services, tmp_path, monkeypatch, FORKED, False)
    off_chat = chat(services, project)
    off = turn(runner, fake, off_chat, QUERY, [done])
    write_skill(project, ".claude/skills", "audit-deps", PLAIN, script=False)       # the same skill without the keys
    plain_chat = chat(services, project)
    plain = turn(runner, fake, plain_chat, QUERY, [done])
    ids = (off_chat["id"], plain_chat["id"])
    assert [stable(system_text(m), *ids) for m in off] == [stable(system_text(m), *ids) for m in plain]
    assert all("run_skill" not in names for names in tools_seen)
