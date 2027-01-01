"""
Git section of the code project dialog (owner only): the state of the chat's project repository.

  GET /api/conversations/{id}/git             branch, default branch, uncommitted changes, remote, forge + CLI
                                              (detected, never installed) + sign-in state, branch naming convention
  PUT /api/conversations/{id}/git/settings    {branch_template}: the convention of THIS repository
                                              (git config --local carlegid.branchTemplate; "" = back to the settings)
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import GitState
from engine.api.dependencies import current_user_id, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, SettingsView

router = APIRouter(prefix="/api/conversations", tags=["git"], dependencies=[Depends(require_owner)])
TEMPLATE = re.compile(r"^(?:[A-Za-z0-9._/-]|\{(?:type|issue|slug|user)\})+$")


class GitSettingsBody(BaseModel):
    branch_template: str = ""


def _repo(services: ConversationStorage, conversation_id: str, user_id: str | None) -> Path | None:
    from engine.integrations.forge.workflow import repo_root

    conversation = owned_conversation(services, conversation_id, user_id)
    folder = (conversation.get("code_folder") or "").strip()
    if not folder or not Path(folder).expanduser().is_dir():
        return None
    return repo_root(Path(folder).expanduser())


def _state(services: SettingsView, repo: Path | None) -> dict:
    from engine.integrations.forge import workflow
    from engine.integrations.forge.detect import detect, forge_settings, git_config

    settings = forge_settings(services)
    if repo is None:
        return {"repo": None, "settings_template": settings.get("branch_template") or workflow.DEFAULT_BRANCH_TEMPLATE}
    remote = str(settings.get("remote") or "origin")
    info = detect(repo, settings, remote)
    changes = workflow.changed_files(repo)
    branch = workflow.current_branch(repo)
    ahead = ""
    if branch and workflow.ref_exists(repo, f"refs/remotes/{remote}/{branch}"):
        code, out = workflow.git(repo, "rev-list", "--count", f"{remote}/{branch}..{branch}")
        ahead = out.strip() if code == 0 else ""
    local_template = git_config(repo, "carlegid.branchTemplate")
    return {
        "repo": str(repo), "branch": branch, "default_branch": workflow.default_branch(repo, remote),
        "changes": [{"path": c.path, "status": c.status} for c in changes[:200]], "change_count": len(changes),
        "ahead": ahead, "forge": info.to_dict(),
        "branch_template": local_template or settings.get("branch_template") or workflow.DEFAULT_BRANCH_TEMPLATE,
        "template_source": "repository" if local_template else "settings",
        "settings_template": settings.get("branch_template") or workflow.DEFAULT_BRANCH_TEMPLATE,
        "draft": settings.get("draft", True) is not False, "max_ci_rounds": int(settings.get("max_ci_rounds") or 3),
    }


@router.get("/{conversation_id}/git", **typed(GitState))
async def git_state(conversation_id: str, user_id: str | None = Depends(current_user_id),
                    services: ConversationStorage = Depends(get_services)):
    from engine.integrations.forge.detect import ForgeInfo, auth_status

    repo = _repo(services, conversation_id, user_id)
    state = await asyncio.to_thread(_state, services, repo)
    forge = state.get("forge")
    if repo is not None and forge and forge.get("available"):
        info = ForgeInfo(forge["kind"], forge["host"], forge["remote"], "", forge["cli_name"], forge["cli_path"])
        state["authenticated"] = await auth_status(info, repo)
    return state


@router.put("/{conversation_id}/git/settings", **typed(GitState))
async def git_settings(conversation_id: str, body: GitSettingsBody, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    from engine.integrations.forge import workflow

    repo = _repo(services, conversation_id, user_id)
    if repo is None:
        raise HTTPException(status_code=404, detail=msg("The project of this chat is not a git repository"))
    template = body.branch_template.strip()
    if template and (len(template) > 80 or not TEMPLATE.match(template) or "{slug}" not in template):
        raise HTTPException(status_code=422, detail=msg(
            "Invalid branch convention: use letters, digits, / - _ . and the placeholders {list} ({required} is required)",
            list="{type} {issue} {slug} {user}", required="{slug}"))
    if template:
        code, out = await asyncio.to_thread(workflow.git, repo, "config", "--local", "carlegid.branchTemplate", template)
    else:
        code, out = await asyncio.to_thread(workflow.git, repo, "config", "--local", "--unset-all", "carlegid.branchTemplate")
        code = 0 if code in (0, 5) else code                    # 5 = the key was not set
    if code != 0:
        raise HTTPException(status_code=500, detail=out.strip()[:300] or "git config failed")
    return await asyncio.to_thread(_state, services, repo)
