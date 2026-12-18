"""
PC-4.2: the owner's company sign-in settings (Settings > Users and network > Company sign-in;
engine/security/auth/sso_settings.py). Owner only: every route has Depends(require_owner).

    GET  /api/sso                the OpenID Connect and LDAP settings, with their group maps, CarlEgid's groups and
                                 the ones SCIM keeps; a secret only as where it is (environment variable / file)
    PUT  /api/sso/{section}      oidc | ldap: the values changed written into config/settings.local.yaml (a backup
                                 first) and applied at once; secret (optional) kept in data/secrets, never sent back
    POST /api/sso/{section}/test the values in the form tried, unsaved too: the provider's discovery document and keys
                                 (the SSRF guard) / the directory's connection and the service account's bind
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.sso import SsoCheck, SsoSaved, SsoSettings
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.service_views import ConversationStorage
from engine.security.auth import sso_settings

router = APIRouter(prefix="/api/sso", tags=["accounts"], dependencies=[Depends(require_owner)])
SECTIONS = ("oidc", "ldap")


class SsoBody(BaseModel):
    values: dict[str, Any] = {}
    secret: str = ""                    # kept in data/secrets only; never in a settings file, never sent back


def _section(section: str) -> str:
    if section not in SECTIONS:
        raise HTTPException(status_code=404, detail="no such sign-in: oidc or ldap")
    return section


@router.get("", **typed(SsoSettings))
async def sso_view(services: ConversationStorage = Depends(get_services)):
    return await asyncio.to_thread(sso_settings.view, services.settings, services.database)


@router.put("/{section}", dependencies=[Depends(recent_sign_in)], **typed(SsoSaved))
async def sso_save(section: str, body: SsoBody, services: ConversationStorage = Depends(get_services)):
    from engine.api.routes.system.invites import _settings_file

    _section(section)
    try:
        changed = await asyncio.to_thread(sso_settings.save, services.settings, section, body.values, body.secret,
                                          _settings_file(), services.settings.paths.data_dir / "settings_backups")
    except sso_settings.SsoProblem as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ValueError as exc:                            # the local settings file cannot be edited safely
        raise HTTPException(status_code=409, detail=str(exc.args[0] if exc.args else exc)) from None
    view = await asyncio.to_thread(sso_settings.view, services.settings, services.database)
    return {**view, "changed": changed}


@router.post("/{section}/test", **typed(SsoCheck))
async def sso_test(section: str, body: SsoBody, services: ConversationStorage = Depends(get_services)):
    _section(section)
    try:
        if section == "oidc":
            return await sso_settings.check_oidc(services.settings, body.values)
        return await asyncio.to_thread(sso_settings.check_ldap, services.settings, body.values)
    except sso_settings.SsoProblem as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
