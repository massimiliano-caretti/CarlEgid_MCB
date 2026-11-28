"""Answers of the skills editor's routes (engine/api/routes/knowledge/skill_editor.py, UNS-15), read by the web
interface (interface/js/components/skill_editor*.js)."""

from __future__ import annotations

from engine.api.contracts import Contract


class SkillFolders(Contract):
    """The SKILL.md files the discovery found (the owner's): usable ones and those listed with their error."""

    enabled: bool
    skills: list[dict]


class SkillDraft(Contract):
    """A skill as the editor opens it (engine/memory/skill_editor/editor.py learned_draft / file_draft)."""

    kind: str                    # learned | file
    id: str                      # a learned skill's id ("" for a file)
    path: str
    source: str                  # carlegid | project | home | plugin
    name: str
    description: str
    trigger: str
    body: str
    language: str
    editable: bool
    in_place: bool               # a save writes the file on disk (after the owner's confirmation)
    base_hash: str
    forked: bool
    model_invocable: bool
    error: str


class SkillCheck(Contract):
    """A draft's errors and warnings and the model's view of it (the turn's own prompt functions)."""

    errors: list[dict]
    warnings: list[dict]
    line: str
    block: str
    section: str
    tokens: int


class SkillVersionList(Contract):
    versions: list[dict]


class SkillTest(Contract):
    """Whether a sample request selects the skill today (the turn's own search)."""

    query: str
    selected: bool
    rank: int | None
    score: float | None
    inlined: bool
    min_similarity: float
    inline_similarity: float
    candidates: list[dict]
    notes: list[str]
