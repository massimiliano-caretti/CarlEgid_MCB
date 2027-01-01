"""
The skills of a chat turn (engine/agents/chat/turn_skills.py): a turn that is not a complex task gets the one skill it
clearly asks for and nothing otherwise; an automatic "fast" effort becomes "normal" for it, a chosen one never does.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.chat import turn_skills

SKILL = {"name": "tidy-folder", "score": 0.8, "examples": True}


def turn_of(effort="fast", automatic=True, **changes):
    decisions = []
    turn = SimpleNamespace(
        request=SimpleNamespace(effort=effort, fast_mode=False, freeze_memory=False, restricted=False, user_id="u"),
        services=SimpleNamespace(skills=None), user_text="put my downloads in order", project_root=None,
        effort_decision=SimpleNamespace() if automatic else None, desk_turn=None, complex_task=False, fast=False,
        recorder=SimpleNamespace(decision=lambda kind, text, **data: decisions.append((kind, data))))
    for name, value in changes.items():
        setattr(turn.request if hasattr(turn.request, name) else turn, name, value)
    turn.decisions = decisions
    return turn


@pytest.fixture
def matched(monkeypatch):
    asked = []

    async def clear_match(services, query, project_root, restricted=False, accept=None):
        asked.append(query)
        return SKILL if "downloads" in query else None

    async def everything(services, found, query, project_root, restricted=False):
        return [*found, SKILL, {"name": "second"}]
    monkeypatch.setattr(turn_skills.agent_skills, "clear_match", clear_match)
    monkeypatch.setattr(turn_skills.agent_skills, "with_agent_skills", everything)
    return asked


def test_an_automatic_fast_effort_is_raised_and_recorded(matched):
    turn = turn_of()
    asyncio.run(turn_skills.raise_effort(turn, None))
    assert turn.request.effort == "normal"
    assert turn.decisions == [("skill_effort", {"effort": "normal", "was": "fast", "skill": "tidy-folder"})]


@pytest.mark.parametrize("changes", [{"automatic": False}, {"effort": "normal"}, {"effort": "deep"}, {"fast_mode": True},
                                     {"freeze_memory": True}, {"desk_turn": object()}, {"user_text": "ciao"}])
def test_every_other_effort_stays(matched, changes):
    turn = turn_of(**changes)
    before = turn.request.effort
    asyncio.run(turn_skills.raise_effort(turn, None))
    assert turn.request.effort == before and turn.decisions == []


def test_which_skills_a_turn_gets(matched):
    def names(**changes):
        return [s["name"] for s in asyncio.run(turn_skills.relevant(turn_of(**changes)))]
    assert names() == ["tidy-folder"]
    assert names(user_text="ciao") == names(fast=True) == names(freeze_memory=True) == names(desk_turn=object()) == []
    assert names(complex_task=True) == ["tidy-folder", "second"]


def test_a_broken_search_never_fails_the_turn(monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("no embeddings")
    monkeypatch.setattr(turn_skills.agent_skills, "clear_match", broken)
    turn = turn_of()
    asyncio.run(turn_skills.raise_effort(turn, None))
    assert turn.request.effort == "fast" and asyncio.run(turn_skills.relevant(turn)) == []
