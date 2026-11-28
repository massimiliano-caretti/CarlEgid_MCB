"""
Claude Code's invocation keys of a SKILL.md frontmatter (engine/memory/agent_skills.py): allowed-tools (a string or
a list), disable-model-invocation (the relevance search and run_skill's list never offer the skill: only "/name"
loads it) and user-invocable (read here, used by the "/" menu). Skills without the keys behave as before.
"""

from __future__ import annotations

import asyncio

from engine.memory import agent_skills


def skill_text(extra: str = "") -> str:
    return f"---\nname: deploy-site\ndescription: Deploy the static site\n{extra}---\nRun the deploy script.\n"


def test_keys_are_read_and_default_to_the_old_behaviour():
    plain = agent_skills.parse_skill_file(skill_text())
    assert (plain.allowed_tools, plain.model_invocable, plain.user_invocable) == ((), True, True)
    keyed = agent_skills.parse_skill_file(skill_text(
        "allowed-tools: Read, Grep Bash(git status:*)\ndisable-model-invocation: true\nuser-invocable: false\n"))
    assert keyed.allowed_tools == ("Read", "Grep", "Bash(git status:*)")
    assert keyed.model_invocable is False and keyed.user_invocable is False
    listed = agent_skills.parse_skill_file(skill_text("allowed-tools:\n  - Read\n  - WebFetch\n"))
    assert listed.allowed_tools == ("Read", "WebFetch")


def test_model_invocation_off_keeps_the_search_and_run_skill_from_offering_it(services, tmp_path):
    def project_with(extra: str):
        root = tmp_path / extra.split(":")[0].strip() if extra else tmp_path / "plain"
        folder = root / ".claude" / "skills" / "deploy-site"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(skill_text(extra + ("\n" if extra else "") + "context: fork\n"), encoding="utf-8")
        return root

    services.settings.agent.forked_skills = True
    plain, disabled = project_with(""), project_with("disable-model-invocation: true")
    found = asyncio.run(agent_skills.search(services, "please deploy-site now", plain))
    assert [s["name"] for s in found] == ["deploy-site"]                  # named in the request: offered as before
    assert asyncio.run(agent_skills.search(services, "please deploy-site now", disabled)) == []
    assert [s.name for s in agent_skills.forked_skills(services, plain)] == ["deploy-site"]
    assert agent_skills.forked_skills(services, disabled) == []
