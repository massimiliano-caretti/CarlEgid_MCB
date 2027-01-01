"""
PC-4.2: the owner's settings of the company sign-in (Settings > Users and network > Company sign-in): OpenID Connect
(integrations.oidc, oidc.py) and the LDAP directory (integrations.ldap, ldap_auth.py), with their group maps
(sso_groups.py).

    view(settings, database)              every value the page shows; a secret only as where it is ("env", "file" or
                                          None) and the variable's name, never its value
    clean(section, values)                the values checked (SsoProblem names the field in plain words)
    save(settings, section, values, secret, path, backup_dir)
                                          the changed keys written into config/settings.local.yaml as text
                                          (local_edit.py: a backup first, every other line kept) and applied at once;
                                          `secret` (optional) goes to data/secrets/<file> (sealed at rest with the
                                          owner's switch), never into a settings file
    check_oidc(settings, values) / check_ldap(settings, values)
                                          "Test connection" on the values in the form (unsaved ones too): the provider's
                                          discovery document and its keys through the SSRF guard (oidc._get); the
                                          directory's connection and the service account's bind. Each step: ok and a
                                          plain detail, never a secret.
The administrator role is never part of these settings: a sign-in never gives it nor takes it away.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

OIDC_KEYS = ("enabled", "label", "issuer", "client_id", "secret_env_var", "scopes", "create_accounts",
             "allowed_domains", "groups_claim", "group_map", "group_map_all")
LDAP_KEYS = ("enabled", "url", "start_tls", "ca_file", "bind_dn", "password_env_var", "base_dn", "user_filter",
             "create_accounts", "timeout_s", "group_base_dn", "group_filter", "group_map", "group_map_all")
KEYS = {"oidc": OIDC_KEYS, "ldap": LDAP_KEYS}
SECRETS = {"oidc": ("oidc_client_secret", "secret_env_var", "CARLEGID_OIDC_CLIENT_SECRET"),
           "ldap": ("ldap_bind_password", "password_env_var", "CARLEGID_LDAP_BIND_PASSWORD")}
ENV = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
DOMAIN = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")
CLAIM = re.compile(r"^[\w.:/#-]{0,200}$")
SCOPES = re.compile(r"^[\w:./ -]{1,300}$")
TEXT = re.compile(r"^[^\x00-\x1f]*$")
MAX_MAP = 500
BOOLEANS = ("enabled", "create_accounts", "group_map_all", "start_tls")


class SsoProblem(ValueError):
    """A value the page cannot save (shown to the owner)."""


def _options(settings: Any, section: str) -> dict[str, Any]:
    from engine.core.settings import integration_options

    return integration_options(settings, section)


def _store(settings: Any, section: str, env_var: str | None = None):
    from engine.integrations.channels.common import SecretStore

    file_name, key, default = SECRETS[section]
    variable = env_var if env_var is not None else str(_options(settings, section).get(key) or default)
    return SecretStore(Path(settings.paths.data_dir) / "secrets", file_name, variable or default)


def view(settings: Any, database: Any) -> dict[str, Any]:
    from engine.security.auth import ldap_auth, oidc

    shown = {}
    for section, ready in (("oidc", oidc.enabled), ("ldap", ldap_auth.enabled)):
        found = _options(settings, section)
        values = {key: found.get(key) for key in KEYS[section]}
        group_map = found.get("group_map")
        values["group_map"] = {str(k): str(v) for k, v in group_map.items()} if isinstance(group_map, dict) else {}
        if section == "oidc":
            values["allowed_domains"] = [str(item) for item in found.get("allowed_domains") or []]
        shown[section] = {**values, "ready": ready(settings), "secret": _store(settings, section).source()}
    groups = [row["name"] for row in database.query("SELECT name FROM user_groups ORDER BY name COLLATE NOCASE")]
    scim = [row["name"] for row in database.query(
        "SELECT g.name FROM user_groups g JOIN scim_links l ON l.kind = 'group' AND l.id = g.id ORDER BY g.name")]
    return {**shown, "groups": groups, "scim_groups": scim}


# ------------------------------------------------------------------------------------------------- checks

def _text(values: dict, key: str, limit: int = 500) -> str:
    value = str(values.get(key) or "").strip()
    if len(value) > limit or not TEXT.match(value):
        raise SsoProblem(f"{key}: at most {limit} characters on one line")
    return value


def _group_map(raw: Any) -> dict[str, str]:
    from engine.security.auth.user_groups import NAME

    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_MAP:
        raise SsoProblem(f"group_map: at most {MAX_MAP} rows of a provider's value and a CarlEgid group")
    clean = {}
    for key, name in raw.items():
        key, name = str(key).strip(), str(name or "").strip()
        if not key or len(key) > 500 or not TEXT.match(key):
            raise SsoProblem("group_map: every row needs the provider's value (at most 500 characters)")
        if not NAME.match(name):
            raise SsoProblem(f"group_map: {name[:60]!r} is not a group name (letters, digits, spaces, . ' - _)")
        clean[key] = name
    return clean


def _filter(values: dict, key: str, placeholders: tuple[str, ...], default: str) -> str:
    from engine.security.auth.ldap_client import compile_filter

    text = _text(values, key) or default
    if not any(mark in text for mark in placeholders):
        raise SsoProblem(f"{key}: needs {' or '.join(placeholders)}")
    sample = text
    for mark in placeholders:
        sample = sample.replace(mark, "x")
    try:
        compile_filter(sample)
    except ValueError as exc:
        raise SsoProblem(f"{key}: {exc}") from None
    return text


def _ldap_url(url: str, start_tls: bool) -> None:
    from urllib.parse import urlsplit

    from engine.security.auth.ldap_client import LOCAL

    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise SsoProblem("url: ldaps://host[:port] or ldap://host[:port]") from None
    if parts.scheme not in ("ldap", "ldaps") or not host:
        raise SsoProblem("url: ldaps://host[:port] or ldap://host[:port]")
    if parts.scheme == "ldap" and not start_tls and host not in LOCAL:
        raise SsoProblem("url: a plain ldap:// address would send passwords in clear: use ldaps:// or StartTLS")


def clean(section: str, values: dict[str, Any]) -> dict[str, Any]:
    """The values of one section checked and normalised (only the keys given)."""
    if section not in KEYS:
        raise SsoProblem("unknown section")
    unknown = sorted(set(values) - set(KEYS[section]))
    if unknown:
        raise SsoProblem(f"unknown setting: {unknown[0]}")
    out: dict[str, Any] = {}
    for key in values:
        if key in BOOLEANS:
            out[key] = values[key] is True
        elif key == "group_map":
            out[key] = _group_map(values[key])
        elif key == "allowed_domains":
            domains = [str(item).strip().lower().lstrip("@") for item in values[key] or [] if str(item).strip()]
            bad = [item for item in domains if not DOMAIN.match(item)]
            if bad or len(domains) > 100:
                raise SsoProblem(f"allowed_domains: {bad[0][:60] if bad else 'at most 100'} is not a domain")
            out[key] = list(dict.fromkeys(domains))
        elif key in ("secret_env_var", "password_env_var"):
            name = _text(values, key, 100)
            if name and not ENV.match(name):
                raise SsoProblem(f"{key}: the NAME of an environment variable (letters, digits, _), never the secret")
            out[key] = name
        elif key == "timeout_s":
            try:
                out[key] = max(1, min(60, int(float(values[key]))))
            except (TypeError, ValueError):
                raise SsoProblem("timeout_s: a number of seconds") from None
        elif key == "user_filter":
            out[key] = _filter(values, key, ("{username}",), "(uid={username})")
        elif key == "group_filter":
            out[key] = _filter(values, key, ("{dn}", "{username}"), "(member={dn})")
        elif key == "scopes":
            scopes = " ".join(_text(values, key, 300).split()) or "openid email profile"
            if not SCOPES.match(scopes) or "openid" not in scopes.split():
                raise SsoProblem("scopes: separated by spaces, with openid among them")
            out[key] = scopes
        elif key == "groups_claim":
            claim = _text(values, key, 200)
            if not CLAIM.match(claim):
                raise SsoProblem("groups_claim: a claim's name (a nested one with dots: realm_access.roles)")
            out[key] = claim
        else:
            out[key] = _text(values, key, 100 if key == "label" else 500)
    if out.get("issuer") and not out["issuer"].startswith(("https://", "http://")):
        raise SsoProblem("issuer: the provider's address, https://...")
    if out.get("url"):
        _ldap_url(out["url"], bool(out.get("start_tls")))
    return out


def _check_ready(section: str, merged: dict[str, Any]) -> None:
    if merged.get("enabled") is not True:
        return
    needed = ("issuer", "client_id") if section == "oidc" else ("url", "base_dn")
    missing = [key for key in needed if not str(merged.get(key) or "").strip()]
    if missing:
        raise SsoProblem(f"to turn it on, fill in {' and '.join(missing)}")
    if section == "ldap":
        _ldap_url(str(merged["url"]), merged.get("start_tls") is True)


def save(settings: Any, section: str, values: dict[str, Any], secret: str, path: Path, backup_dir: Path) -> list[str]:
    """Writes the changed keys (and the secret, when given); returns the names of the keys changed."""
    from engine.core.settings.local_edit import write_local_values

    wanted = clean(section, values)
    current = _options(settings, section)
    merged = {**current, **wanted}
    _check_ready(section, merged)
    changed = {key: value for key, value in wanted.items() if current.get(key) != value}
    if changed:
        write_local_values([(("integrations", section, key), value) for key, value in changed.items()], path,
                           backup_dir, f"sso-{section}")
        live = settings.integrations.get(section)
        if not isinstance(live, dict):
            live = settings.integrations[section] = {}
        live.update(changed)
    if secret.strip():
        try:
            _store(settings, section).save(secret)
        except (OSError, ValueError) as exc:
            raise SsoProblem(f"the secret could not be kept: {type(exc).__name__}") from None
    return sorted(changed) + (["secret"] if secret.strip() else [])


# ------------------------------------------------------------------------------------------------- test connection

def _step(steps: list, name: str, ok: bool, detail: str) -> bool:
    steps.append({"step": name, "ok": ok, "detail": detail[:300]})
    return ok


async def check_oidc(settings: Any, values: dict[str, Any]) -> dict[str, Any]:
    from engine.security.auth import oidc

    found = {**_options(settings, "oidc"), **clean("oidc", values)}
    steps: list[dict] = []
    issuer = str(found.get("issuer") or "").rstrip("/")
    if not issuer:
        _step(steps, "discovery", False, "no issuer yet")
        return {"ok": False, "steps": steps}
    try:
        meta = await oidc._get(issuer + "/.well-known/openid-configuration")
        if not isinstance(meta, dict) or str(meta.get("issuer") or "").rstrip("/") != issuer:
            raise oidc.OidcProblem("the discovery document names another issuer")
        missing = [key for key in ("authorization_endpoint", "token_endpoint", "jwks_uri") if not meta.get(key)]
        if missing:
            raise oidc.OidcProblem(f"the discovery document has no {missing[0]}")
    except oidc.OidcProblem as exc:
        _step(steps, "discovery", False, str(exc))
        return {"ok": False, "steps": steps}
    _step(steps, "discovery", True, f"issuer {issuer}")
    try:
        keys = await oidc._get(str(meta["jwks_uri"]))
        count = len([key for key in (keys.get("keys") or []) if isinstance(key, dict)]) if isinstance(keys, dict) else 0
        keys_ok = _step(steps, "keys", count > 0, f"signing keys published: {count}")
    except oidc.OidcProblem as exc:
        keys_ok = _step(steps, "keys", False, str(exc))
    source = _store(settings, "oidc", str(found.get("secret_env_var") or "")).source()
    _step(steps, "secret", True, {"env": "in the environment variable", "file": "in the secret file"}.get(
        str(source), "none: a public client (PKCE only)"))
    claim = str(found.get("groups_claim") or "")
    listed = meta.get("claims_supported")
    if claim and isinstance(listed, list):
        _step(steps, "groups_claim", True, f"{claim}: " + ("listed by the provider" if claim.split(".")[0] in listed
                                                           else "not listed: the provider may need a mapper or scope"))
    return {"ok": keys_ok, "steps": steps}


def check_ldap(settings: Any, values: dict[str, Any]) -> dict[str, Any]:
    from engine.security.auth import ldap_client

    found = {**_options(settings, "ldap"), **clean("ldap", values)}
    steps: list[dict] = []
    url = str(found.get("url") or "")
    if not url:
        _step(steps, "connect", False, "no address yet")
        return {"ok": False, "steps": steps}
    try:
        _ldap_url(url, found.get("start_tls") is True)
        connection = ldap_client.connect(url, float(found.get("timeout_s") or 10), found.get("start_tls") is True,
                                         str(found.get("ca_file") or ""))
    except (SsoProblem, ldap_client.LdapError) as exc:
        _step(steps, "connect", False, str(exc))
        return {"ok": False, "steps": steps}
    _step(steps, "connect", True, url.split("://", 1)[0] + "://" + url.split("://", 1)[-1].split("/", 1)[0])
    ok = False
    try:
        bind_dn = str(found.get("bind_dn") or "")
        if bind_dn:
            password = _store(settings, "ldap", str(found.get("password_env_var") or "")).token()
            code, text = connection.bind(bind_dn, password) if password else (49, "no password set for it")
            ok = _step(steps, "bind", code == 0, "the service account is accepted" if code == 0
                       else f"refused ({code}: {text[:120]})")
        else:
            ok = _step(steps, "bind", True, "no service account: anonymous searches")
        for name, base in (("base", found.get("base_dn")), ("groups", found.get("group_base_dn"))):
            if ok and str(base or "").strip():
                entries = connection.search(str(base), "(objectClass=*)", ["cn"], size_limit=1)
                ok = _step(steps, name, bool(entries), f"{base}: " + ("readable" if entries else "nothing found"))
    except (ldap_client.LdapError, OSError, ValueError) as exc:
        ok = _step(steps, "search", False, f"the directory could not be read: {exc}")
    finally:
        connection.close()
    return {"ok": ok, "steps": steps}


__all__ = ["KEYS", "SsoProblem", "check_ldap", "check_oidc", "clean", "save", "view"]
