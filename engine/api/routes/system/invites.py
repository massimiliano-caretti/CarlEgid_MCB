"""
The owner's invite codes and the phone set-up of Settings > Users and network (UNS-22). Owner only: every route has
Depends(require_owner), so a network user gets 403 before anything is read.

    GET  /api/invites                    the codes (never the code itself), who joined with each, the latest invite
                                         entries of the audit log, the registration mode and the LAN set-up
    POST /api/invites                    a new code {max_uses, expires_in_hours, note}: the code is shown once, with
                                         a QR code of each LAN address carrying it. No role field (refused): an
                                         invited account is always an ordinary user
    POST /api/invites/{id}/revoke        the code stops working (it stays in the list)
    POST /api/invites/qr                 QR codes of the LAN addresses, with {code} or without; {target: "authority"}:
                                         where a phone downloads the local authority's public certificate
    PUT  /api/invites/mode               who may create an account from the network: open | invite | closed, written
                                         to config/settings.local.yaml (a copy of the old file kept) and applied at once

The QR codes are drawn here (segno, already installed for the two-step sign-in), never by a web service. The LAN set-up
names the SHA-256 fingerprints of the server certificate and of the local authority, so the person at the phone can
check that the certificate it is shown is CarlEgid's before trusting it.
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from engine.api.contracts import typed
from engine.api.contracts.invites import InviteCreated, InviteLinks, InviteOf, InvitesPage
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.i18n import msg
from engine.core.ids import is_valid_id
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access
from engine.security.auth.invites import DEFAULT_HOURS, MAX_ACTIVE, MAX_HOURS, MAX_USES, InviteError, InviteStore

router = APIRouter(prefix="/api/invites", tags=["accounts"])
MODES = ("open", "invite", "closed")
EVENTS_SHOWN = 20
BACKUP_TAG = "invites-mode"


class NewInviteBody(BaseModel):
    """No role here on purpose: an unknown field (role, admin...) is refused with 422."""

    model_config = ConfigDict(extra="forbid")
    max_uses: int = 1
    expires_in_hours: float = DEFAULT_HOURS
    note: str = ""


class QrBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = None
    target: str = "page"               # page (the interface, + the code) | authority (the local authority's certificate)


class ModeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str


def audit_invite(services: ConversationStorage, event: str, details: dict, outcome: str, summary: str,
                 user_id: str | None) -> None:
    """An invite entry of the audit log (create, revoke, mode, redeem, refused)."""
    from engine.maintenance.audit_log import AuditLog

    AuditLog(services.database).record(event, details, outcome, summary, None, user_id, agent="invites")


def _mode(server) -> str:
    if not server.remote_registration:
        return "closed"
    return "invite" if getattr(server, "registration_invites", False) else "open"


def _lan(services: ConversationStorage) -> dict:
    from engine.api.routes.system.system import network_info
    from engine.core.platform.tls import authority_certificate, certificate_fingerprints

    info = network_info(services)
    data_dir = services.settings.paths.data_dir
    fingerprints = certificate_fingerprints(data_dir) if info["https"] else {"server": None, "authority": None}
    authority = info["https"] and authority_certificate(data_dir) is not None
    return {"lan_access": info["lan_access"], "https": info["https"], "addresses": info["addresses"],
            "fingerprints": fingerprints, "authority": bool(authority)}


def _urls(services: ConversationStorage, code: str | None, target: str) -> list[tuple[str, str]]:
    """(address, url) per LAN address: the interface's page (carrying the code when there is one) or the authority's
    certificate (at the page's address with server.single_address, else at the engine's own)."""
    from engine.api.routes.system.system import network_info
    from engine.api.routes.system.tls_authority import PATH
    from engine.core.platform.tls import authority_certificate

    info = network_info(services)
    if target == "authority":
        if not info["https"] or authority_certificate(services.settings.paths.data_dir) is None:
            return []
        single = bool(getattr(services.settings.server, "single_address", False))
        return [(address, f"{address}{PATH}") for address in (info["addresses"] if single else info["engine_addresses"])]
    code = (code or "").strip()
    return [(address, f"{address}/?invite={quote(code)}" if code else f"{address}/") for address in info["addresses"]]


def _links(services: ConversationStorage, code: str | None, target: str = "page") -> list[dict]:
    """One QR code per LAN address (_urls)."""
    import segno

    links = []
    for address, url in _urls(services, code, target):
        svg = segno.make(url, error="m").svg_inline(scale=4, border=4, dark="#000", light="#fff")
        links.append({"address": address, "url": url, "qr_svg": svg})
    return links


def _events(services: ConversationStorage) -> list[dict]:
    rows = services.database.query("SELECT created_at, tool, outcome, summary, arguments FROM audit_log WHERE tool LIKE "
                                   "'invite:%' ORDER BY created_at DESC, rowid DESC LIMIT ?", (EVENTS_SHOWN,))
    events = []
    for row in rows:
        try:
            details = json.loads(row["arguments"] or "{}")
        except ValueError:
            details = {}
        events.append({"created_at": row["created_at"], "event": row["tool"].split(":", 1)[1],
                       "outcome": row["outcome"], "summary": row["summary"],
                       "address": details.get("address") if isinstance(details, dict) else None})
    return events


def _settings_file():
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    return local_config_path(config_file())


@router.get("", **typed(InvitesPage))
async def invites_page(_: Access = Depends(require_owner), services: ConversationStorage = Depends(get_services)):
    return {"mode": _mode(services.settings.server), "invites": InviteStore(services.database).list(),
            "events": _events(services), "lan": _lan(services), "settings_file": str(_settings_file()),
            "limits": {"max_uses": MAX_USES, "max_hours": MAX_HOURS, "max_active": MAX_ACTIVE}}


@router.post("", dependencies=[Depends(recent_sign_in)], **typed(InviteCreated))
async def create_invite(body: NewInviteBody, access: Access = Depends(require_owner),
                        services: ConversationStorage = Depends(get_services)):
    try:
        invite, code = InviteStore(services.database).create(access.user_id, body.max_uses, body.expires_in_hours,
                                                             body.note)
    except InviteError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    audit_invite(services, "invite:create", {"invite": invite["id"], "hint": invite["hint"], "max_uses": invite["max_uses"],
                                             "expires_at": invite["expires_at"]}, "ok",
                 f"invite {invite['hint']} made ({invite['max_uses']} uses, until {invite['expires_at']})", access.user_id)
    return {"invite": invite, "code": code, "links": _links(services, code)}


@router.post("/qr", **typed(InviteLinks))
async def invite_qr(body: QrBody, _: Access = Depends(require_owner), services: ConversationStorage = Depends(get_services)):
    if body.target not in ("page", "authority"):
        raise HTTPException(status_code=400, detail=msg("Invalid value for {field}", field="target"))
    return {"links": _links(services, body.code, body.target)}


@router.post("/{invite_id}/revoke", **typed(InviteOf))
async def revoke_invite(invite_id: str, access: Access = Depends(require_owner),
                        services: ConversationStorage = Depends(get_services)):
    invite = InviteStore(services.database).revoke(invite_id) if is_valid_id(invite_id) else None
    if invite is None:
        raise HTTPException(status_code=404, detail=msg("Invite code not found"))
    audit_invite(services, "invite:revoke", {"invite": invite_id, "hint": invite["hint"]}, "ok",
                 f"invite {invite['hint']} revoked", access.user_id)
    return {"invite": invite}


@router.put("/mode", **typed(InvitesPage))
async def set_mode(body: ModeBody, access: Access = Depends(require_owner),
                   services: ConversationStorage = Depends(get_services)):
    if body.mode not in MODES:
        raise HTTPException(status_code=400, detail=msg("Invalid value for {field}", field="mode"))
    from engine.core.settings.local_edit import write_local_values

    server = services.settings.server
    wanted = {"remote_registration": body.mode != "closed"}
    if body.mode != "closed":
        wanted["registration_invites"] = body.mode == "invite"
    changes = [(("server", key), value) for key, value in wanted.items()]
    path = _settings_file()
    try:
        await asyncio.to_thread(write_local_values, changes, path, services.settings.paths.data_dir / "settings_backups",
                                BACKUP_TAG)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None
    for key, value in wanted.items():                  # applied at once: no restart needed
        setattr(server, key, value)
    audit_invite(services, "invite:mode", {"mode": body.mode}, "ok", f"registration from the network: {body.mode}",
                 access.user_id)
    return await invites_page(access, services)


__all__ = ["audit_invite", "router"]
