"""
FEAT-20: sign-in with the company's identity provider (OpenID Connect: Microsoft Entra, Google Workspace, Keycloak,
Authentik, Okta...), off by default (integrations.oidc.enabled). The client secret is a secret file / variable, never
in settings.yaml.

    start(settings, origin_uri, link_user)    the provider's authorization address (code flow, PKCE S256, a one-time
                                              state and nonce kept 10 minutes in memory); link_user: an account
                                              signed in now links this identity to itself (Settings > Account)
    finish(settings, state, code)             the code exchanged at the token endpoint and the ID token VERIFIED: the
                                              signature with the provider's published keys (JWKS; asymmetric algorithms
                                              only, never "none" or a shared-secret HMAC), the issuer, the audience
                                              (our client id), the expiry and the nonce; the claims
    account(services, settings, claims, link) the CarlEgid account of this identity: the one linked before, else the
                                              signed-in account that asked to link it, else (create_accounts on, the
                                              e-mail verified and in an allowed domain) a new ordinary account; never
                                              the owner's role, never an account matched by name or e-mail alone
                                              (save the one the same provider provisioned by SCIM for that verified
                                              e-mail, scim.py); a disabled account never signs in; the
                                              groups claim (groups_claim) keeps the mapped groups in step
                                              (group_map, sso_groups.py): never the administrator role

The provider's addresses come from its discovery document (<issuer>/.well-known/openid-configuration), whose issuer
must be exactly the configured one; every request passes the owner-typed rule of the SSRF guard (a provider on the
LAN is allowed, never a link-local / metadata address or CarlEgid's own ports) and follows no redirect.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from engine.core.service_views import ConversationStorage

SECTION = "oidc"
PENDING_S = 600
DISCOVERY_S = 3600
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")
SECRET_FILE = "oidc_client_secret"
USERNAME = re.compile(r"[^A-Za-z0-9_.-]+")

_lock = threading.Lock()
_pending: dict[str, dict[str, Any]] = {}
_discovered: dict[str, tuple[float, dict[str, Any]]] = {}
TRANSPORT = None                                         # tests: a fake provider (httpx.MockTransport)


class OidcProblem(ValueError):
    """Why the sign-in cannot go on (shown to the person signing in; never a secret)."""


def options(settings: Any) -> dict[str, Any]:
    from engine.core.settings import integration_options

    return integration_options(settings, SECTION)


def enabled(settings: Any) -> bool:
    found = options(settings)
    return found.get("enabled") is True and bool(found.get("issuer")) and bool(found.get("client_id"))


def public_state(settings: Any) -> dict[str, Any]:
    """What the sign-in dialog shows: on / off and the button's label (never an address or a secret)."""
    return {"enabled": enabled(settings), "label": str(options(settings).get("label") or "") or "SSO"}


def _secret(settings: Any) -> str:
    """The variable, else data/secrets/oidc_client_secret (sealed at rest when the owner's switch is on); "" = a
    public client (PKCE only)."""
    from engine.integrations.channels.common import SecretStore

    variable = str(options(settings).get("secret_env_var") or "CARLEGID_OIDC_CLIENT_SECRET")
    return SecretStore(Path(settings.paths.data_dir) / "secrets", SECRET_FILE, variable).token()


async def _get(url: str) -> Any:
    return await _request("GET", url)


async def _request(method: str, url: str, data: dict | None = None) -> Any:
    import httpx

    from engine.core.platform.http_client import make_client
    from engine.security.guards.url_guard import guard_hooks, url_problem

    async def check(address: str) -> str | None:
        return await url_problem(address, allow_private=True)

    problem = await check(url)
    if problem:
        raise OidcProblem(f"the identity provider's address is refused: {problem}")
    extra: dict[str, Any] = {"follow_redirects": False, "event_hooks": guard_hooks(check)}
    if TRANSPORT is not None:
        extra["transport"] = TRANSPORT
    try:
        async with make_client("online", **extra) as client:
            response = await client.request(method, url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise OidcProblem(f"the identity provider cannot be reached ({type(exc).__name__})") from None
    if response.status_code != 200:
        raise OidcProblem(f"the identity provider answered HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise OidcProblem("the identity provider's answer is not JSON") from None


async def discover(settings: Any) -> dict[str, Any]:
    issuer = str(options(settings).get("issuer") or "").rstrip("/")
    cached = _discovered.get(issuer)
    if cached and time.time() - cached[0] < DISCOVERY_S:
        return cached[1]
    meta = await _get(issuer + "/.well-known/openid-configuration")
    if not isinstance(meta, dict) or str(meta.get("issuer") or "").rstrip("/") != issuer:
        raise OidcProblem("the provider's discovery document names another issuer")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not str(meta.get(key) or "").startswith(("https://", "http://")):
            raise OidcProblem(f"the provider's discovery document has no {key}")
    _discovered[issuer] = (time.time(), meta)
    return meta


def _forget_old() -> None:
    now = time.time()
    for state in [state for state, item in _pending.items() if now - item["at"] > PENDING_S]:
        _pending.pop(state, None)


async def start(settings: Any, redirect_uri: str, link_user: str | None = None) -> str:
    from urllib.parse import urlencode

    if not enabled(settings):
        raise OidcProblem("sign-in with the identity provider is off")
    meta = await discover(settings)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    with _lock:
        _forget_old()
        _pending[state] = {"verifier": verifier, "nonce": nonce, "redirect_uri": redirect_uri, "link": link_user,
                           "at": time.time()}
    query = {"response_type": "code", "client_id": options(settings)["client_id"], "redirect_uri": redirect_uri,
             "scope": str(options(settings).get("scopes") or "openid email profile"), "state": state, "nonce": nonce,
             "code_challenge": challenge, "code_challenge_method": "S256"}
    separator = "&" if "?" in meta["authorization_endpoint"] else "?"
    return meta["authorization_endpoint"] + separator + urlencode(query)


async def finish(settings: Any, state: str, code: str) -> tuple[dict[str, Any], str | None]:
    """(the verified claims, the account that asked to link the identity or None)."""
    import jwt

    with _lock:
        _forget_old()
        pending = _pending.pop(str(state or ""), None)
    if pending is None:
        raise OidcProblem("this sign-in has expired or was already used: start it again")
    meta = await discover(settings)
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": pending["redirect_uri"],
            "client_id": options(settings)["client_id"], "code_verifier": pending["verifier"]}
    secret = _secret(settings)
    if secret:
        form["client_secret"] = secret
    tokens = await _request("POST", meta["token_endpoint"], form)
    id_token = tokens.get("id_token") if isinstance(tokens, dict) else None
    if not isinstance(id_token, str) or not id_token:
        raise OidcProblem("the identity provider sent no ID token")
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError:
        raise OidcProblem("the ID token is not readable") from None
    if header.get("alg") not in ALGORITHMS:
        raise OidcProblem(f"the ID token's algorithm {header.get('alg')!r} is not accepted")
    keys = await _get(meta["jwks_uri"])
    matching = [key for key in (keys.get("keys") or []) if isinstance(key, dict)
                and (not header.get("kid") or key.get("kid") == header.get("kid"))] if isinstance(keys, dict) else []
    if not matching:
        raise OidcProblem("the provider publishes no key for this ID token")
    try:
        signing_key = jwt.PyJWK(matching[0], algorithm=header["alg"]).key
        claims = jwt.decode(id_token, signing_key, algorithms=[header["alg"]], audience=options(settings)["client_id"],
                            issuer=meta["issuer"], options={"require": ["exp", "iat", "iss", "aud", "sub"]},
                            leeway=60)
    except jwt.PyJWTError as exc:
        raise OidcProblem(f"the ID token is not valid ({type(exc).__name__})") from None
    if claims.get("nonce") != pending["nonce"]:
        raise OidcProblem("the ID token does not belong to this sign-in (nonce)")
    return claims, pending["link"]


def _domain_allowed(settings: Any, claims: dict[str, Any]) -> bool:
    allowed = [str(item).lower().lstrip("@") for item in options(settings).get("allowed_domains") or []]
    email = str(claims.get("email") or "").lower()
    if not email or claims.get("email_verified") is not True:
        return False
    return not allowed or email.rsplit("@", 1)[-1] in allowed


def account(services: ConversationStorage, settings: Any, claims: dict[str, Any], link_user: str | None) -> dict[str, Any]:
    from engine.core.ids import utc_now_iso

    issuer, subject = str(claims["iss"]), str(claims["sub"])
    database = services.database
    rows = database.query("SELECT user_id FROM oidc_identities WHERE issuer = ? AND subject = ?", (issuer, subject))
    if rows:
        user = services.users.get(rows[0]["user_id"])
        if user is not None and user.get("disabled"):
            raise OidcProblem("this account is disabled: ask the owner")
        if user is not None:
            return _with_groups(services, settings, claims, user)
    provisioned = None
    if not link_user and claims.get("email_verified") is True and claims.get("email"):
        from engine.security.auth.scim import user_for_email          # the account this provider provisioned

        provisioned = user_for_email(services, str(claims["email"]))
    if link_user:
        user = services.users.get(link_user)
        if user is None:
            raise OidcProblem("the account to link no longer exists")
    elif provisioned is not None:
        user = provisioned
    elif options(settings).get("create_accounts") is True and _domain_allowed(settings, claims):
        base = USERNAME.sub("", str(claims.get("preferred_username") or claims.get("email", "").split("@")[0]))[:24]
        base = base if len(base) >= 3 else f"user{base}"
        name, number = base, 1
        while database.query("SELECT 1 FROM users WHERE username = ?", (name,)):
            number += 1
            name = f"{base}{number}"
        user = services.users.register(name, secrets.token_urlsafe(32),
                                       str(claims.get("name") or claims.get("preferred_username") or name)[:60])
    else:
        raise OidcProblem("no CarlEgid account is linked to this identity: ask the owner")
    if user.get("disabled"):
        raise OidcProblem("this account is disabled: ask the owner")
    with database.transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO oidc_identities (issuer, subject, user_id, created_at) VALUES (?, ?, ?, ?)",
                     (issuer, subject, user["id"], utc_now_iso()))
    return _with_groups(services, settings, claims, user)


def _with_groups(services: ConversationStorage, settings: Any, claims: dict[str, Any], user: dict) -> dict:
    """PC-4.2: the mapped groups kept in step with the token's groups claim (sso_groups.py: never the admin role)."""
    from engine.security.auth import sso_groups

    found = options(settings)
    values = sso_groups.claim_values(claims, str(found.get("groups_claim") or ""))
    sso_groups.sync(services, user["id"], values, found, SECTION)
    return user


__all__ = ["OidcProblem", "account", "discover", "enabled", "finish", "options", "public_state", "start"]
