"""
PC-4.2: the identity provider's groups become CarlEgid's groups of accounts (FEAT-19, user_groups.py) at every sign-in
with OpenID Connect (the ID token's groups claim, oidc.py) or with the company directory (LDAP memberOf and / or a
group search, ldap_auth.py). Off until the owner writes a map: integrations.oidc.group_map / integrations.ldap.group_map
{provider's value: CarlEgid group name}.

The rules, the same for both:
  - only the MAPPED groups are kept in step: the account is added to the mapped groups its claim names and taken out
    of the mapped groups it no longer names; a value not in the map is ignored; a group no map names is never touched
    (the owner's own groups stay as the owner set them);
  - group_map_all (off by default): a value not in the map also means the CarlEgid group of that very name (created
    when missing); such a group is marked (scim_links kind "sso_group", the provider "oidc" / "ldap") and from then on
    its membership follows the claim too;
  - a group the SCIM provisioning keeps (scim_links kind "group", scim.py) is left to SCIM: never added to, never taken
    out of here (the two would fight);
  - an administrator's account is never touched, and the administrator role is NEVER given or taken by a sign-in:
    CarlEgid's "roles" for SSO are its groups and what each group may use (Settings > Users and network > Groups);
  - a sign-in that carries NO groups claim at all (the provider was not asked for it, the attribute is not readable)
    changes nothing: with groups, a missing list would otherwise take limits away. An empty list is a real answer.
A mapped group that does not exist yet is created empty (a group that lists nothing limits nothing).

    claim_values(claims, name)                       the claim's values (a dotted path for nested claims), None absent
    sync(services, user_id, values, options, source) {added, removed, skipped}: the group names changed or left alone
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)
MARK = "sso_group"
MAX_VALUES = 500
MAX_MAP = 500


def claim_values(claims: dict[str, Any], name: str) -> list[str] | None:
    """The values of a claim: the whole name first ("https://acme.org/groups"), else a dotted path
    ("realm_access.roles"); a string is one value. None when the token does not carry it."""
    name = str(name or "").strip()
    if not name:
        return None
    found: Any = claims.get(name) if name in claims else None
    if found is None and name not in claims and "." in name:
        found = claims
        for part in name.split("."):
            found = found.get(part) if isinstance(found, dict) else None
    if found is None:
        return None
    if isinstance(found, str):
        found = [found]
    if not isinstance(found, (list, tuple)):
        return None
    return [str(value) for value in found[:MAX_VALUES] if isinstance(value, (str, int)) and str(value).strip()]


def _cn(dn: str) -> str:
    """The first RDN's value of a DN ("cn=Developers,ou=groups,..." -> "Developers"); the text itself otherwise."""
    first = dn.split(",", 1)[0]
    return first.split("=", 1)[1].strip() if "=" in first else dn.strip()


def _wanted(values: list[str], group_map: dict, map_all: bool, directory: bool) -> tuple[set[str], set[str]]:
    """(the names the map gives these values, the names group_map_all gives the unmapped ones)."""
    from engine.security.auth.user_groups import NAME

    if directory:                                      # a DN matches case-insensitively, whole or by its first RDN
        lookup = {str(key).strip().lower(): str(name) for key, name in group_map.items()}
        keys = lambda value: (value.strip().lower(), _cn(value).lower())        # noqa: E731
    else:
        lookup = {str(key): str(name) for key, name in group_map.items()}
        keys = lambda value: (value,)                                           # noqa: E731
    mapped, unmapped = set(), set()
    for value in values:
        hit = next((lookup[key] for key in keys(value) if key in lookup), None)
        if hit is not None:
            mapped.add(hit.strip())
        elif map_all:
            name = _cn(value) if directory else value.strip()
            if NAME.match(name):
                unmapped.add(name)
    return {name for name in mapped if NAME.match(name)}, unmapped


def sync(services: ConversationStorage, user_id: str, values: list[str] | None, options: dict[str, Any],
         source: str) -> dict[str, list[str]]:
    """Keeps the account's membership of the mapped groups in step with `values` (see the module's rules)."""
    from engine.security.auth import user_groups

    result: dict[str, list[str]] = {"added": [], "removed": [], "skipped": []}
    group_map = options.get("group_map") if isinstance(options.get("group_map"), dict) else {}
    map_all = options.get("group_map_all") is True
    if values is None or not (group_map or map_all):
        return result
    user = services.users.get(user_id)
    if user is None or user.get("role") == "admin":
        return result                                    # the owner's own groups are the owner's choice
    group_map = dict(list(group_map.items())[:MAX_MAP])
    mapped, unmapped = _wanted(values, group_map, map_all, source == "ldap")
    database = services.database
    groups = {row["name"].lower(): dict(row) for row in database.query("SELECT id, name FROM user_groups")}
    marks = {row["id"]: row["external_id"] for row in database.query(
        "SELECT id, external_id FROM scim_links WHERE kind = ?", (MARK,))}
    scim = {row["id"] for row in database.query("SELECT id FROM scim_links WHERE kind = 'group'")}
    for name in sorted(mapped | unmapped):
        if name.lower() in groups:
            continue
        try:
            made = user_groups.create(services, name)
        except user_groups.GroupProblem as exc:
            logger.warning("SSO groups: the group %r cannot be created (%s)", name, exc)
            result["skipped"].append(name)
            continue
        groups[name.lower()] = {"id": made["id"], "name": made["name"]}
    if unmapped:
        with database.transaction() as conn:
            for name in unmapped:
                group = groups.get(name.lower())
                if group and group["id"] not in scim and marks.get(group["id"]) != source:
                    conn.execute("INSERT OR REPLACE INTO scim_links (kind, id, external_id, email, updated_at) "
                                 "VALUES (?, ?, ?, NULL, ?)", (MARK, group["id"], source, utc_now_iso()))
                    marks[group["id"]] = source
    managed = {str(name).strip().lower() for name in group_map.values()}
    managed |= {name for name, group in groups.items() if marks.get(group["id"]) == source and group["id"] not in scim}
    wanted = {name.lower() for name in mapped | unmapped}
    current = {row["group_id"] for row in database.query("SELECT group_id FROM user_group_members WHERE user_id = ?",
                                                          (user_id,))}
    add, remove = [], []
    for name in sorted(managed | wanted):
        group = groups.get(name)
        if group is None:
            continue
        if group["id"] in scim:
            result["skipped"].append(group["name"])
        elif name in wanted and group["id"] not in current:
            add.append(group["id"])
            result["added"].append(group["name"])
        elif name not in wanted and group["id"] in current:
            remove.append(group["id"])
            result["removed"].append(group["name"])
    user_groups.change_membership(services, user_id, add, remove)
    if add or remove:
        logger.info("SSO groups (%s) of %s: +%s -%s", source, user_id, result["added"], result["removed"])
    return result


__all__ = ["MARK", "claim_values", "sync"]
