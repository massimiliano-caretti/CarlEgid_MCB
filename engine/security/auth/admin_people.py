"""
PC-4.4: the admin panel's people and overview (engine/api/routes/system/admin.py; owner / administrator only).

    people(services)                every account with its role, groups, sign-in source (local, sso, ldap, scim),
                                    last sign-in and last activity, two-step sign-in, disabled
    change(services, actor, id, role=None, disabled=None)
                                    a role or the disabled switch, with the guards below; every change is one
                                    "admin:..." row of the audit log
    overview(services)              the cards at the top: people, active today, groups, quota refusals today, the
                                    last administrator actions
The guards: the owner's own account (the first administrator) keeps its role and is never disabled; nobody changes
their own role or disables themselves from here; the last enabled administrator is never removed (a role taken away
or an account disabled). A sign-in through the company's provider never makes anyone an administrator (sso_groups.py,
scim.py): only the owner, here or in Settings > Users and network, gives the role.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import ROLE_ADMIN, ROLES

ADMIN_AGENT = "admin"
RECENT_ACTIONS = 6


class AdminRefused(ValueError):
    """A change the panel refuses (its text, a msg(), is shown to the administrator)."""


def owner_account(services: ConversationStorage) -> str | None:
    """The owner's own account: the first administrator account made."""
    rows = services.database.query("SELECT id FROM users WHERE role = ? ORDER BY created_at, rowid LIMIT 1",
                                   (ROLE_ADMIN,))
    return rows[0]["id"] if rows else None


def _table(services: ConversationStorage, name: str) -> bool:
    return bool(services.database.query("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)))


def _sources(services: ConversationStorage) -> dict[str, list[str]]:
    """account -> how it signs in besides its own password: sso (OpenID Connect), ldap, scim (provisioned)."""
    found: dict[str, list[str]] = {}
    if _table(services, "oidc_identities"):
        for row in services.database.query("SELECT DISTINCT user_id FROM oidc_identities"):
            found.setdefault(row["user_id"], []).append("sso")
    if _table(services, "scim_links"):
        for row in services.database.query("SELECT kind, id FROM scim_links WHERE kind IN ('ldap', 'user') "
                                           "ORDER BY kind"):
            found.setdefault(row["id"], []).append("scim" if row["kind"] == "user" else "ldap")
    return found


def people(services: ConversationStorage) -> list[dict[str, Any]]:
    db = services.database
    owner = owner_account(services)
    groups: dict[str, list[dict[str, str]]] = {}
    for row in db.query("""SELECT m.user_id, g.id, g.name FROM user_group_members m JOIN user_groups g
                           ON g.id = m.group_id ORDER BY g.name COLLATE NOCASE"""):
        groups.setdefault(row["user_id"], []).append({"id": row["id"], "name": row["name"]})
    sources = _sources(services)
    rows = db.query("""SELECT u.id, u.username, u.display_name, u.role, u.created_at, u.totp_enabled,
                              COALESCE(u.disabled, 0) AS disabled,
                              (SELECT MAX(s.created_at) FROM sessions s WHERE s.user_id = u.id) AS last_sign_in,
                              (SELECT MAX(s.last_seen) FROM sessions s WHERE s.user_id = u.id) AS last_seen,
                              (SELECT MAX(t.started_at) FROM turn_stats t WHERE t.user_id = u.id) AS last_turn
                       FROM users u ORDER BY u.created_at""")
    found = []
    for row in rows:
        kinds = sources.get(row["id"], [])
        found.append({"id": row["id"], "username": row["username"], "name": row["display_name"] or row["username"],
                      "role": row["role"] or "user", "disabled": bool(row["disabled"]), "created_at": row["created_at"],
                      "two_step": bool(row["totp_enabled"]), "last_sign_in": row["last_sign_in"],
                      "last_active": max(filter(None, (row["last_seen"], row["last_turn"])), default=None),
                      "groups": groups.get(row["id"], []), "sources": kinds, "source": kinds[0] if kinds else "local",
                      "owner": row["id"] == owner})
    return found


def _enabled_admins(services: ConversationStorage) -> int:
    return services.database.query("SELECT COUNT(*) AS n FROM users WHERE role = ? AND COALESCE(disabled, 0) = 0",
                                   (ROLE_ADMIN,))[0]["n"]


def audit(services: ConversationStorage, actor_id: str | None, action: str, details: dict[str, Any],
          summary: str, outcome: str = "ok") -> None:
    """One "admin:<action>" row of the audit log (the Overview's recent actions, the Audit log tab)."""
    from engine.maintenance.audit_log import AuditLog

    AuditLog(services.database).record(f"admin:{action}", details, outcome, summary, None, actor_id,
                                       agent=ADMIN_AGENT)


def change(services: ConversationStorage, actor_id: str | None, user_id: str, role: str | None = None,
           disabled: bool | None = None) -> dict[str, Any]:
    """The account's role and / or disabled switch. LookupError: no such account; AdminRefused: a guard."""
    user = services.users.get(user_id)
    if user is None:
        raise LookupError(user_id)
    owner = owner_account(services)
    role_change = role is not None and role != user["role"]
    switch = disabled is not None and bool(disabled) != bool(user.get("disabled"))
    if role_change and role not in ROLES:
        raise AdminRefused(msg("Invalid role: {role}", role=role))
    if (role_change or (switch and disabled)) and user_id == owner:
        raise AdminRefused(msg("The owner's account keeps its administrator role and is never disabled"))
    if (role_change or switch) and user_id == actor_id:
        raise AdminRefused(msg("You cannot change your own role or disable yourself from here"))
    losing = user["role"] == ROLE_ADMIN and not user.get("disabled") and (
        (role_change and role != ROLE_ADMIN) or (switch and disabled))
    if losing and _enabled_admins(services) <= 1:
        raise AdminRefused(msg("At least one administrator must remain"))
    if role_change:
        services.users.set_role(user_id, role)
        audit(services, actor_id, "role", {"user": user_id, "from": user["role"], "to": role},
              f"{user['username']}: {user['role']} -> {role}")
    if switch:
        with services.database.transaction() as conn:
            conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (int(bool(disabled)), user_id))
            if disabled:                                   # signed out everywhere at once
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        from engine.security.auth.user_groups import account_changed
        account_changed()
        audit(services, actor_id, "disable" if disabled else "enable", {"user": user_id},
              f"{user['username']}: {'disabled' if disabled else 'enabled'}")
    return next(person for person in people(services) if person["id"] == user_id)


def overview(services: ConversationStorage) -> dict[str, Any]:
    """The panel's cards: counts of now and of today (since this computer's midnight), the last admin actions."""
    from engine.security.auth.quotas import enabled, since_midnight

    db, since = services.database, since_midnight()
    accounts = db.query("""SELECT COUNT(*) AS people, COALESCE(SUM(COALESCE(disabled, 0)), 0) AS disabled,
                                  COALESCE(SUM(CASE WHEN role = ? THEN 1 ELSE 0 END), 0) AS admins FROM users""",
                        (ROLE_ADMIN,))[0]
    active = db.query("""SELECT COUNT(*) AS n FROM (SELECT user_id FROM turn_stats WHERE started_at >= ?
                         AND user_id IS NOT NULL UNION SELECT user_id FROM sessions WHERE last_seen >= ?)""",
                      (since, since))[0]["n"]
    hits = db.query("SELECT COUNT(*) AS n FROM audit_log WHERE tool = 'quota:refused' AND created_at >= ?",
                    (since,))[0]["n"]
    recent = db.query("""SELECT a.created_at, a.tool, a.summary, a.outcome, COALESCE(u.display_name, u.username)
                         AS actor FROM audit_log a LEFT JOIN users u ON u.id = a.user_id
                         WHERE a.agent = ? ORDER BY a.created_at DESC, a.rowid DESC LIMIT ?""",
                      (ADMIN_AGENT, RECENT_ACTIONS))
    groups = db.query("SELECT COUNT(*) AS n FROM user_groups")[0]["n"]
    return {"people": accounts["people"], "disabled": accounts["disabled"], "admins": accounts["admins"],
            "active_today": active, "groups": groups, "quota_hits_today": hits,
            "quotas_enabled": enabled(services.settings),
            "recent_actions": [{**dict(row), "action": row["tool"].split(":", 1)[-1]} for row in recent]}


__all__ = ["ADMIN_AGENT", "AdminRefused", "audit", "change", "overview", "owner_account", "people"]
