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


class SkillLocations(Contract):
    """Where the Skill Creator can write a new skill (SKC-1), and the starting instructions of one."""

    locations: list[dict]        # {id, source, path, exists, default}
    template: str


class SkillDraftCheck(Contract):
    """The strict check of a new skill's draft (engine/memory/skill_editor/creator.py check_draft)."""

    errors: list[dict]
    warnings: list[dict]
    name: str
    suggested_name: str
    path: str                    # the folder it would be written to
    exists: bool
    text: str                    # the SKILL.md it would write
    files: list[dict]
    line: str
    block: str
    section: str
    tokens: int


class SkillCreated(Contract):
    path: str                    # the new SKILL.md
    folder: str
    name: str
    files: list[dict]
    warnings: list[dict]


class SkillImport(Contract):
    """A skill brought in (a local folder or archive, an official catalog's): what it holds, its check, where it goes."""

    name: str
    description: str
    license: str
    files: list[dict]            # {path, size}
    total_bytes: int
    errors: list[dict]
    warnings: list[dict]
    target: str
    exists: bool
    imported: bool
    path: str                    # the new SKILL.md ("" until imported)
    review: dict = {}            # the safety review: {findings: [{kind, severity, file, line, rule, text, excerpt}],
                                 #  more, digest, high, medium}; with findings, an install needs accept_review = digest


class SkillCatalog(Contract):
    """The official skill catalogs (engine/integrations/skill_catalog.py): every configured source's skills."""

    sources: list[str]
    skills: list[dict]           # {source, path, name, folder, description, license, license_file, license_url,
                                 #  files, total_bytes, url, installable}
    errors: list[dict]           # {source, text, key, params, retry_at}
    checked_at: float | None
