"""
Which built-in skill a request asks for (engine/memory/skill_choice.py): the shipped classifier knows exactly the
built-in skills with examples; it judges only them; another embedding model or a missing file leaves the choice to the
examples; a skill of the user's own that clearly matches goes first; one on trial is never chosen while it is hidden.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from engine.memory import agent_skills, skill_choice
from engine.memory.agent_skills import AgentSkillLibrary, parse_skill_file
from engine.memory.builtin_skills import FOLDER
from engine.memory.skill_choice import Choice

BUILTIN = """---
name: {name}
description: Does the work of {name}.
metadata:
  carlegid-trial: "{trial}"
  carlegid-examples: |
    please do {name}
---
Steps of {name}.
"""
CHOICE = Choice("e", ("", "fix-boats", "paint-walls"), np.eye(3, dtype=np.float32), np.zeros(3, np.float32), 0.5, 0.2)


def test_the_shipped_file_knows_the_skills_with_examples_and_no_other():
    choice = skill_choice.read(skill_choice.FILE)
    taught = {path.parent.name for path in FOLDER.glob("*/SKILL.md")
              if parse_skill_file(path.read_text(encoding="utf-8")).examples}
    assert choice is not None and set(choice.names) == taught | {""}, "run scripts/dev/train_skill_choice.py"
    assert choice.names[0] == "" and choice.weights.shape == (1024, len(choice.names)) and 0 < choice.least < 1
    assert skill_choice.FILE.stat().st_size < 200 * 1024


def test_only_its_own_embedding_model():
    assert skill_choice.for_model("bge-m3:latest") is skill_choice.for_model("bge-m3") is not None
    assert skill_choice.for_model("embeddinggemma") is None and skill_choice.for_model("") is None


def test_a_broken_file_leaves_the_choice_to_the_examples(tmp_path):
    assert skill_choice.read(tmp_path / "none.npz") is None
    whole = skill_choice.FILE.read_bytes()                               # an update cut half way, a damaged disk
    middle = len(whole) // 2
    damaged = whole[:middle] + bytes(byte ^ 255 for byte in whole[middle:middle + 64]) + whole[middle + 64:]
    for content in (b"not numbers", b"", whole[:middle], whole[:-30], damaged):
        (tmp_path / "bad.npz").write_bytes(content)
        assert skill_choice.read(tmp_path / "bad.npz") is None


@pytest.mark.parametrize("vector, chosen", [
    ([0, 1, 0], ("fix-boats", True)), ([0, 5, 0], ("fix-boats", True)), ([1, 0, 0], ("", True)),
    ([0, 0.7, 0.71], ("paint-walls", False)),                 # both: listed, not loaded
    ([0, 0, 0], ("", False)), ([0, 1], ("", False))])         # no vector, another size
def test_a_clear_request_and_the_others(vector, chosen):
    name, _, clear = CHOICE.of(vector)
    assert (name, clear) == chosen


class Vectors:
    def __init__(self, **known):
        self.known, self.asked = known, []

    async def embed(self, _model, texts):
        self.asked += texts
        return [self.known.get(text, [1.0, 0.0, 0.0]) for text in texts]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_choice, "for_model", lambda model: CHOICE if model == "e" else None)

    def build(mode="all", home="", model="e", trial="true"):
        for name in ("fix-boats", "paint-walls"):
            (tmp_path / "builtin" / name).mkdir(parents=True, exist_ok=True)
            (tmp_path / "builtin" / name / "SKILL.md").write_text(BUILTIN.format(name=name, trial=trial), encoding="utf-8")
        if home:
            (tmp_path / "home" / ".agents" / "skills" / "own").mkdir(parents=True)
            (tmp_path / "home" / ".agents" / "skills" / "own" / "SKILL.md").write_text(home, encoding="utf-8")
        client = Vectors(boats=[0.0, 1.0, 0.0], both=[0.0, 0.7, 0.71])
        settings = SimpleNamespace(agent=SimpleNamespace(portable_skills=True), memory=SimpleNamespace(embedding_model=model))
        library = AgentSkillLibrary(home=lambda: tmp_path / "home", plugins=lambda: [],
                                    builtin=lambda: [tmp_path / "builtin"], builtin_mode=lambda: mode)
        return SimpleNamespace(settings=settings, ollama=client, agent_skill_library=library)
    return build


def names(found):
    return [(skill["name"], bool(skill.get("clear"))) for skill in found]


def test_the_chosen_skill_is_loaded_and_nothing_else_is_embedded(world):
    services = world()
    assert names(asyncio.run(agent_skills.search(services, "boats", None))) == [("fix-boats", True)]
    assert asyncio.run(agent_skills.clear_match(services, "boats", None))["name"] == "fix-boats"
    assert set(services.ollama.asked) == {"boats"}                       # no example, no description


def test_a_doubtful_request_lists_it_without_loading(world):
    services = world()
    assert names(asyncio.run(agent_skills.search(services, "both", None))) == [("paint-walls", False)]
    assert asyncio.run(agent_skills.clear_match(services, "both", None)) is None
    assert asyncio.run(agent_skills.search(services, "hello", None)) == []


def test_a_hidden_skill_is_never_chosen(world):
    assert asyncio.run(agent_skills.search(world(mode="proven"), "boats", None)) == []
    assert names(asyncio.run(agent_skills.search(world(mode="proven", trial="false"), "boats", None))) == [("fix-boats", True)]


def test_the_user_s_own_clear_skill_goes_first(world):
    services = world(home="---\nname: own\ndescription: boats\n---\nMy way.\n")
    services.ollama.known["own. boats"] = [0.0, 1.0, 0.0]
    found = asyncio.run(agent_skills.search(services, "boats", None))
    assert names(found) == [("own", False), ("fix-boats", False)]
    from engine.memory.skill_library import inline_skill
    assert inline_skill(found)["name"] == "own"
