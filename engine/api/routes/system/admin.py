"""
PC-4.4: the admin panel (interface/js/components/admin_panel.js, #/admin). Owner / administrator only: every route
of `router` has Depends(require_owner), a network user without the administrator role gets 403 before anything is
read. The groups' editor is FEAT-19's own (/api/groups), the usage is FEAT-21's (/api/stats?scope=all), a
collection's sharing is PC-4.3's (/api/knowledge/collections/{id}/groups): the panel reuses them.

    GET    /api/admin/overview               the cards: people, active today, groups, quota refusals, last actions
    GET    /api/admin/people                 every account: role, groups, sign-in source, last sign-in, disabled
    PATCH  /api/admin/people/{id}            {role?, disabled?}: never the owner's own account, never yourself,
                                             never the last administrator (engine/security/auth/admin_people.py)
    GET    /api/admin/quotas                 the switch and defaults, the rows, every account's limits and today's use
    PUT    /api/admin/quotas/settings        {enabled, messages_per_day, tokens_per_day} -> settings.local.yaml
    PUT    /api/admin/quotas/{scope}/{id}    {messages_per_day, tokens_per_day} of an account or a group (both
                                             empty: no row)
    DELETE /api/admin/quotas/{scope}/{id}    the row
    GET    /api/admin/collections            every document collection with its owner, groups and access
    GET    /api/admin/audit                  the audit log of every account, filtered, a page (audit_query.py)
    GET    /api/admin/audit/choices          the filters' actions and people
    GET    /api/admin/audit.csv              the same filter as a CSV file
Every account reads its own quota today at GET /api/quotas/mine (engine/api/routes/system/quotas.py).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.admin import (
    AdminCollections, AdminOverview, AdminPeople, AdminPerson, AdminQuotas, AuditChoices, AuditPage, QuotaRemoved,
    QuotaRow, QuotaSettings,
)
from engine.api.dependencies import get_access, get_services, require_owner, recent_sign_in
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda, ConversationStorage
from engine.security.auth import admin_people, quotas
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_owner)])


class PersonChange(BaseModel):
    role: str | None = None
    disabled: bool | None = None


class QuotaSettingsBody(BaseModel):
    enabled: bool
    messages_per_day: int = 0
    tokens_per_day: int = 0


class QuotaBody(BaseModel):
    messages_per_day: int | None = None
    tokens_per_day: int | None = None


def _scope(scope: str) -> str:
    if scope not in quotas.SCOPES:
        raise HTTPException(status_code=404, detail=msg("Not found"))
    return scope


@router.get("/overview", **typed(AdminOverview))
async def overview(services: ConversationStorage = Depends(get_services)):
    return await asyncio.to_thread(admin_people.overview, services)


@router.get("/people", **typed(AdminPeople))
async def people(access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    return {"people": await asyncio.to_thread(admin_people.people, services), "you": access.user_id}


@router.patch("/people/{user_id}", dependencies=[Depends(recent_sign_in)], **typed(AdminPerson))
async def change_person(user_id: str, body: PersonChange, access: Access = Depends(get_access),
                        services: ConversationStorage = Depends(get_services)):
    try:
        return await asyncio.to_thread(admin_people.change, services, access.user_id, user_id, body.role,
                                       body.disabled)
    except LookupError:
        raise HTTPException(status_code=404, detail=msg("User not found")) from None
    except admin_people.AdminRefused as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None


def _quota_view(services: ConversationStorage) -> dict:
    users = admin_people.people(services)
    used = quotas.used_today(services, [user["id"] for user in users])
    members: dict[str, int] = {}
    for row in services.database.query("SELECT group_id FROM user_group_members"):
        members[row["group_id"]] = members.get(row["group_id"], 0) + 1
    options = quotas.options(services.settings)
    accounts = [{"id": user["id"], "name": user["name"], "admin": user["role"] == "admin",
                 "disabled": user["disabled"], "groups": [group["name"] for group in user["groups"]],
                 "limits": quotas.limits(services, user["id"], ignore_switch=True),
                 "used": used.get(user["id"], {"messages": 0, "tokens": 0})} for user in users]
    return {"settings": {"enabled": options.get("enabled") is True,
                         "messages_per_day": int(options.get("messages_per_day") or 0),
                         "tokens_per_day": int(options.get("tokens_per_day") or 0)},
            "rows": quotas.listing(services), "accounts": accounts,
            "groups": [{"id": row["id"], "name": row["name"], "members": members.get(row["id"], 0)}
                       for row in services.database.query("SELECT id, name FROM user_groups ORDER BY name "
                                                          "COLLATE NOCASE")],
            "resets_in_s": quotas.seconds_to_reset()}


@router.get("/quotas", **typed(AdminQuotas))
async def quota_view(services: ConversationStorage = Depends(get_services)):
    return await asyncio.to_thread(_quota_view, services)


@router.put("/quotas/settings", **typed(QuotaSettings))
async def quota_settings(body: QuotaSettingsBody, access: Access = Depends(get_access),
                         services: ConversationStorage = Depends(get_services)):
    """The switch and the defaults into config/settings.local.yaml (the old file kept in data/settings_backups);
    they apply at once."""
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.core.settings.local_edit import write_local_values

    values = {"enabled": body.enabled, "messages_per_day": body.messages_per_day, "tokens_per_day": body.tokens_per_day}
    if not all(0 <= values[kind] <= quotas.MAX_LIMIT for kind in quotas.KINDS):
        raise HTTPException(status_code=400, detail=msg("A limit is a whole number from 0 to {max}, or empty for no "
                                                        "limit", max=quotas.MAX_LIMIT))
    try:
        await asyncio.to_thread(write_local_values, [(("integrations", "quotas", key), value)
                                                     for key, value in values.items()],
                                local_config_path(config_file()), services.settings.paths.data_dir / "settings_backups",
                                "quotas")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    section = services.settings.integrations.get("quotas")
    services.settings.integrations["quotas"] = {**(section if isinstance(section, dict) else {}), **values}
    await asyncio.to_thread(admin_people.audit, services, access.user_id, "quota_settings", values,
                            f"quotas {'on' if body.enabled else 'off'}: {body.messages_per_day} messages, "
                            f"{body.tokens_per_day} tokens a day by default")
    return values


@router.put("/quotas/{scope}/{target_id}", **typed(QuotaRow))
async def set_quota(scope: str, target_id: str, body: QuotaBody, access: Access = Depends(get_access),
                    services: ConversationStorage = Depends(get_services)):
    try:
        row = await asyncio.to_thread(quotas.set_quota, services, _scope(scope), target_id, body.messages_per_day,
                                      body.tokens_per_day)
    except LookupError:
        raise HTTPException(status_code=404, detail=msg("Not found")) from None
    except quotas.QuotaProblem as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    await asyncio.to_thread(admin_people.audit, services, access.user_id, "quota",
                            {"scope": scope, "target": target_id, "messages_per_day": body.messages_per_day,
                             "tokens_per_day": body.tokens_per_day},
                            f"{scope} {target_id}: {body.messages_per_day} messages, {body.tokens_per_day} tokens")
    return row or {"scope": scope, "target_id": target_id, "removed": True}


@router.delete("/quotas/{scope}/{target_id}", **typed(QuotaRemoved))
async def remove_quota(scope: str, target_id: str, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    removed = await asyncio.to_thread(quotas.remove, services, _scope(scope), target_id)
    if removed:
        await asyncio.to_thread(admin_people.audit, services, access.user_id, "quota",
                                {"scope": scope, "target": target_id, "removed": True}, f"{scope} {target_id}: removed")
    return {"removed": removed}


def _collections(services: ChatAgenda) -> dict:
    knowledge = getattr(services, "knowledge", None)
    if knowledge is None:
        return {"collections": [], "available": False}
    names = {row["id"]: row["display_name"] or row["username"]
             for row in services.database.query("SELECT id, username, display_name FROM users")}
    return {"collections": [{**row, "owner": names.get(row["user_id"]) or "owner"}
                            for row in knowledge.collections_overview()], "available": True}


@router.get("/collections", **typed(AdminCollections))
async def collections(services: ChatAgenda = Depends(get_services)):
    return await asyncio.to_thread(_collections, services)


def _filters(person: str, action: str, outcome: str, text: str, since: str, until: str) -> dict:
    return {"person": person[:64], "action": action[:200], "outcome": outcome[:16], "text": text[:200],
            "since": since[:10], "until": until[:10]}


@router.get("/audit", **typed(AuditPage))
async def audit(person: str = "", action: str = "", outcome: str = "", text: str = "", since: str = "",
                until: str = "", limit: int = 100, offset: int = 0,
                services: ConversationStorage = Depends(get_services)):
    from engine.maintenance.audit_query import page

    return await asyncio.to_thread(page, services.database, limit, offset,
                                   **_filters(person, action, outcome, text, since, until))


@router.get("/audit/choices", **typed(AuditChoices))
async def audit_choices(services: ConversationStorage = Depends(get_services)):
    from engine.maintenance.audit_query import choices

    return await asyncio.to_thread(choices, services.database)


@router.get("/audit.csv")
async def audit_csv(person: str = "", action: str = "", outcome: str = "", text: str = "", since: str = "",
                    until: str = "", services: ConversationStorage = Depends(get_services)):
    from engine.maintenance.audit_query import csv_text

    text_csv = await asyncio.to_thread(csv_text, services.database,
                                       **_filters(person, action, outcome, text, since, until))
    return Response("\ufeff" + text_csv, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="carlegid-audit-log.csv"',
                             "Cache-Control": "no-store"})
