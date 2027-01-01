"""
Settings > Artifacts (owner only): the global choice for the capabilities the owner decides
(engine/assistant/artifacts/runtime/policy.py).

  GET /api/artifact-policy    {ask, connectors, choices}: "ask" (decide per artifact, the default) | "never"
  PUT /api/artifact-policy    {ask?, connectors?}: saved in <data_dir>/artifact_policy.json, in force at once

and, for every account, what it always allows the artifacts' pages (engine/assistant/artifacts/runtime/grants.py):

  GET    /api/artifact-grants                              {grants: [{artifact_id, title, kind, capability, granted_at}]}
  DELETE /api/artifact-grants/{artifact_id}/{capability}   revoked: the page asks again at its next use
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.artifact_runtime import ArtifactGrants, ArtifactPolicy
from engine.api.dependencies import get_access, get_services, require_owner
from engine.assistant.artifacts.runtime import policy
from engine.assistant.artifacts.runtime import grants as granting
from engine.assistant.artifacts.runtime.viewer import LOCAL_KEY
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/artifact-policy", tags=["artifacts"], dependencies=[Depends(require_owner)])
grants_router = APIRouter(prefix="/api/artifact-grants", tags=["artifacts"])


class PolicyBody(BaseModel):
    ask: str | None = None
    connectors: str | None = None


def _view(values: dict) -> dict:
    return {**values, "choices": list(policy.CHOICES)}


@router.get("", **typed(ArtifactPolicy))
async def get_policy(services: SettingsView = Depends(get_services)):
    return _view(policy.current(services.settings.paths.data_dir))


@router.put("", **typed(ArtifactPolicy))
async def set_policy(body: PolicyBody, services: SettingsView = Depends(get_services)):
    try:
        values = policy.save(services.settings.paths.data_dir, body.model_dump(exclude_none=True))
    except policy.PolicyError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return _view(values)


def _key(access: Access) -> str:
    """The caller's viewer key (runtime/viewer.py); a network request with nobody signed in has none."""
    if access.user_id:
        return access.user_id
    if access.local and not access.restricted:
        return LOCAL_KEY
    raise HTTPException(status_code=401, detail=msg("Sign-in required"))


@grants_router.get("", **typed(ArtifactGrants))
async def list_grants(access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    return {"grants": granting.Grants(services.database).listing(_key(access))}


@grants_router.delete("/{artifact_id}/{capability}", **typed(ArtifactGrants))
async def revoke_grant(artifact_id: str, capability: str, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    grants = granting.Grants(services.database)
    key = _key(access)
    if capability in granting.GATED:
        grants.set(str(artifact_id)[:64], key, capability, False)
    return {"grants": grants.listing(key)}
