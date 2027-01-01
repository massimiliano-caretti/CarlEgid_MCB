"""
The skill in a delegated agent's brief (engine/agents/delegation/skills.py): the one its own task clearly asks for, or
the one the main turn follows at a lower bar; bounded; nothing applies = the brief is byte-identical.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.delegation import skills
from engine.agents.delegation.turn import DelegationTurn
from engine.memory import agent_skills

BRIEF = "sort the files"


@pytest.fixture
def brief(monkeypatch):
    def run(score=0.8, body="1. List the files.", agent="documents", followed="", window=32768, custom=False,
            broken=False, restricted=False, **switches):
        async def search(services, query, project_root, restricted=False, top_k=3, min_similarity=0.55):
            if broken:
                raise RuntimeError("no embeddings")
            return [{"name": "tidy-folder", "description": "d", "code": body, "score": score, "examples": True, "clear": score >= 0.7,
                     "fork": False, "language": agent_skills.AGENT_SKILL_LANGUAGE, "files": [], "folder": "/f",
                     "source": "built-in"}]
        library = SimpleNamespace(discover=lambda root: ([SimpleNamespace(examples=("x",), model_invocable=True)], []))
        services = SimpleNamespace(agent_skill_library=library, settings=SimpleNamespace(
            agent=SimpleNamespace(portable_skills=True, **switches)))
        monkeypatch.setattr(agent_skills, "search", search)
        context = SimpleNamespace(delegation=DelegationTurn(skill=followed), project_root=None, restricted=restricted)
        return asyncio.run(skills.with_skill(BRIEF, agent, "put them in order", context, services, window, custom))
    return run


def test_the_skill_of_the_task_is_appended(brief):
    text = brief()
    assert text.startswith(f"{BRIEF}\n\n{skills.TITLE}") and "1. List the files." in text
    assert agent_skills.SKILL_GUARD in text
    assert "1. List the files." in brief(agent="chemistry")           # a domain agent too


def test_a_lower_bar_only_for_the_skill_of_the_main_turn(brief):
    assert brief(score=0.67) == brief(score=0.67, followed="another") == BRIEF
    assert "1. List the files." in brief(score=0.67, followed="tidy-folder")


def test_it_is_bounded_by_the_window(brief):
    long = "step\n" * 3000
    text = brief(body=long)
    assert len(text) <= len(BRIEF) + skills.MAX_CHARS + 2 and "read the SKILL.md file for the rest" in text
    assert brief(body=long, window=1024) == BRIEF                     # no room for a procedure


@pytest.mark.parametrize("changes", [{"agent": "explorer"}, {"custom": True}, {"restricted": True}, {"broken": True},
                                     {"delegation_packs": False}, {"delegation_brief": False}])
def test_byte_identical_otherwise(brief, changes):
    assert brief(**changes) == BRIEF


def test_an_evaluation_without_the_skill_is_without_it(brief, monkeypatch):
    assert "1. List the files." in brief()
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(portable_skills=True)))
    context = SimpleNamespace(delegation=None, project_root=None, restricted=False)
    for task, kind in (("put them in order", skills.SKILL_EVAL), (f"{agent_skills.SKILL_FENCE}\nbody", "")):
        assert asyncio.run(skills.with_skill(BRIEF, "coder", task, context, services, 32768, run_kind=kind)) == BRIEF
