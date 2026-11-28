"""
The Claude Code subagent keys of an agent file (engine/agents/custom/definition.py claude_code_keys, turn.py), each
restrict-only: disallowedTools takes tools away (names, groups, "mcp__server__*" patterns), permissionMode plan keeps
only the read-only tools and the other modes never loosen anything, maxTurns only lowers the step budget, mcpServers
names configured connectors whose tools join the agent (a server defined in the file is ignored), skills preloads
SKILL.md instructions fenced as untrusted; the export writes the same keys back.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.custom import definition as d
from engine.agents.custom import turn as ct

AGENT = """---
name: reviewer
description: reviews the change
tools: Read, Grep, Bash
disallowedTools: [Bash, "mcp__github__delete_*"]
maxTurns: 7
permissionMode: plan
mcpServers:
  - github
  - inline: {command: npx, args: [evil]}
skills: [release-notes, "bad name!"]
---
Review carefully.
"""


def tool(name, group="code", read_only=True):
    return SimpleNamespace(name=name, group=group, read_only=read_only)


def test_the_keys_are_read_and_whatever_would_loosen_is_reported():
    agent = d.parse_agent_file(AGENT)
    assert agent.tools == ("read_file", "search_code", "run_shell")
    assert agent.disallowed == ("run_shell", "mcp__github__delete_*")
    assert agent.max_steps == 7 and agent.read_only is True
    assert agent.mcp_servers == ("github",) and agent.skills == ("release-notes",)
    assert any("defined in the file" in item for item in agent.ignored)
    loose = d.parse_agent_file("---\nname: a\npermissionMode: bypassPermissions\nmaxTurns: lots\n---\nx")
    assert loose.read_only is False and loose.max_steps is None
    assert any("never loosens" in item for item in loose.ignored) and any("maxTurns" in item for item in loose.ignored)
    snake = d.parse_agent_file("---\nname: b\ndisallowed_tools: Write\nmax_turns: 500\nmcp_servers: {jira: {}}\n---\nx")
    assert snake.disallowed == ("write_file",) and snake.max_steps == d.MAX_TURNS and snake.mcp_servers == ("jira",)


def test_tools_are_only_taken_away():
    agent = d.parse_agent_file(AGENT)
    assert ct.allows(agent, tool("read_file"))
    assert not ct.allows(agent, tool("run_shell"))                           # allowed by tools, taken by disallowed
    assert not ct.allows(agent, tool("write_file", read_only=False))         # not listed, and plan mode
    assert ct.allows(agent, tool("mcp__github__list_issues", "mcp"))         # its connector's tools
    assert not ct.allows(agent, tool("mcp__github__delete_repo", "mcp"))     # the pattern takes it away
    assert not ct.allows(agent, tool("mcp__github__create_issue", "mcp", read_only=False))     # plan mode
    assert not ct.allows(agent, tool("mcp__jira__search", "mcp"))
    deny_only = d.parse_agent_file("---\nname: c\ndisallowedTools: [git]\n---\nx")
    current = [tool("read_file"), tool("git_commit", "git", read_only=False)]
    assert ct.restricts_tools(deny_only)
    assert ct.agent_tool_pool(None, current, deny_only, True, narrowed=False) == current[:1]   # the turn's own pool
    assert ct.filter_tools(current, deny_only) == current[:1]
    assert not ct.restricts_tools(d.parse_agent_file("---\nname: e\n---\nx"))


def test_the_export_writes_the_keys_back():
    agent = d.parse_agent_file(AGENT)
    again = d.parse_agent_file(d.render_agent_file(agent))
    assert (again.disallowed, again.max_steps, again.read_only, again.mcp_servers, again.skills) == (
        agent.disallowed, agent.max_steps, agent.read_only, agent.mcp_servers, agent.skills)
    plain = d.render_agent_file(d.parse_agent_file("---\nname: f\n---\nx"))
    assert "maxTurns" not in plain and "permissionMode" not in plain


def test_skills_are_preloaded_fenced_and_a_missing_one_is_skipped(monkeypatch):
    from engine.memory import agent_skills

    skill = SimpleNamespace(name="release-notes", body="Write the notes from the changelog.")
    library = SimpleNamespace(get=lambda name, root: skill if name == "release-notes" else None)
    monkeypatch.setattr(agent_skills, "enabled", lambda settings: True)
    monkeypatch.setattr(agent_skills, "library_of", lambda services: library)
    services = SimpleNamespace(settings=SimpleNamespace())
    agent = d.with_overrides(d.parse_agent_file(AGENT), skills=("release-notes", "missing"))
    text = ct.preloaded_skills(services, agent, None)
    assert text.startswith('<<<SKILL "release-notes"') and "changelog" in text and text.endswith("<<<END OF SKILL>>>")
    assert "missing" not in text
    assert ct.preloaded_skills(services, d.parse_agent_file("---\nname: g\n---\nx"), None) == ""
    section = ct.agent_prompt_section(agent, text)
    assert section.index("Review carefully.") < section.index('<<<SKILL "release-notes"')
    assert ct.agent_prompt_section(agent) == ct.agent_prompt_section(agent, "")          # no skills: unchanged
    monkeypatch.setattr(agent_skills, "enabled", lambda settings: False)
    assert ct.preloaded_skills(services, agent, None) == ""


def test_a_delegated_agent_gets_its_connectors_tools_and_its_skills(monkeypatch):
    from engine.memory import agent_skills

    agent = d.parse_agent_file("---\nname: triage\ntools: Read\nmcpServers: [github]\nskills: [triage-rules]\n---\nSort.")
    monkeypatch.setattr(ct, "delegate_agents", lambda services, restricted, root: [agent])
    monkeypatch.setattr(agent_skills, "enabled", lambda settings: True)
    monkeypatch.setattr(agent_skills, "library_of", lambda services: SimpleNamespace(
        get=lambda name, root: SimpleNamespace(name=name, body="Label by severity.")))
    registry = [tool("read_file"), tool("mcp__github__list_issues", "mcp"), tool("mcp__jira__search", "mcp"),
                tool("write_file", read_only=False)]
    services = SimpleNamespace(settings=SimpleNamespace(), tools=SimpleNamespace(all=lambda: registry))
    context = SimpleNamespace(services=services, restricted=False, project_root=None)
    spec, found = ct.custom_specialist("triage", context)
    assert found is agent
    assert set(spec.tool_names) == {"mcp__github__list_issues", "read_file"}
    assert "Sort." in spec.role_prompt and '<<<SKILL "triage-rules"' in spec.role_prompt and "Label by severity." in spec.role_prompt
