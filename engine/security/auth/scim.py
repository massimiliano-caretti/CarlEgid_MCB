"""
FEAT-20: SCIM 2.0 provisioning (RFC 7643 / 7644): the company's identity provider (Microsoft Entra, Okta, Authentik,
Keycloak with its SCIM plugin...) creates, updates and deactivates CarlEgid accounts and keeps the groups of FEAT-19
in step, by itself. Off by default (integrations.scim.enabled); the provider authenticates with a bearer token kept
in a variable or data/secrets/scim_token, never in settings.yaml.

  Users    an ordinary account per user (userName made a valid CarlEgid name, displayName, the primary e-mail and
           externalId kept beside it); active false DISABLES the account (no sign-in, every session ended) and
           DELETE disables it too: nothing of the person's is ever deleted by the provider (the owner deletes an
           account by hand). An administrator account is never created, changed or disabled through SCIM
  Groups   the owner's groups of accounts (engine/security/auth/user_groups.py): their names and members; what a
           group may use stays the owner's choice in Settings
  sign-in  with OIDC on, a verified e-mail of the same provider signs in to the account SCIM provisioned for that
           e-mail (oidc.account): the provider that creates the account is the one that vouches for it

Filters: `attribute eq "value"` on userName, externalId, emails.value (users) and displayName, externalId (groups),
what the providers send; the rest of the filter grammar answers 400 invalidFilter.
"""

from __future__ import annotations

import hmac
import re
import secrets
from pathlib import Path
from typing import Any

from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

SECTION = "scim"
TOKEN_FILE = "scim_token"
USER, GROUP = "urn:ietf:params:scim:schemas:core:2.0:User", "urn:ietf:params:scim:schemas:core:2.0:Group"
LIST, PATCH = "urn:ietf:params:scim:api:messages:2.0:ListResponse", "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERROR = "urn:ietf:params:scim:api:messages:2.0:Error"
FILTER = re.compile(r'^\s*([A-Za-z.]+)\s+eq\s+"((?:[^"\\]|\\.)*)"\s*$')
NAME = re.compile(r"[^A-Za-z0-9_.-]+")
MAX_PAGE = 200


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str = ""):
        super().__init__(detail)
        self.status, self.detail, self.scim_type = status, detail, scim_type

    def body(self) -> dict:
        return {"schemas": [ERROR], "status": str(self.status), "detail": self.detail,
                **({"scimType": self.scim_type} if self.scim_type else {})}


def options(settings: Any) -> dict:
    from engine.core.settings import integration_options

    return integration_options(settings, SECTION)


def _store(settings: Any):
    """The token: the variable wins, else data/secrets/scim_token (sealed at rest when the owner's switch is on)."""
    from engine.integrations.channels.common import SecretStore

    return SecretStore(Path(settings.paths.data_dir) / "secrets", TOKEN_FILE,
                       str(options(settings).get("token_env_var") or "CARLEGID_SCIM_TOKEN"))


def token(settings: Any) -> str:
    return _store(settings).token()


def make_token(settings: Any) -> str:
    """A new token in data/secrets/scim_token (the old one stops working), shown to the owner once."""
    value = new_token()
    _store(settings).save(value)
    return value


def state(settings: Any) -> dict:
    store = _store(settings)
    return {"enabled": options(settings).get("enabled") is True, "token": store.source(), "env_var": store.env_var}


def authorized(settings: Any, header: str | None) -> bool:
    """On, a token of at least 32 characters configured, and the request's bearer token equal to it."""
    expected = token(settings)
    if options(settings).get("enabled") is not True or len(expected) < 32:
        return False
    given = str(header or "")
    given = given[7:].strip() if given.lower().startswith("bearer ") else ""
    return bool(given) and hmac.compare_digest(given.encode(), expected.encode())


def new_token() -> str:
    return secrets.token_urlsafe(32)


# ------------------------------------------------------------------------------------------------- resources

def _external(services: ConversationStorage, kind: str, resource_id: str) -> dict:
    rows = services.database.query("SELECT external_id, email FROM scim_links WHERE kind = ? AND id = ?",
                                   (kind, resource_id))
    return dict(rows[0]) if rows else {}


def _link(conn: Any, kind: str, resource_id: str, external_id: str | None, email: str | None) -> None:
    conn.execute("INSERT OR REPLACE INTO scim_links (kind, id, external_id, email, updated_at) VALUES (?, ?, ?, ?, ?)",
                 (kind, resource_id, external_id or None, (email or "").lower() or None, utc_now_iso()))


def _primary_email(body: dict) -> str:
    emails = [item for item in body.get("emails") or [] if isinstance(item, dict) and item.get("value")]
    chosen = next((item for item in emails if item.get("primary")), emails[0] if emails else None)
    return str(chosen["value"]).strip() if chosen else ""


def user_resource(services: ConversationStorage, user: dict, base: str) -> dict:
    linked = _external(services, "user", user["id"])
    resource = {"schemas": [USER], "id": user["id"], "userName": user["username"],
                "displayName": user.get("display_name") or user["username"], "active": not user.get("disabled"),
                "meta": {"resourceType": "User", "created": user.get("created_at"),
                         "location": f"{base}/Users/{user['id']}"}}
    if linked.get("external_id"):
        resource["externalId"] = linked["external_id"]
    if linked.get("email"):
        resource["emails"] = [{"value": linked["email"], "primary": True}]
    return resource


def _user(services: ConversationStorage, user_id: str) -> dict:
    user = services.users.get(user_id)
    if user is None:
        raise ScimError(404, f"User {user_id} not found")
    return user


def _managed(user: dict) -> None:
    if user.get("role") == "admin":
        raise ScimError(403, "an administrator account is not managed through SCIM")


def _username(services: ConversationStorage, wanted: str) -> str:
    """A valid CarlEgid user name from the provider's userName (an e-mail: its local part), unique."""
    base = NAME.sub("", wanted.split("@", 1)[0])[:32]
    base = base if len(base) >= 3 else f"user{base}"
    name, number = base[:32], 1
    while services.database.query("SELECT 1 FROM users WHERE username = ?", (name,)):
        number += 1
        name = f"{base[:28]}{number}"
    return name


def _filtered(rows: list[dict], expression: str | None, fields: dict) -> list[dict]:
    if not expression:
        return rows
    found = FILTER.match(expression)
    if not found or found.group(1) not in fields:
        raise ScimError(400, f"unsupported filter: {expression[:80]}", "invalidFilter")
    attribute, value = found.group(1), found.group(2).replace('\\"', '"')
    pick = fields[attribute]
    return [row for row in rows if str(pick(row) or "").lower() == value.lower()]


def _page(resources: list[dict], start: int, count: int | None) -> dict:
    start = max(1, int(start or 1))
    count = MAX_PAGE if count is None else max(0, min(MAX_PAGE, int(count)))
    shown = resources[start - 1:start - 1 + count]
    return {"schemas": [LIST], "totalResults": len(resources), "startIndex": start, "itemsPerPage": len(shown),
            "Resources": shown}


def list_users(services: ConversationStorage, base: str, expression: str | None = None, start: int = 1, count: int | None = None):
    users = [user for user in services.users.list_users() if user.get("role") != "admin"]
    resources = [user_resource(services, user, base) for user in users]
    resources = _filtered(resources, expression, {
        "userName": lambda r: r["userName"], "externalId": lambda r: r.get("externalId"),
        "emails.value": lambda r: (r.get("emails") or [{}])[0].get("value"),
        "displayName": lambda r: r.get("displayName")})
    return _page(resources, start, count)


def create_user(services: ConversationStorage, body: dict, base: str) -> dict:
    wanted = str(body.get("userName") or "").strip()
    if not wanted:
        raise ScimError(400, "userName is required", "invalidValue")
    external = str(body.get("externalId") or "") or None
    clash = services.database.query("SELECT id FROM scim_links WHERE kind = 'user' AND external_id = ?",
                                    (external,)) if external else []
    if clash:
        raise ScimError(409, "a user with this externalId exists", "uniqueness")
    email = _primary_email(body) or (wanted if "@" in wanted else "")
    if email and services.database.query("SELECT id FROM scim_links WHERE kind = 'user' AND email = ?",
                                         (email.lower(),)):
        raise ScimError(409, "a user with this e-mail exists", "uniqueness")
    name = _username(services, wanted)
    display = str(body.get("displayName") or " ".join(
        str((body.get("name") or {}).get(part) or "") for part in ("givenName", "familyName")).strip() or name)[:60]
    user = services.users.register(name, secrets.token_urlsafe(32), display)   # signs in through the provider
    with services.database.transaction() as conn:
        _link(conn, "user", user["id"], external, email)
        if body.get("active") is False:
            _set_active(conn, user["id"], False)
    return user_resource(services, _user(services, user["id"]), base)


def _set_active(conn: Any, user_id: str, active: bool) -> None:
    conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (0 if active else 1, user_id))
    if not active:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def _apply_user(services: ConversationStorage, user: dict, values: dict) -> None:
    with services.database.transaction() as conn:
        if "displayName" in values and str(values["displayName"] or "").strip():
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?",
                         (str(values["displayName"]).strip()[:60], user["id"]))
        if "active" in values:
            _set_active(conn, user["id"], values["active"] not in (False, "false", "False"))
        linked = _external(services, "user", user["id"])
        external = values.get("externalId", linked.get("external_id"))
        email = _primary_email(values) if "emails" in values else linked.get("email")
        _link(conn, "user", user["id"], external, email)


def replace_user(services: ConversationStorage, user_id: str, body: dict, base: str) -> dict:
    user = _user(services, user_id)
    _managed(user)
    _apply_user(services, user, {"active": body.get("active", True), **{key: body[key] for key in
                                 ("displayName", "externalId", "emails") if key in body}})
    return user_resource(services, _user(services, user_id), base)


def _operations(body: dict) -> list[dict]:
    if PATCH not in (body.get("schemas") or [PATCH]):
        raise ScimError(400, "a PatchOp request", "invalidSyntax")
    operations = body.get("Operations") or body.get("operations") or []
    if not isinstance(operations, list) or not operations:
        raise ScimError(400, "Operations is required", "invalidSyntax")
    return operations


def patch_user(services: ConversationStorage, user_id: str, body: dict, base: str) -> dict:
    user = _user(services, user_id)
    _managed(user)
    values: dict = {}
    for operation in _operations(body):
        op = str(operation.get("op") or "").lower()
        if op not in ("replace", "add"):
            continue                                       # remove of an attribute CarlEgid does not keep: nothing
        path, value = operation.get("path"), operation.get("value")
        if path:
            values[str(path)] = value
        elif isinstance(value, dict):
            values.update(value)
    if "emails[type eq \"work\"].value" in values:
        values["emails"] = [{"value": values.pop("emails[type eq \"work\"].value"), "primary": True}]
    _apply_user(services, user, values)
    return user_resource(services, _user(services, user_id), base)


def delete_user(services: ConversationStorage, user_id: str) -> None:
    """Disabled, never deleted (the person's chats and memory stay; the owner deletes an account by hand)."""
    user = _user(services, user_id)
    _managed(user)
    with services.database.transaction() as conn:
        _set_active(conn, user_id, False)


def user_for_email(services: ConversationStorage, email: str) -> dict | None:
    """The account SCIM provisioned for this e-mail (the OIDC sign-in of the same provider), None otherwise."""
    rows = services.database.query("SELECT id FROM scim_links WHERE kind = 'user' AND email = ?",
                                   (str(email or "").lower(),))
    return services.users.get(rows[0]["id"]) if rows else None


# ------------------------------------------------------------------------------------------------- groups

def group_resource(services: ConversationStorage, group: dict, base: str) -> dict:
    linked = _external(services, "group", group["id"])
    resource = {"schemas": [GROUP], "id": group["id"], "displayName": group["name"],
                "members": [{"value": member, "$ref": f"{base}/Users/{member}"} for member in group["members"]],
                "meta": {"resourceType": "Group", "created": group.get("created_at"),
                         "location": f"{base}/Groups/{group['id']}"}}
    if linked.get("external_id"):
        resource["externalId"] = linked["external_id"]
    return resource


def _groups(services: ConversationStorage) -> list[dict]:
    from engine.security.auth import user_groups

    return user_groups.listing(services)


def _group(services: ConversationStorage, group_id: str) -> dict:
    found = next((group for group in _groups(services) if group["id"] == group_id), None)
    if found is None:
        raise ScimError(404, f"Group {group_id} not found")
    return found


def list_groups(services: ConversationStorage, base: str, expression: str | None = None, start: int = 1, count: int | None = None):
    resources = [group_resource(services, group, base) for group in _groups(services)]
    resources = _filtered(resources, expression, {"displayName": lambda r: r["displayName"],
                                                  "externalId": lambda r: r.get("externalId")})
    return _page(resources, start, count)


def _member_ids(services: ConversationStorage, members: Any) -> list[str]:
    ids = [str(item.get("value")) for item in members or [] if isinstance(item, dict) and item.get("value")]
    return [user_id for user_id in ids if (services.users.get(user_id) or {}).get("role") not in (None, "admin")]


def create_group(services: ConversationStorage, body: dict, base: str) -> dict:
    from engine.security.auth import user_groups

    try:
        group = user_groups.create(services, str(body.get("displayName") or ""))
        if body.get("members"):
            group = user_groups.update(services, group["id"], members=_member_ids(services, body["members"]))
    except user_groups.GroupProblem as exc:
        raise ScimError(409 if "exists" in str(exc) else 400, str(exc), "uniqueness" if "exists" in str(exc) else "")
    with services.database.transaction() as conn:
        _link(conn, "group", group["id"], str(body.get("externalId") or "") or None, None)
    return group_resource(services, _group(services, group["id"]), base)


def _owner_members(group: dict, services: ConversationStorage) -> list[str]:
    """The administrators the owner put in the group: SCIM never takes them out."""
    return [member for member in group["members"] if (services.users.get(member) or {}).get("role") == "admin"]


def replace_group(services: ConversationStorage, group_id: str, body: dict, base: str) -> dict:
    from engine.security.auth import user_groups

    group = _group(services, group_id)
    members = _owner_members(group, services) + _member_ids(services, body.get("members"))
    try:
        user_groups.update(services, group_id, name=body.get("displayName") or None, members=members)
    except user_groups.GroupProblem as exc:
        raise ScimError(400, str(exc))
    return group_resource(services, _group(services, group_id), base)


def patch_group(services: ConversationStorage, group_id: str, body: dict, base: str) -> dict:
    from engine.security.auth import user_groups

    group = _group(services, group_id)
    members, name = list(group["members"]), None
    for operation in _operations(body):
        op, path, value = str(operation.get("op") or "").lower(), str(operation.get("path") or ""), operation.get("value")
        if path == "displayName" or (not path and isinstance(value, dict) and "displayName" in value):
            name = value if path else value["displayName"]
        given = value if isinstance(value, list) else (value.get("members") if isinstance(value, dict) else None)
        if path.startswith("members[value eq"):                        # remove members[value eq "id"]
            target = FILTER.match(path[len("members["):-1])
            given = [{"value": target.group(2)}] if target else []
        if path == "members" or given is not None:
            ids = _member_ids(services, given or [])
            if op == "add":
                members += [user_id for user_id in ids if user_id not in members]
            elif op == "remove":
                members = [member for member in members if member not in ids] if given else _owner_members(group, services)
            elif op == "replace":
                members = _owner_members(group, services) + ids
    try:
        user_groups.update(services, group_id, name=name, members=members)
    except user_groups.GroupProblem as exc:
        raise ScimError(400, str(exc))
    return group_resource(services, _group(services, group_id), base)


def delete_group(services: ConversationStorage, group_id: str) -> None:
    from engine.security.auth import user_groups

    _group(services, group_id)
    user_groups.delete(services, group_id)
    with services.database.transaction() as conn:
        conn.execute("DELETE FROM scim_links WHERE kind = 'group' AND id = ?", (group_id,))


# ------------------------------------------------------------------------------------------------- discovery

def service_provider_config(base: str) -> dict:
    return {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
            "patch": {"supported": True}, "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
            "filter": {"supported": True, "maxResults": MAX_PAGE}, "changePassword": {"supported": False},
            "sort": {"supported": False}, "etag": {"supported": False},
            "authenticationSchemes": [{"type": "oauthbearertoken", "name": "Bearer token", "primary": True,
                                       "description": "the token of integrations.scim (a variable or a secret file)"}],
            "meta": {"resourceType": "ServiceProviderConfig", "location": f"{base}/ServiceProviderConfig"}}


def resource_types(base: str) -> dict:
    types = [{"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": name, "name": name,
              "endpoint": f"/{name}s", "schema": schema, "meta": {"location": f"{base}/ResourceTypes/{name}",
                                                                   "resourceType": "ResourceType"}}
             for name, schema in (("User", USER), ("Group", GROUP))]
    return _page(types, 1, None)


__all__ = ["ScimError", "authorized", "create_group", "create_user", "delete_group", "delete_user", "list_groups",
           "list_users", "new_token", "patch_group", "patch_user", "replace_group", "replace_user", "resource_types",
           "service_provider_config", "user_for_email"]
