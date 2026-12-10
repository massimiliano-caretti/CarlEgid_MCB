"""
FEAT-20: signing in with the company directory's password (LDAP: Active Directory, OpenLDAP, FreeIPA...), off by
default (integrations.ldap.enabled), through CarlEgid's own LDAPv3 client (ldap_client.py: nothing installed).

When a sign-in's password is not the CarlEgid account's own, and the directory is on:
  1. CarlEgid's service account binds (bind_dn; its password in CARLEGID_LDAP_BIND_PASSWORD or data/secrets/
     ldap_bind_password, sealed at rest with the owner's switch; no bind_dn = an anonymous search where allowed)
  2. one subtree search under base_dn with user_filter, the name escaped (RFC 4515: "(uid={username})",
     "(sAMAccountName={username})"): exactly one entry, else the sign-in fails like a wrong password
  3. that entry's DN binds with the password typed (never an empty one: that would be an anonymous bind)
  4. the CarlEgid account of that DN (scim_links kind "ldap"): the one linked before, else (create_accounts) a new
     ordinary account for it; never an account matched by name, never an administrator's
  5. the account's own two-step code when it has one
  6. its groups (memberOf, and the group search under group_base_dn with group_filter when set) keep the groups of
     group_map in step (sso_groups.py, PC-4.2): never the administrator role
Every failure answers as a wrong password does and counts toward the sign-in limit; why is logged for the owner.
"""

from __future__ import annotations

import logging
import re
import secrets
from pathlib import Path
from typing import Any

from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage
from engine.security.auth import ldap_client

logger = logging.getLogger(__name__)
SECTION = "ldap"
SECRET_FILE = "ldap_bind_password"
NAME = re.compile(r"[^A-Za-z0-9_.-]+")
ATTRIBUTES = ["mail", "displayName", "cn", "uid", "sAMAccountName", "memberOf"]
GROUPS = "#groups"                     # the group search's DNs among the entry's attributes (not an attribute name)
MAX_GROUPS = 500


class LdapRefused(Exception):
    """The directory did not accept this sign-in (shown as a wrong password; the reason is logged)."""


def options(settings: Any) -> dict:
    from engine.core.settings import integration_options

    return integration_options(settings, SECTION)


def enabled(settings: Any) -> bool:
    found = options(settings)
    return found.get("enabled") is True and bool(found.get("url")) and bool(found.get("base_dn"))


def _bind_password(settings: Any) -> str:
    from engine.integrations.channels.common import SecretStore

    variable = str(options(settings).get("password_env_var") or "CARLEGID_LDAP_BIND_PASSWORD")
    return SecretStore(Path(settings.paths.data_dir) / "secrets", SECRET_FILE, variable).token()


def directory_entry(settings: Any, username: str, password: str) -> tuple[str, dict[str, list[str]]]:
    """(the DN, its attributes) when the directory accepts `password` for `username`; LdapRefused otherwise."""
    found = options(settings)
    if not password:
        raise LdapRefused("an empty password (it would be an anonymous bind)")
    template = str(found.get("user_filter") or "(uid={username})")
    if "{username}" not in template:
        raise LdapRefused("integrations.ldap.user_filter has no {username}")
    try:
        connection = ldap_client.connect(str(found["url"]), float(found.get("timeout_s") or 10),
                                         bool(found.get("start_tls")), str(found.get("ca_file") or ""))
    except ldap_client.LdapError as exc:
        raise LdapRefused(str(exc)) from None
    try:
        bind_dn = str(found.get("bind_dn") or "")
        if bind_dn:
            code, text = connection.bind(bind_dn, _bind_password(settings))
            if code != 0:
                raise LdapRefused(f"the directory refused CarlEgid's service account ({code}: {text})")
        entries = connection.search(str(found["base_dn"]), template.replace("{username}",
                                    ldap_client.escape(username)), ATTRIBUTES)
        if len(entries) != 1:
            raise LdapRefused(f"{len(entries)} directory entries for this name (exactly one is needed)")
        dn, attributes = entries[0]
        code, _ = connection.bind(dn, password)
        if code != 0:
            raise LdapRefused("the directory refused the password")
        if str(found.get("group_base_dn") or "").strip():
            _search_groups(settings, connection, username, dn, attributes)
        return dn, attributes
    except (ldap_client.LdapError, OSError, ValueError) as exc:
        raise LdapRefused(f"the directory could not be read: {exc}") from None
    finally:
        connection.close()


def _search_groups(settings: Any, connection: Any, username: str, dn: str, attributes: dict[str, list[str]]) -> None:
    """PC-4.2: the groups that list this entry (group_base_dn, group_filter with {dn} / {username} escaped), searched
    as CarlEgid's service account; a search that fails leaves the groups unknown (nothing changes), never the
    sign-in refused."""
    found = options(settings)
    template = str(found.get("group_filter") or "(member={dn})")
    text = template.replace("{dn}", ldap_client.escape(dn)).replace("{username}", ldap_client.escape(username))
    try:
        bind_dn = str(found.get("bind_dn") or "")
        if bind_dn:
            code, message = connection.bind(bind_dn, _bind_password(settings))
            if code != 0:
                raise ldap_client.LdapError(f"the service account was refused ({code}: {message})")
        entries = connection.search(str(found["group_base_dn"]), text, ["cn"], size_limit=MAX_GROUPS)
    except (ldap_client.LdapError, OSError, ValueError) as exc:
        logger.info("Directory groups of %s not read: %s", dn, exc)
        return
    attributes[GROUPS] = [entry_dn for entry_dn, _ in entries]


def group_values(attributes: dict[str, list[str]]) -> list[str] | None:
    """The DNs of the entry's groups: memberOf and the group search together; None when neither was read."""
    if GROUPS not in attributes and "memberof" not in attributes:
        return None
    return list(dict.fromkeys([*attributes.get("memberof", []), *attributes.get(GROUPS, [])]))[:MAX_GROUPS]


def account(services: ConversationStorage, settings: Any, username: str, dn: str,
            attributes: dict[str, list[str]]) -> dict:
    """The CarlEgid account of a directory entry; LdapRefused when there is none to use."""
    rows = services.database.query("SELECT id FROM scim_links WHERE kind = 'ldap' AND external_id = ?", (dn.lower(),))
    user = services.users.get(rows[0]["id"]) if rows else None
    if user is not None:
        if user.get("role") == "admin" or user.get("disabled"):
            raise LdapRefused("the linked account is an administrator's or disabled")
        return user
    if options(settings).get("create_accounts") is not True:
        raise LdapRefused("no CarlEgid account is linked to this directory entry (create_accounts off)")
    base = NAME.sub("", username.split("@", 1)[0])[:32]
    base = base if len(base) >= 3 else f"user{base}"
    name, number = base, 1
    while services.database.query("SELECT 1 FROM users WHERE username = ?", (name,)):
        number += 1
        name = f"{base[:28]}{number}"
    first = lambda key: (attributes.get(key.lower()) or [""])[0]           # noqa: E731
    created = services.users.register(name, secrets.token_urlsafe(32), (first("displayName") or first("cn") or name)[:60])
    with services.database.transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO scim_links (kind, id, external_id, email, updated_at) VALUES "
                     "('ldap', ?, ?, ?, ?)", (created["id"], dn.lower(), first("mail").lower() or None, utc_now_iso()))
    return created


def sign_in(services: ConversationStorage, settings: Any, username: str, password: str, code: str | None) -> dict:
    """The account the directory vouches for (the two-step code checked); LdapRefused with the reason."""
    dn, attributes = directory_entry(settings, username, password)
    user = account(services, settings, username, dn, attributes)
    services.users.second_step(user["id"], code)              # TotpRequired / AuthError as a local sign-in
    from engine.security.auth import sso_groups                # PC-4.2: the mapped groups kept in step

    sso_groups.sync(services, user["id"], group_values(attributes), options(settings), SECTION)
    return user


__all__ = ["LdapRefused", "account", "directory_entry", "enabled", "group_values", "options", "sign_in"]
