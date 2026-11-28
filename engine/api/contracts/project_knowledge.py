"""
Response contracts of a project's members, toolbox catalog and knowledge (engine/api/routes/knowledge/projects.py,
proposals.py). The proposal card itself is engine/api/contracts/records.py Proposal.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract
from engine.api.contracts.records import Proposal


class ProjectMember(Contract):
    id: str
    username: str
    display_name: str | None
    added_at: str


class ToolboxCatalog(Contract):
    """The presets and tool groups a project toolbox can name (engine/agents/tool_choice/toolbox.py catalog)."""

    presets: list[dict[str, Any]]
    groups: list[str]
    subgroups: dict[str, list[str]]


class ProjectKnowledgeText(Contract):
    project_root: str
    location: str                          # file | carlegid_md
    path: str
    file: str
    text: str


class InstructionsLint(Contract):
    project_root: str
    files: list[str]
    findings: list[dict[str, Any]]         # {kind, file, line, subject, detail}
    enabled: bool


class KnowledgeProposed(Contract):
    proposal: Proposal | None              # null: nothing to propose
