"""
Path permission rules (allow / ask / deny the agent's tools on a folder): list, add, remove.
Impact grants (permissions/grants.py): list the active ones with the sandbox status, revoke.
Online consents (engine/domains/framework/online.py): listed with the grants, revocable.
The rules by tool and command of a chat (permissions/permission_rules.py): GET /effective lists them (read-only here:
they live in the settings, the project / chat toolbox and the code folder's files).

Reserved for the owner: the rules concern the files of this computer, which network
users cannot reach anyway. Personal rules have no project; project rules belong to
a project of the user and apply only to its chats.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.chat import Ok
from engine.api.contracts.permissions import Grants, PathRuleEntry, PathRules, ProjectNetwork, SandboxImagePulled
from engine.api.contracts.system import EffectiveRules
from engine.api.dependencies import get_services, owned_conversation, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.security.permissions.path_rules import ACTIONS, SCOPES
from engine.core.service_views import ChatWorkspace, ConversationStorage, PermissionsSandbox, SettingsView, ToolTurn

router = APIRouter(prefix="/api/permission-rules", tags=["permissions"])


class RuleBody(BaseModel):
    action: str                         # allow | ask | deny
    path: str                           # absolute, "~/..." or relative to the open project
    scope: str = "all"                  # file_read | file_write | shell | all
    project_id: str | None = None       # project rule (None = personal rule)


def _store(services: PermissionsSandbox):
    if not services.path_rules:
        raise HTTPException(status_code=503, detail=msg("Permission rules are not available"))
    return services.path_rules


def _check_project(services: ConversationStorage, project_id: str | None, user_id: str | None) -> None:
    """A project rule only on a project of the user (not on one shared with them)."""
    if not project_id:
        return
    project = services.projects.get(project_id)
    if not project or project["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Project not found"))


@router.get("", **typed(PathRules))
async def list_rules(project_id: str | None = None, access: Access = Depends(require_owner),
                     services: ChatWorkspace = Depends(get_services)):
    """Personal rules, or (with project_id) the rules of that project."""
    _check_project(services, project_id, access.user_id)
    rules = _store(services).list(access.user_id, project_id, include_global=not project_id)
    return {"rules": [rule.to_dict() for rule in rules], "actions": list(ACTIONS), "scopes": list(SCOPES)}


@router.post("", **typed(PathRuleEntry))
async def add_rule(body: RuleBody, access: Access = Depends(require_owner), services: ChatWorkspace = Depends(get_services)):
    _check_project(services, body.project_id, access.user_id)
    try:
        rule = _store(services).add(access.user_id, body.action, body.path, body.scope, body.project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return rule.to_dict()


class ProjectNetworkBody(BaseModel):
    project_id: str
    enabled: bool


def _project_network_grants(services: PermissionsSandbox, user_id: str | None, project_id: str) -> list:
    key = f"project:{project_id}"
    return [g for g in services.permissions.grants.active(user_id)
            if g.kind == "project" and g.project_key == key and "*" in g.categories.get("network", [])]


@router.get("/grants", **typed(Grants))
async def list_grants(project_id: str | None = None, access: Access = Depends(require_owner),
                      services: ChatWorkspace = Depends(get_services)):
    """Active impact grants (this command / turn / hour / project), each revocable; plus what the sandbox can do here."""
    from engine.sandbox.core import sandbox_status

    _check_project(services, project_id, access.user_id)
    grants = services.permissions.grants.active(access.user_id)
    sandbox = await asyncio.to_thread(sandbox_status, services.settings.agent)      # it may ask a container engine
    result = {"grants": [grant.to_dict() for grant in grants], "sandbox": sandbox}
    if project_id:
        result["project_network"] = bool(_project_network_grants(services, access.user_id, project_id))
    else:                                       # the OK given to online services (engine/domains/framework/online.py)
        from engine.domains.framework.online import store_of
        result["online"] = store_of(services).list(access.user_id)
    return result


@router.post("/sandbox-image", **typed(SandboxImagePulled))
async def pull_sandbox_image(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    """
    The container sandbox's first use: downloads its image (agent.sandbox_container_image, size shown on the button)
    with the installed engine. Only on the owner's click: no run ever pulls it (engine/sandbox/core/container.py).
    """
    import asyncio

    from engine.sandbox.core import sandbox_status
    from engine.sandbox.core.container import pull_image

    result = await asyncio.to_thread(pull_image, services.settings.agent)
    if not result["ok"]:
        raise HTTPException(status_code=502, detail=msg("The sandbox image could not be downloaded: {error}",
                                                        error=result["detail"] or "?"))
    return {**result, "sandbox": sandbox_status(services.settings.agent)}


@router.post("/project-network", **typed(ProjectNetwork))
async def set_project_network(body: ProjectNetworkBody, access: Access = Depends(require_owner),
                              services: ChatWorkspace = Depends(get_services)):
    """Tests and scripts of the project may use the network (a revocable "for this project" grant of any host)."""
    _check_project(services, body.project_id, access.user_id)
    existing = _project_network_grants(services, access.user_id, body.project_id)
    if body.enabled and not existing:
        services.permissions.grants.add("project", {"network": ["*"]}, user_id=access.user_id, conversation_id=None,
                                        project_key=f"project:{body.project_id}", label="network: any host (project setting)",
                                        project_days=float(getattr(services.settings.agent, "impact_project_grant_days", 30) or 30))
    if not body.enabled:
        for grant in existing:
            services.permissions.grants.revoke(grant.id, access.user_id)
    return {"project_network": body.enabled}


@router.delete("/grants/{grant_id}", **typed(Ok))
async def revoke_grant(grant_id: str, access: Access = Depends(require_owner), services: PermissionsSandbox = Depends(get_services)):
    if not services.permissions.grants.revoke(grant_id, access.user_id):
        raise HTTPException(status_code=404, detail=msg("Grant not found"))
    return {"ok": True}


@router.delete("/online/{service}", **typed(Ok))
async def revoke_online(service: str, access: Access = Depends(require_owner),
                        services: PermissionsSandbox = Depends(get_services)):
    """Revokes the OK given to an online service (permanent, time window and chat grants alike)."""
    from engine.domains.framework.online import store_of

    if not store_of(services).revoke(access.user_id, service):
        raise HTTPException(status_code=404, detail=msg("Grant not found"))
    return {"ok": True}


@router.get("/effective", **typed(EffectiveRules))
async def effective_rules(conversation_id: str, access: Access = Depends(require_owner),
                          services: ToolTurn = Depends(get_services)):
    """
    The allow / ask / deny rules by tool and command that judge this chat's calls (settings, its project, the chat,
    CarlEgid.md and .claude/settings.json of its code folder), deny > ask > allow; entries not understood in problems.
    """
    from engine.security.permissions.permission_rules import EFFECTS
    from engine.security.permissions.rule_sources import code_folder_of, rules_for_conversation

    conversation = owned_conversation(services, conversation_id, access.user_id)
    ruleset = rules_for_conversation(services, conversation, code_folder_of(services, conversation))
    names = [tool.name for tool in services.tools.all()]
    rules = [{**rule.public(), "tools": [name for name in names if rule.reaches(name)]} for rule in ruleset.rules]
    return {"conversation_id": conversation_id, "precedence": list(EFFECTS), "rules": rules,
            "problems": [str(problem) for problem in ruleset.problems]}


@router.delete("/{rule_id}", **typed(Ok))
async def delete_rule(rule_id: str, access: Access = Depends(require_owner), services: PermissionsSandbox = Depends(get_services)):
    if not _store(services).delete(rule_id, access.user_id):
        raise HTTPException(status_code=404, detail=msg("Rule not found"))
    return {"ok": True}
