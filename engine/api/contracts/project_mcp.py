"""Response contracts of a project's .mcp.json consent (engine/api/routes/integrations/project_mcp.py): no secret."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class ProjectMcpServer(Contract):
    name: str
    connector: str
    summary: str                 # what it runs or reaches and the variable NAMES it reads


class ProjectMcpStatus(Contract):
    root: str
    file: str
    digest: str
    status: str                  # none | pending | approved | denied
    servers: list[ProjectMcpServer]
    problems: list[str]
    answered_at: Any = None
