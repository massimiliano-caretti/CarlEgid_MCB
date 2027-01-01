"""
The skills shipped with CarlEgid that find their request by examples (engine/memory/builtin_skills/): each is valid for
every tool that reads the standard, names only tools and skills that exist, fits whole in a delegated agent's brief,
and is taught in English and Italian without sharing an example with another one.
"""

from __future__ import annotations

import re
from functools import lru_cache

import pytest

from engine.agents.delegation.skills import MAX_CHARS
from engine.memory.agent_skills import parse_skill_file
from engine.memory.builtin_skills import FOLDER
from engine.memory.skill_examples import MAX_EXAMPLES
from engine.memory.skill_spec import validate_text

BY_HAND = {"carlegid-builder", "skill-creator"}                  # found by their description, no examples
NAMES = sorted(path.parent.name for path in FOLDER.glob("*/SKILL.md") if path.parent.name not in BY_HAND)
# words between backquotes that look like a tool's name and are something else
NOT_TOOLS = {"move_and_slide", "changelog_entry"} | {"schedule_type", "fill_form", "compare_with", "artifact_id", "pull_request_target"}


def text_of(name: str) -> str:
    return (FOLDER / name / "SKILL.md").read_text(encoding="utf-8")


@lru_cache
def tool_names() -> frozenset[str]:
    from engine.tools.code.game_playtest import GamePlaytestTool
    from engine.tools.framework.registry import ToolRegistry
    from engine.tools.media import scene3d

    lazy = {value.name for value in vars(scene3d).values()       # registered when Blender is there
            if isinstance(value, type) and isinstance(getattr(value, "name", None), str)}
    return frozenset({tool.name for tool in ToolRegistry().all()} | lazy | {GamePlaytestTool.name, "find_3d_asset"})


def test_there_are_forty_one():
    assert len(NAMES) == 41


@pytest.mark.parametrize("name", NAMES)
def test_it_is_a_portable_skill(name):
    report = validate_text(text_of(name), folder_name=name, strict=True)
    assert (report.errors, report.warnings) == ([], [])
    skill = parse_skill_file(text_of(name), fallback_name=name)
    assert skill.name == name and skill.model_invocable and not skill.user_invocable
    assert 4 <= len(skill.examples) <= MAX_EXAMPLES


@pytest.mark.parametrize("name", NAMES)
def test_it_names_only_what_exists(name):
    body = parse_skill_file(text_of(name)).body
    named = {word for word in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", body)} - NOT_TOOLS
    assert named <= tool_names(), named - tool_names()
    others = set(re.findall(r"\(skill\s+([a-z0-9-]+)", body))
    assert others <= set(NAMES) - {name}, others


@pytest.mark.parametrize("name", NAMES)
def test_it_fits_and_says_when_it_is_done(name):
    body = parse_skill_file(text_of(name)).body
    assert len(body) <= MAX_CHARS - 900                          # the fence, the guard and the title around it
    assert "Done when:" in body


def test_no_example_teaches_two_skills():
    taught = [(example.casefold(), name) for name in NAMES for example in parse_skill_file(text_of(name)).examples]
    assert len({example for example, _ in taught}) == len(taught)


@pytest.mark.parametrize("name", NAMES)
def test_it_has_a_case_to_measure_it(name):
    from engine.memory.skill_evals.cases import deterministic, load_cases

    found = load_cases(FOLDER / name, name)
    assert found["errors"] == [] and len(found["cases"]) == 1
    case = found["cases"][0]
    assert not case.get("errors") and not case.get("warnings"), (case.get("errors"), case.get("warnings"))
    assert case["prompt"] and case["graders"]
    assert all(deterministic(grader) or grader["type"] == "llm" for grader in case["graders"])


def test_a_figure_in_the_answer_passes_its_check(tmp_path):
    """Read from the files as a trial does: the name of the check's own file is not a file of the run to look into."""
    from engine.memory.skill_evals import graders
    from engine.memory.skill_evals.cases import load_cases

    case = load_cases(FOLDER / "compare-and-choose", "compare-and-choose")["cases"][0]
    figures = [grader for grader in case["graders"] if grader["type"] == "regex"]
    assert len(figures) == 3
    assert all(graders.check(g, tmp_path, "Alba 510, Bora 330, Cima 395 euro", None)[0] for g in figures)
    assert not any(graders.check(g, tmp_path, "no figures", None)[0] for g in figures)
