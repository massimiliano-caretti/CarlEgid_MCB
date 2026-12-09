"""
Project routes: creation, editing (name, instructions, documents folder), deletion.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.dependencies import current_user_id, get_access, get_services
from engine.security.auth.access_policy import Access
from engine.coding.workspace.project import validate_code_folder
from engine.coding.workspace.project_hooks import settings_hooks_json
from engine.core.i18n import msg
from engine.api.contracts.records import Deleted, Project, ProjectListItem
from engine.api.contracts import typed
from engine.api.contracts.project_knowledge import ProjectMember, ToolboxCatalog
from engine.core.service_views import ChatAgenda, ConversationStorage, ProjectSetup, ToolCatalogue

router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectBody(BaseModel):
    name: str | None = None
    instructions: str | None = None
    knowledge_path: str | None = None       # documents folder to attach to the project
    code_folder: str | None = None          # code folder the agent works on ("" = none)
    # Project hooks (engine/coding/workspace/project_hooks.py): {"after_edit": [commands], "before_finish": [commands],
    # "after_edit_timeout": s, "before_finish_timeout": s, "more": ["before_tool (run_shell): ./check.sh", ...]};
    # commands run on this computer: owner only
    hooks: dict | None = None
    # Verification level of the coding turns of the project: off | light | standard | thorough, "" = the user's choice
    verification_level: str | None = None
    # Permission preset (engine/agents/tool_choice/toolbox.py PRESETS, "" = none) and toolbox {"allow": [groups], "deny": [groups]}
    tool_preset: str | None = None
    toolbox: dict | None = None
    # "Never leaves this computer" (engine/security/privacy/never_leaves.py): no cloud step, expert call or remote model
    never_leaves: bool | None = None


def _tool_preset(body: ProjectBody) -> str | None:
    """Validated preset key ("" clears it), None when not sent."""
    if body.tool_preset is None:
        return None
    from engine.agents.tool_choice.toolbox import PRESETS

    value = body.tool_preset.strip()
    if value and value not in PRESETS:
        raise HTTPException(status_code=400, detail=msg("Unknown permission preset"))
    return value


def _toolbox_json(body: ProjectBody, services: ToolCatalogue, previous: str | None = None) -> str | None:
    """Validated toolbox as stored (JSON, "" clears it), None when not sent; `previous` keeps its permission rules."""
    if body.toolbox is None:
        return None
    from engine.agents.tool_choice.toolbox import known_groups, validate_toolbox
    from engine.security.permissions.permission_rules import PermissionRuleError

    try:
        return validate_toolbox(body.toolbox, known_groups(services), previous)
    except PermissionRuleError as exc:
        raise HTTPException(status_code=400, detail=msg("Permission rule not understood: {rules}", rules=str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Unknown tool group: {groups}", groups=str(exc))) from exc


def _verification_level(body: ProjectBody) -> str | None:
    """Validated override ("" clears it), None when not sent."""
    if body.verification_level is None:
        return None
    from engine.agents.review.levels import normalize_level

    value = body.verification_level.strip()
    if value and normalize_level(value) is None:
        raise HTTPException(status_code=400, detail=msg("Unknown verification level"))
    return normalize_level(value) or ""


def _hooks_json(body: ProjectBody, access: Access) -> str | None:
    """Validated hooks of the project as stored (JSON), None when not sent."""
    if body.hooks is None:
        return None
    if not access.owner:
        raise HTTPException(status_code=403, detail=msg("Only the owner can set commands that run on this computer"))

    def lines(key: str) -> list[str]:
        value = body.hooks.get(key) or []
        if isinstance(value, str):
            value = value.splitlines()
        if not isinstance(value, list):
            raise HTTPException(status_code=400, detail=msg("Malformed request body"))
        return [str(item) for item in value if str(item).strip()]

    return settings_hooks_json(lines("after_edit"), lines("before_finish"),
                               body.hooks.get("after_edit_timeout"), body.hooks.get("before_finish_timeout"),
                               more=lines("more"))


def _check_computer_folders(body: ProjectBody, access: Access) -> str | None:
    """Folders of the computer: only the owner. Returns the validated code folder."""
    if (body.knowledge_path or body.code_folder) and not access.owner:
        raise HTTPException(status_code=403, detail=msg("Only the owner can link folders of this computer"))
    if not body.code_folder:
        return body.code_folder
    try:
        return str(validate_code_folder(body.code_folder))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


def _validated_fields(body: ProjectBody, access: Access, services: ToolCatalogue, project: dict | None = None) -> dict:
    """Every optional field of the body, validated (HTTP 400 / 403 otherwise); None = not sent, left unchanged."""
    return {"folder": _check_computer_folders(body, access), "hooks": _hooks_json(body, access),
            "verification_level": _verification_level(body), "tool_preset": _tool_preset(body),
            "toolbox": _toolbox_json(body, services, (project or {}).get("toolbox")), "never_leaves": body.never_leaves}


def _owned(services: ConversationStorage, project_id: str, user_id: str | None) -> dict:
    project = services.projects.get(project_id)
    if not project or project["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    return project


def _attach_knowledge(services: ChatAgenda, project_id: str, path: str, user_id: str | None) -> None:
    if services.knowledge is None:                     # a profile without documents: the project has no index
        return
    source = services.knowledge.add_source(path, user_id)
    services.projects.update(project_id, knowledge_source_id=source["id"])
    services.scheduler.start_background_job(
        f"Indexing {source['path']}", "documents", user_id,
        lambda progress: services.knowledge.index_source(source["id"], progress),
    )


@router.get("/toolbox/catalog", **typed(ToolboxCatalog))
async def toolbox_catalog(services: ToolCatalogue = Depends(get_services)):
    """Permission presets and the tool groups a project toolbox can name (no user data)."""
    from engine.agents.tool_choice.toolbox import catalog

    return catalog(services)


@router.get("", **typed(list[ProjectListItem]))
async def list_projects(user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    return services.projects.list(user_id)


@router.post("", **typed(Project))
async def create_project(body: ProjectBody, user_id: str | None = Depends(current_user_id), services: ProjectSetup = Depends(get_services),
                         access: Access = Depends(get_access)):
    fields = _validated_fields(body, access, services)       # everything checked BEFORE anything is written
    try:
        project = services.projects.create(user_id, body.name or "", body.instructions or "")
        services.projects.update(project["id"], **fields)
        if body.knowledge_path:
            _attach_knowledge(services, project["id"], body.knowledge_path, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return services.projects.get(project["id"])


@router.patch("/{project_id}", **typed(Project))
async def update_project(project_id: str, body: ProjectBody, user_id: str | None = Depends(current_user_id),
                         services: ProjectSetup = Depends(get_services), access: Access = Depends(get_access)):
    project = _owned(services, project_id, user_id)
    fields = _validated_fields(body, access, services, project)   # a refused field leaves the project untouched
    try:
        if body.knowledge_path:
            _attach_knowledge(services, project_id, body.knowledge_path, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return services.projects.update(project_id, name=body.name, instructions=body.instructions, **fields)


@router.delete("/{project_id}", **typed(Deleted))
async def delete_project(project_id: str, user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    _owned(services, project_id, user_id)
    services.projects.delete(project_id)
    return {"deleted": True}


# --------------------------------------------------------------------------- #
# Sharing a project with other users
# --------------------------------------------------------------------------- #

class MemberBody(BaseModel):
    username: str


@router.get("/{project_id}/members", **typed(list[ProjectMember]))
async def list_members(project_id: str, user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    project = services.projects.get(project_id)
    if not services.projects.can_use(project, user_id):
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    return services.projects.members(project_id)


@router.post("/{project_id}/members", **typed(list[ProjectMember]))
async def add_member(project_id: str, body: MemberBody, user_id: str | None = Depends(current_user_id),
                     services: ConversationStorage = Depends(get_services)):
    """The owner shares the project: the member reads its chats and creates their own with the same instructions."""
    _owned(services, project_id, user_id)
    member = services.users.find_by_username(body.username)
    if not member:
        raise HTTPException(status_code=404, detail=msg("No user with this name"))
    if member["id"] == user_id:
        raise HTTPException(status_code=400, detail=msg("You already own this project"))
    services.projects.add_member(project_id, member["id"])
    return services.projects.members(project_id)


@router.delete("/{project_id}/members/{member_id}", **typed(list[ProjectMember]))
async def remove_member(project_id: str, member_id: str, user_id: str | None = Depends(current_user_id),
                        services: ConversationStorage = Depends(get_services)):
    project = services.projects.get(project_id)
    # the owner removes anyone; a member can only leave (an outsider gets 404, not the member list)
    if not project or (project["user_id"] != user_id
                       and (member_id != user_id or not services.projects.is_member(project_id, user_id))):
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    services.projects.remove_member(project_id, member_id)
    return services.projects.members(project_id)
