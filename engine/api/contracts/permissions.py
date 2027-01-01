"""Response contracts of the owner's folder rules and grants (engine/api/routes/system/permissions.py), shown by the
Settings panel of the web interface (the rules by tool and command are system.EffectiveRules)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class PathRuleEntry(Contract):
    """An allow / ask / deny rule on a folder (engine/security/permissions/path_rules.py PathRule.to_dict)."""

    id: str
    action: str                  # allow | ask | deny
    path: str                    # as the user wrote it
    scope: str                   # file_read | file_write | shell | all
    project_id: str | None       # None = a personal rule
    created_at: str


class PathRules(Contract):
    rules: list[PathRuleEntry]
    actions: list[str]
    scopes: list[str]


class Grants(Contract):
    """The active impact grants, what the sandbox can do here, and the project's network switch or the online OKs."""

    grants: list[dict[str, Any]]  # engine/security/permissions/grants.py Grant.to_dict
    sandbox: dict[str, Any]       # engine/sandbox/core/detection.py sandbox_status
    project_network: bool | None = None
    online: list[Any] | None = None


class SandboxImagePulled(Contract):
    ok: bool
    sandbox: dict[str, Any]


class ProjectNetwork(Contract):
    project_network: bool
