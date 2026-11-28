"""
The teacher's tool schemas are their real contract under strict argument validation
(engine/domains/humanities/teacher/tool_schemas.py): the call shapes the tools accept pass (the shapes of the end-to-end
tests in test_teacher_agent.py among them), each action's catalogue names what that action requires, wrong shapes are
refused before the tool runs, and the annotations state the real behaviour.
"""

from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from engine.domains.humanities.teacher.tools import (
    TeachCardsTool, TeachCourseTool, TeachDueTool, TeachLearnerTool, TeachMemoryTool, TeachPlanTool, TeachQuizTool,
    TeachReadingTool, TeachSourcesTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help, operation_schema, operation_specs
from tests.unit.domains.humanities.teacher.test_teacher_engine import LESSONS, QUESTIONS

ACTION_TOOLS = (TeachLearnerTool, TeachPlanTool, TeachCourseTool, TeachCardsTool, TeachQuizTool, TeachMemoryTool,
                TeachReadingTool, TeachSourcesTool)


def _check(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True)


def _violations(tool, arguments) -> list[str]:
    return _check(tool, arguments).violations


@pytest.mark.parametrize("tool_class", ACTION_TOOLS)
def test_every_action_has_a_catalogue_entry_and_valid_schemas(tool_class):
    tool = tool_class()
    schema = tool.definition().input_schema
    specs = operation_specs(tool)
    assert tool.operation_key == "action" and schema["required"] == ["action"]
    assert schema["properties"]["action"]["enum"] == list(specs)
    Draft202012Validator.check_schema(schema)
    for name, spec in specs.items():
        assert spec.summary
        Draft202012Validator.check_schema(operation_schema(schema, spec, "args"))
        assert set(spec.args["properties"]) <= set(schema["properties"])          # flat: every argument first-level
        assert operation_help(tool, name).startswith(f"{tool.name} action={name!r}")


@pytest.mark.parametrize("tool, arguments", [
    # the shapes the end-to-end tests run (test_teacher_agent.py)
    (TeachCourseTool(), {"action": "create", "title": "Python per ragazzi", "goal": "a game", "lessons": LESSONS,
                         "start": "2026-10-12", "weekdays": ["mon", "thu"]}),
    (TeachCourseTool(), {"action": "add_material", "course": "python_per_ragazzi", "lesson": "a",
                         "material": {"title": "Video", "url": "https://pt/v/1", "licence": "CC BY"}}),
    (TeachCourseTool(), {"action": "done", "course": "python_per_ragazzi", "lesson": "Variabili", "score": 90}),
    (TeachCourseTool(), {"action": "export", "course": "python_per_ragazzi", "format": "ics"}),
    (TeachCourseTool(), {"action": "list"}),
    (TeachCardsTool(), {"action": "create", "deck": "Inglese", "cards": [{"front": "cane", "back": "dog"}]}),
    (TeachCardsTool(), {"action": "review", "deck": "Inglese", "grades": "c1=good\nc2=again"}),
    (TeachCardsTool(), {"action": "review", "deck": "Inglese", "card": "c1", "grade": 3}),       # "3"
    (TeachCardsTool(), {"action": "review", "deck": "Inglese", "card": "c1", "grade": "Good"}),  # enum case
    (TeachCardsTool(), {"action": "export", "deck": "Inglese"}),
    (TeachCardsTool(), {"action": "import", "deck": "Numeri", "path": "vocab.txt"}),
    (TeachCardsTool(), {"action": "due", "deck": "Inglese", "limit": "10"}),
    (TeachQuizTool(), {"action": "create", "title": "Scienze", "questions": QUESTIONS}),
    (TeachQuizTool(), {"action": "grade", "quiz": "scienze", "answers": {"1": "B", "2": "vero", "5": ["2", "4"]}}),
    (TeachQuizTool(), {"action": "export", "quiz": "scienze", "format": "moodle_xml"}),
    (TeachLearnerTool(), {"action": "update", "learner": "Anna",
                          "fields": {"level": "terza media", "interests": "calcio, minecraft"}}),
    (TeachLearnerTool(), {"action": "update", "fields": {"subjects": {"matematica": "base"}, "goals": ["esame"]}}),
    (TeachLearnerTool(), {"action": "misconception", "learner": "Anna", "text": "heavier objects fall faster"}),
    (TeachLearnerTool(), {"action": "log", "topic": "frazioni", "minutes": 25, "score": 80}),
    (TeachLearnerTool(), {"action": "progress", "learner": None}),                          # null = absent
    (TeachMemoryTool(), {"action": "major_check", "number": "3141", "words": ["meta", "rete"]}),
    (TeachMemoryTool(), {"action": "palace_create", "name": "Casa", "loci": ["porta", "divano", "lampada"]}),
    (TeachMemoryTool(), {"action": "palace_test", "name": "Casa", "answers": ["latte", "uova"]}),
    (TeachMemoryTool(), {"action": "pegs", "system": "en_shape"}),
    (TeachReadingTool(), {"action": "measure", "path": "brano.txt"}),
    (TeachReadingTool(), {"action": "rsvp", "path": "brano.txt", "wpm": 300}),
    (TeachReadingTool(), {"action": "speed", "words": 476, "seconds": 120}),
    (TeachPlanTool(), {"action": "schedule", "topics": ["Algebra", {"name": "Geometria", "weight": 3}],
                       "exam": "2026-12-01", "start": "2026-11-01", "ics": True, "rest_days": ["sun"]}),
    (TeachPlanTool(), {"action": "focus", "minutes": 60, "task": "Capitolo 3"}),
    (TeachPlanTool(), {"action": "rubric", "criteria": ["A", "B"], "scale": "four",
                       "scores": {"A": 4, "B": "Exemplary"}}),
    (TeachPlanTool(), {"action": "lesson", "topic": "frazioni", "minutes": 60, "audience": "preteen", "model": "5E"}),
    (TeachPlanTool(), {"action": "objectives", "audience": "teen"}),
    (TeachSourcesTool(), {"action": "search", "query": "frazioni", "sources": ["wikipedia", "youtube"]}),
    (TeachSourcesTool(), {"action": "transcript", "url": "https://www.youtube.com/watch?v=abc"}),
    (TeachDueTool(), {}),
    (TeachPlanTool(), {"action": "focus", "minutes": 0, "focus": 0}),                  # 0 = unset in run()
    (TeachPlanTool(), {"action": "lesson", "minutes": 0}),
])
def test_real_call_shapes_pass(tool, arguments):
    assert _violations(tool, arguments) == []


def test_normalisations_reach_the_nested_shapes():
    check = _check(TeachCardsTool(), {"action": "add", "deck": "d", "cards": [{"front": "a", "back": "b",
                                                                                "tags": "verbi"}]})
    assert check.violations == [] and check.arguments["cards"][0]["tags"] == ["verbi"]
    check = _check(TeachCourseTool(), {"action": "create", "lessons": [{"title": "A", "kind": "Project"}]})
    assert check.violations == [] and check.arguments["lessons"][0]["kind"] == "project"


@pytest.mark.parametrize("tool, arguments, field", [
    (TeachLearnerTool(), {"action": "misconception"}, "text"),
    (TeachLearnerTool(), {"action": "update", "fields": {"password": "x"}}, "password"),    # run() refuses it too
    (TeachPlanTool(), {"action": "schedule", "topics": ["Algebra"]}, "exam"),
    (TeachPlanTool(), {"action": "schedule", "topics": [], "exam": "2026-12-01"}, "topics"),
    (TeachPlanTool(), {"action": "lesson", "minutes": 600}, "minutes"),                     # run(): 5-480
    (TeachPlanTool(), {"action": "focus", "focus": 120}, "focus"),                          # run(): 5-90
    (TeachPlanTool(), {"action": "schedule", "topics": ["A"], "exam": "2026-12-01", "minutes_per_day": 1000},
     "minutes_per_day"),                                                                    # run(): 15-720
    (TeachPlanTool(), {"action": "rubric"}, "criteria"),
    (TeachPlanTool(), {"action": "lesson", "audience": "toddler"}, "audience"),
    (TeachCourseTool(), {"action": "show"}, "course"),
    (TeachCourseTool(), {"action": "create", "lessons": [{"module": "Basi"}]}, "title"),
    (TeachCourseTool(), {"action": "add_material", "course": "c", "lesson": "a"}, "material"),
    (TeachCardsTool(), {"action": "due"}, "deck"),
    (TeachCardsTool(), {"action": "import", "deck": "d"}, "path"),
    (TeachCardsTool(), {"action": "add", "deck": "d", "cards": [{"front": "only"}]}, "back"),
    (TeachCardsTool(), {"action": "review", "deck": "d", "card": "c1", "grade": "perfect"}, "grade"),
    (TeachQuizTool(), {"action": "create", "title": "x"}, "questions"),
    (TeachQuizTool(), {"action": "grade"}, "quiz"),
    (TeachMemoryTool(), {"action": "palace_create", "name": "X", "loci": ["a"]}, "loci"),  # run(): at least 3
    (TeachMemoryTool(), {"action": "major_hint"}, "number"),
    (TeachReadingTool(), {"action": "speed", "words": 100}, "seconds"),
    (TeachReadingTool(), {"action": "speed", "words": 0, "seconds": 10}, "words"),         # run(): positive
    (TeachSourcesTool(), {"action": "search"}, "query"),
    (TeachSourcesTool(), {"action": "search", "query": "x", "sources": ["myspace"]}, "sources"),
    (TeachSourcesTool(), {"action": "transcript"}, "url"),
    (TeachSourcesTool(), {"query": "x"}, "action"),                                         # run() has no default
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    problems = _violations(tool, arguments)
    assert problems and any(field in problem for problem in problems)


def test_annotations_state_the_network_and_the_replacements():
    for tool_class in (TeachLearnerTool, TeachPlanTool, TeachCourseTool, TeachCardsTool, TeachQuizTool,
                       TeachMemoryTool, TeachReadingTool, TeachDueTool):
        assert tool_class().definition().annotations.open_world_hint is False, tool_class.name
    sources = TeachSourcesTool().definition().annotations
    assert sources.open_world_hint is True and sources.read_only_hint is True
    due = TeachDueTool().definition().annotations
    assert due.read_only_hint is True and due.idempotent_hint is True
    for tool_class in (TeachLearnerTool, TeachCourseTool, TeachCardsTool, TeachMemoryTool):   # replace stored data
        assert tool_class().definition().annotations.destructive_hint is True, tool_class.name
    for tool_class in (TeachPlanTool, TeachQuizTool, TeachReadingTool):                       # only add
        annotations = tool_class().definition().annotations
        assert annotations.destructive_hint is False and annotations.read_only_hint is False, tool_class.name
