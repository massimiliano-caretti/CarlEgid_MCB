"""Response contracts of the owner's invite codes and phone set-up (engine/api/routes/system/invites.py, UNS-22)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class Invite(Contract):
    """An invite code as the owner's list shows it (engine/security/auth/invites.py): never the code or its hash."""

    id: str
    hint: str                          # the first group of the code, "ABCD-…"
    note: str
    max_uses: int
    uses: int
    expires_at: str
    created_at: str
    revoked_at: str | None
    state: str                         # active | used | expired | revoked


class InviteLink(Contract):
    address: str                       # the LAN address of the interface
    url: str                           # the address with ?invite=<code> when a code is given
    qr_svg: str                        # the QR code of url, drawn here (segno), never by a web service


class LanSetup(Contract):
    lan_access: bool
    https: bool
    addresses: list[str]
    fingerprints: dict[str, str | None]    # SHA-256 of the server certificate and of the local authority
    authority: bool                        # a local authority exists (its QR code: POST /api/invites/qr target=authority)


class InvitesPage(Contract):
    mode: str                          # open | invite | closed: who may create an account from the network
    invites: list[dict[str, Any]]      # Invite + joined: [{user_id, username, used_at}]
    events: list[dict[str, Any]]       # the latest invite entries of the audit log
    lan: LanSetup
    limits: dict[str, int]
    settings_file: str


class InviteCreated(Contract):
    invite: Invite
    code: str                          # shown ONCE: only its hash is kept
    links: list[InviteLink]


class InviteLinks(Contract):
    links: list[InviteLink]


class InviteOf(Contract):
    invite: Invite
