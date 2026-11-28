"""
The clinical psychology tools' schemas are their real contract under strict argument validation
(engine/domains/humanities/psychology/tool_schemas.py): the call shapes the tools accept pass (the ones the agent's
tests and prompt use), each action's catalogue names what it requires, wrong shapes are refused before the tool runs,
and the annotations state the facts (offline; only psych_session replaces or removes stored data).
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.psychology.tools import (
    PsychCaseTool, PsychCriteriaTool, PsychObserveTool, PsychReferenceTool, PsychRiskTool, PsychScaleTool,
    PsychSessionTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs

TOOLS = (PsychCaseTool, PsychCriteriaTool, PsychObserveTool, PsychReferenceTool, PsychRiskTool, PsychScaleTool,
         PsychSessionTool)


def _violations(tool, arguments) -> list[str]:
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (PsychReferenceTool(), {"action": "scales"}),
    (PsychReferenceTool(), {"action": "icd11", "query": "anxiety"}),
    (PsychReferenceTool(), {"action": "icd11"}),
    (PsychReferenceTool(), {"action": "items", "scale": "PHQ-9"}),
    (PsychReferenceTool(), {"action": "training_case", "training_case": "t1", "reveal": "true"}),
    (PsychReferenceTool(), {"action": "training_evaluate", "training_case": "t1", "proposals": "6A70"}),
    (PsychSessionTool(), {"action": "status"}),
    (PsychSessionTool(), {"action": "declare", "name": "Dr Verdi", "profession": "psychologist"}),
    (PsychSessionTool(), {"action": "consent", "label": "Patient A", "scope": ["conversation", "video"],
                          "retention_days": 365}),
    (PsychSessionTool(), {"action": "consent", "case": "abcdef0123", "scope": "questionnaires"}),
    (PsychSessionTool(), {"action": "decide", "case": "abcdef0123", "proposal": "p1", "decision": "Confirmed"}),
    (PsychSessionTool(), {"action": "risk_review", "case": "abcdef0123", "flag": "f1", "text": "assessed, safe"}),
    (PsychSessionTool(), {"action": "delete_case", "case": "abcdef0123"}),
    (PsychSessionTool(), {"action": "audit"}),
    (PsychScaleTool(), {"scale": "phq9", "answers": [2, 3, 2, 2, 1, 2, 1, 1, 1]}),
    (PsychScaleTool(), {"scale": "gad7", "case": "abcdef0123", "answers": [0, -1, None, 1]}),
    (PsychScaleTool(), {"scale": "gad7", "path": "export.csv", "columns": [f"q{i}" for i in range(1, 8)],
                        "row": "0"}),
    (PsychCriteriaTool(), {"action": "map", "case": "abcdef0123", "transcript": "session.txt", "source": "icd11",
                           "criteria": [{"id": "A1", "text": "low mood", "status": "met",
                                         "evidence": "I feel sad every day", "duration": "3 weeks"},
                                        {"id": 2, "status": "not_explored"}],
                           "rule": {"min_met": 2, "count_of": ["A1", "2"], "required_any": ["A1"],
                                    "duration_required_weeks": 2, "duration_observed_weeks": 3,
                                    "impairment_required": True},
                           "clinician_speakers": ["Therapist"]}),
    (PsychCriteriaTool(), {"action": "map", "case": "abcdef0123", "text": "Patient: I feel sad"}),
    (PsychCriteriaTool(), {"action": "propose", "case": "abcdef0123", "code": "6A70", "confidence": "moderate",
                           "uncertainty": ["short history"], "differentials": ["6A73"], "mapping": "m1"}),
    (PsychRiskTool(), {"text": "Patient: I have been cutting myself"}),
    (PsychRiskTool(), {"case": "abcdef0123", "transcript": "s.vtt", "speakers": ["Patient"]}),
    (PsychObserveTool(), {"case": "abcdef0123", "path": "session.mp4"}),
    (PsychObserveTool(), {"case": "abcdef0123", "path": "voice.wav", "media": "audio", "words": "30"}),
    (PsychCaseTool(), {"action": "summary", "case": "abcdef0123"}),
    (PsychCaseTool(), {"action": "report", "case": "abcdef0123", "kind": "formulation", "format": "docx",
                       "sections": {"Presenting problem": "low mood"}}),
    (PsychCaseTool(), {"action": "export", "export": "research"}),
    (PsychCaseTool(), {"action": "export", "export": "fhir", "case": "abcdef0123"}),
])
def test_real_call_shapes_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (PsychReferenceTool(), {}, "action"),
    (PsychReferenceTool(), {"action": "items"}, "scale"),
    (PsychReferenceTool(), {"action": "training_case"}, "training_case"),
    (PsychSessionTool(), {"action": "declare", "name": "Dr A"}, "profession"),
    (PsychSessionTool(), {"action": "consent", "label": "A"}, "scope"),
    (PsychSessionTool(), {"action": "consent", "scope": ["thoughts"]}, "scope"),
    (PsychSessionTool(), {"action": "decide", "case": "c", "proposal": "p", "decision": "maybe"}, "decision"),
    (PsychSessionTool(), {"action": "risk_review", "case": "c", "flag": "f"}, "text"),
    (PsychSessionTool(), {"action": "delete_case"}, "case"),
    (PsychScaleTool(), {"answers": [0]}, "scale"),
    (PsychScaleTool(), {"scale": "phq9", "path": "x.csv", "row": -1}, "row"),
    (PsychCriteriaTool(), {"action": "map"}, "case"),
    (PsychCriteriaTool(), {"action": "map", "case": "c", "criteria": [{"status": "probable"}]}, "status"),
    (PsychCriteriaTool(), {"action": "propose", "case": "c", "confidence": "certain"}, "confidence"),
    (PsychObserveTool(), {"path": "a.mp4"}, "case"),
    (PsychObserveTool(), {"case": "c", "path": "a.mp4", "media": "photo"}, "media"),
    (PsychCaseTool(), {"action": "trend"}, "case"),
    (PsychCaseTool(), {"action": "export"}, "export"),
    (PsychCaseTool(), {"action": "report", "case": "c", "kind": "letter"}, "kind"),
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    problems = _violations(tool, arguments)
    assert problems and any(field in problem for problem in problems)


def test_action_tools_have_a_catalogue_matching_the_action_enum():
    for tool in (PsychReferenceTool(), PsychSessionTool(), PsychCriteriaTool(), PsychCaseTool()):
        definition = tool.definition()
        assert tool.operation_key == "action"
        assert list(operation_specs(tool)) == definition.input_schema["properties"]["action"]["enum"]
        assert "action" in definition.input_schema["required"]          # run() has no default action


def test_annotations_state_offline_and_which_tool_replaces_or_removes_data():
    for cls in TOOLS:
        annotations = cls().definition().annotations
        assert annotations.open_world_hint is False, cls.name
        assert annotations.destructive_hint is (cls is PsychSessionTool), cls.name
    assert PsychReferenceTool().definition().annotations.read_only_hint is True
    assert PsychSessionTool().definition().annotations.read_only_hint is False


def test_descriptions_fit_the_budget_and_name_what_is_stored():
    for cls in TOOLS:
        assert len(cls().definition().description) <= 1200, cls.name
    assert "trash" in PsychSessionTool().definition().description
    assert "NOT encrypted" in PsychCaseTool().definition().description
