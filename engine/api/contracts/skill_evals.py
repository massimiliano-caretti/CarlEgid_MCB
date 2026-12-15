"""Answers of the Skill Creator's evaluation routes (engine/api/routes/knowledge/skill_evals.py, SKC-2), read by the
web interface (interface/js/components/skill_evals*.js)."""

from __future__ import annotations

from engine.api.contracts import Contract


class SkillEvalOverview(Contract):
    """The skill under test, its cases, its iterations, the trigger queries and the last description loop."""

    skill: dict
    cases: list[dict]
    case_errors: list[str]
    iterations: list[dict]
    queries: list[dict]
    optimization: dict | None
    job: dict | None
    models: list[str]
    default_model: str
    settings: dict


class SkillEvalCase(Contract):
    case: dict


class SkillEvalRemoved(Contract):
    removed: bool


class SkillEvalJob(Contract):
    """The Skill Creator's background job (one at a time): kind, state, done / total, waiting, result, error."""

    job: dict | None


class SkillEvalIteration(Contract):
    """One iteration for the review page: per case the prompt, the runs side by side, the grades and the notes."""

    iteration: int
    plan: dict
    configs: list[str]
    skill_text: str
    previous_text: str
    benchmark: dict | None
    benchmark_md: str
    feedback: dict
    improve: dict | None
    cases: list[dict]


class SkillEvalFeedback(Contract):
    feedback: dict


class SkillEvalApplied(Contract):
    """A description or an improved body saved through the skills editor; the new iteration when one started."""

    iteration: int | None
    skill: dict


class SkillEvalQueries(Contract):
    queries: list[dict]


class SkillEvalMeasure(Contract):
    """The trigger accuracy of one description on the saved queries (the turn's own selection)."""

    description: str
    rows: list[dict]
    passed: int
    total: int
    accuracy: float
    notes: list[str]
