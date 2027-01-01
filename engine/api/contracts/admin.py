"""Response contracts of the admin panel (engine/api/routes/system/admin.py, PC-4.4)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class AdminAction(Contract):
    created_at: str
    action: str                            # role, disable, enable, quota, quota_settings, group_create...
    summary: str | None = None
    actor: str | None = None               # the administrator's name (None: this computer, nobody signed in)


class AdminOverview(Contract):
    people: int
    disabled: int
    admins: int
    active_today: int                      # accounts with a turn or a request since this computer's midnight
    groups: int
    quota_hits_today: int                  # turns and agent runs a quota refused today
    quotas_enabled: bool
    recent_actions: list[AdminAction]


class AdminGroupRef(Contract):
    id: str
    name: str


class AdminPerson(Contract):
    id: str
    username: str
    name: str
    role: str                              # admin | user
    disabled: bool
    created_at: str
    two_step: bool
    last_sign_in: str | None = None
    last_active: str | None = None
    groups: list[AdminGroupRef]
    sources: list[str]                     # sso, ldap, scim (none: only its own password)
    source: str                            # the first of them, else "local"
    owner: bool                            # the owner's own account: keeps its role, never disabled


class AdminPeople(Contract):
    people: list[AdminPerson]
    you: str | None = None                 # the administrator asking (None: this computer, nobody signed in)


class QuotaSettings(Contract):
    enabled: bool
    messages_per_day: int                  # the default of every account (0 = none)
    tokens_per_day: int


class QuotaRow(Contract):
    scope: str                             # user | group
    target_id: str
    messages_per_day: int | None = None    # None = no limit of that kind from this row
    tokens_per_day: int | None = None
    updated_at: str | None = None
    removed: bool = False


class QuotaAccount(Contract):
    id: str
    name: str
    admin: bool                            # never limited
    disabled: bool
    groups: list[str]
    limits: dict[str, Any]                 # {kind: {limit, source: user | group | default, group?} | None}
    used: dict[str, int]                   # today: messages, tokens


class QuotaGroup(Contract):
    id: str
    name: str
    members: int


class AdminQuotas(Contract):
    settings: QuotaSettings
    rows: list[QuotaRow]
    accounts: list[QuotaAccount]
    groups: list[QuotaGroup]
    resets_in_s: int


class QuotaRemoved(Contract):
    removed: bool


class AdminCollection(Contract):
    id: str
    name: str
    user_id: str | None = None
    owner: str                             # its owner's name ("owner": this computer's)
    created_at: str | None = None
    member_accounts: int
    folders: int
    groups: list[dict[str, Any]]           # {id, name, access: owner | write | read}


class AdminCollections(Contract):
    collections: list[AdminCollection]
    available: bool                        # false: the documents feature is off


class AuditRow(Contract):
    id: str
    created_at: str
    user_id: str | None = None
    person: str                            # "owner": this computer, nobody signed in; "": an account deleted since
    agent: str | None = None
    action: str
    outcome: str
    summary: str | None = None
    arguments: str | None = None           # JSON text, secrets masked when written (audit_log.py)
    decided_by: str | None = None
    conversation_id: str | None = None


class AuditPage(Contract):
    rows: list[AuditRow]
    total: int


class AuditChoices(Contract):
    actions: list[dict[str, Any]]          # {action, count}, the most frequent first
    people: list[dict[str, Any]]           # {id, name}; id "owner" = this computer with nobody signed in


class QuotaStatus(Contract):
    """GET /api/quotas/mine: the asking account's own quota today."""
    enabled: bool
    limited: bool
    limits: dict[str, Any]
    used: dict[str, int]
    resets_in_s: int
