"""
Skills found by example requests (engine/memory/skill_examples.py, agent_skills.search / clear_match).

  - the examples and the trial flag are read from the frontmatter's standard `metadata`; without them nothing changes;
  - a request close to an example finds the skill although its description is far; an example answers to a higher bar;
  - a turn never waits for the vectors: they are computed in the background, kept on disk and reused;
  - clear_match: the one skill at the inline bar, and no embedding at all when no skill has examples;
  - agent.builtin_skills: a skill on trial exists only with "all".
"""

from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace

import pytest

from engine.memory import agent_skills, skill_examples
from engine.memory.agent_skills import AgentSkillLibrary, parse_skill_file

TIDY = """---
name: tidy-folder
description: Sorts the files of a folder.
metadata:
  carlegid-examples: |
    put my downloads in order
    - metti in ordine i download

    put my downloads in order
---
1. List the files.
"""
PLAIN = "---\nname: plain-skill\ndescription: Something else entirely.\n---\nDo it.\n"


def angled(similarity: float) -> list[float]:
    return [similarity, math.sqrt(1 - similarity * similarity), 0.0]


class Embedder:
    """The examples of TIDY lie on x, every description on z; a request says its own similarity: "ask 0.80"."""

    def __init__(self):
        self.texts: list[str] = []
        self.broken = False

    async def embed(self, model, texts):
        if self.broken:
            raise RuntimeError("Ollama is not running")
        self.texts += texts
        out = []
        for text in texts:
            number = next((part for part in text.split() if part.startswith("0.")), None)
            if number:
                out.append(angled(float(number)))
            elif text in ("put my downloads in order", "metti in ordine i download"):
                out.append([1.0, 0.0, 0.0])
            else:
                out.append([0.0, 0.0, 1.0])
        return out


@pytest.fixture
def world(tmp_path):
    def build(*files: str, **agent):
        for text in files:
            folder = tmp_path / "home" / ".agents" / "skills" / parse_skill_file(text).name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "SKILL.md").write_text(text, encoding="utf-8")
        embedder = Embedder()
        services = SimpleNamespace(
            settings=SimpleNamespace(agent=SimpleNamespace(portable_skills=True, **agent),
                                     memory=SimpleNamespace(embedding_model="e")),
            ollama=embedder)
        services.agent_skill_library = AgentSkillLibrary(home=lambda: tmp_path / "home", plugins=lambda: [],
                                                         vectors_file=tmp_path / "vectors.npz")
        return services
    return build


async def ready(services) -> None:
    await agent_skills.search(services, "warm up", None)
    await services.agent_skill_library.examples.ready()


def test_the_frontmatter_is_read_and_cleaned():
    skill = parse_skill_file(TIDY)
    assert skill.examples == ("put my downloads in order", "metti in ordine i download")
    assert not skill.trial
    assert parse_skill_file(PLAIN).examples == ()
    assert parse_skill_file(PLAIN.replace("---\nDo", "metadata:\n  carlegid-trial: \"true\"\n---\nDo")).trial
    assert skill_examples.examples_of({"metadata": "not a mapping"}) == ()
    many = {"metadata": {skill_examples.EXAMPLES_KEY: "\n".join(f"request {n}" for n in range(40))}}
    assert len(skill_examples.examples_of(many)) == skill_examples.MAX_EXAMPLES


def test_a_request_close_to_an_example_finds_the_skill(world):
    async def run():
        services = world(TIDY, PLAIN)
        await ready(services)
        return [[s["name"] for s in await agent_skills.search(services, f"ask {value}", None)]
                for value in ("0.80", "0.66", "0.60", "0.10")]
    # 0.60 is above a description's bar (0.55) and below an example's (0.65)
    assert asyncio.run(run()) == [["tidy-folder"], ["tidy-folder"], [], []]


def test_a_turn_never_waits_and_the_vectors_are_kept(world):
    async def run():
        services = world(TIDY)
        first = await agent_skills.search(services, "ask 0.80", None)
        await services.agent_skill_library.examples.ready()
        second = await agent_skills.search(services, "ask 0.80", None)
        again = world(TIDY)                                  # a restart: another library, the same file
        third = await agent_skills.search(again, "ask 0.80", None)
        return first, second, third, again.ollama.texts
    first, second, third, asked = asyncio.run(run())
    assert first == [] and [s["name"] for s in second] == [s["name"] for s in third] == ["tidy-folder"]
    assert len(asked) == 1 and "0.80" in asked[0]             # only the request


def test_a_failed_background_run_leaves_the_name_as_the_way_in(world):
    async def run():
        services = world(TIDY)
        services.ollama.broken = True
        found = await agent_skills.search(services, "use tidy-folder here", None)
        await services.agent_skill_library.examples.ready()
        return found
    assert [s["name"] for s in asyncio.run(run())] == ["tidy-folder"]


def test_clear_match_is_the_inline_bar(world):
    async def run():
        services = world(TIDY, PLAIN)
        await ready(services)
        match = agent_skills.clear_match
        return [await match(services, "ask 0.80", None), await match(services, "ask 0.655", None),
                await match(services, "ask 0.655", None, accept=lambda s: s["name"] == "tidy-folder"),
                await match(services, "ask 0.80", None, restricted=True)]
    clear, near, followed, network = asyncio.run(run())
    assert clear["name"] == followed["name"] == "tidy-folder"
    assert near is None and network is None


def test_no_skill_with_examples_means_nothing_is_embedded(world):
    async def run():
        services = world(PLAIN)
        return await agent_skills.clear_match(services, "ask 0.90", None), services.ollama.texts
    assert asyncio.run(run()) == (None, [])


@pytest.mark.parametrize("value, mode", [("proven", "proven"), ("ALL", "all"), ("off", "off"), (False, "off"),
                                         (True, "proven"), ("nonsense", "proven"), (None, "proven")])
def test_the_switch(value, mode):
    settings = SimpleNamespace(agent=SimpleNamespace(builtin_skills=value))
    assert skill_examples.builtin_mode(settings) == mode
    assert skill_examples.builtin_mode(SimpleNamespace()) == "proven"


def test_a_skill_on_trial_exists_only_with_all():
    proven, trial = SimpleNamespace(trial=False), SimpleNamespace(trial=True)
    assert skill_examples.offered([proven, trial], "proven") == [proven]
    assert skill_examples.offered([proven, trial], "all") == [proven, trial]
    assert skill_examples.offered([proven, trial], "off") == []


@pytest.mark.parametrize("scores, name", [
    ({"a": 0.67, "b": 0.60}, "a"), ({"a": 0.67, "b": 0.65}, ""), ({"a": 0.90}, "a"), ({"a": 0.63}, ""),
    ({"a": 0.62, "b": 0.56}, "a"), ({"a": 0.62, "b": 0.58}, ""), ({"a": 0.59, "b": 0.30}, ""),   # lower: a wider lead
    ({}, "")])
def test_the_skill_that_clearly_leads(scores, name):
    assert skill_examples.clear(scores, 0.55) == name
    assert skill_examples.clear(scores, 0.55, ordinary=0.89) == ""


def test_the_everyday_requests_are_everyday():
    from engine.memory.builtin_skills import FOLDER

    ordinary = skill_examples.ordinary_requests()
    assert len(ordinary) >= 80 and len(set(ordinary)) == len(ordinary) and all(len(line) < 80 for line in ordinary)
    taught = {example for file in FOLDER.glob("*/SKILL.md") for example in parse_skill_file(file.read_text()).examples}
    assert not taught & set(ordinary)


def test_a_request_closer_to_an_everyday_one_selects_nothing(world, monkeypatch):
    monkeypatch.setattr(skill_examples, "ordinary_requests", lambda: ("everyday 0.98",))

    async def run():
        services = world(TIDY)
        await ready(services)
        return [await agent_skills.search(services, f"ask {value}", None) for value in ("0.97", "0.70")]
    # the everyday request lies at 0.98 on the same axis: "0.97" is nearest to it, and so is 0.70
    assert asyncio.run(run()) == [[], []]


def test_a_leading_skill_is_loaded_below_the_inline_bar(world):
    from engine.memory.skill_library import inline_skill

    async def run():
        services = world(TIDY, PLAIN)
        await ready(services)
        return [await agent_skills.search(services, f"ask {value}", None) for value in ("0.67", "0.655")]
    leading, listed = asyncio.run(run())
    assert inline_skill(leading)["name"] == "tidy-folder" and leading[0]["score"] < 0.72
    assert listed and inline_skill(listed) is None
