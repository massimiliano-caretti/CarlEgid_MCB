"""
CarlEgid's own small OAuth 2.1 authorization server for `carlegid mcp-serve --http` (MCPP-C4; the owner, 2026-12-01:
"own small authorization server, the owner approves, timed revocable grants; API keys stay for local use").

The MCP authorization spec (2025-06-18 onward, kept by 2025-11-25 and 2026-07-28) asks an HTTP server that wants a
sign-in to publish its protected-resource metadata (RFC 9728) naming an authorization server (RFC 8414 metadata),
authorization code + PKCE S256, audience-bound tokens (RFC 8707 resource indicators); dynamic client registration
(RFC 7591) is how most clients get a client id. This module is that server's state and rules; the public HTTP
endpoints are served by the CLI on the same origin as /mcp (integrations/cli/carlegid_cli/mcp_oauth_server.py), which
reaches these rules through the owner-only routes /api/mcp-serve/oauth/* (engine/api/routes/integrations/mcp_serve.py).

  register    a public client (no secret: token_endpoint_auth_method "none"); redirect URIs https, http on a loopback
              address (any port at request time, RFC 8252 7.3) or a private-use scheme with a dot (RFC 8252 7.1);
              at most MAX_CLIENTS, a client never approved is forgotten after a day
  begin       an authorization request checked in RFC 6749 order (client and redirect first: an error there is NEVER
              redirected), then response_type=code, a S256 code challenge (plain and a missing method are refused),
              the scopes; it waits REQUEST_TTL_S for the owner
  decide      the OWNER's answer in CarlEgid's interface (?mcp_approve=<id>): the scope (never more than asked) and how
              many days the grant lasts; one answer per request; the code lives CODE_TTL_S and is single-use (a second
              use revokes the grant it made)
  token       authorization_code (client, redirect, verifier and resource must match) and refresh_token (rotated at
              every use; a used refresh token presented again revokes the whole grant: RFC 9700 4.14.2)
  revoke      RFC 7009: an access token alone, or a refresh token with its whole grant; unknown tokens are ignored
  introspect  for the resource server only: active, scope, resource (the audience), expiry

Only sha256 digests of codes and tokens are kept: in memory for the requests and codes, in data/mcp_authorization.json
(mode 600) for the clients, the grants and the access tokens (a restart of the engine does not sign anyone out).
Access tokens live access_ttl_s (15 minutes by default) and never beyond their grant.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

logger = logging.getLogger(__name__)

SCOPE_READ = "mcp:read"                  # the tools that change nothing
SCOPE_FULL = "mcp:full"                  # the offered tools; every confirmation is still asked through the client
SCOPES = (SCOPE_READ, SCOPE_FULL)
GRANT_DAYS = (1, 7, 30, 90, 365)
DEFAULT_GRANT_DAYS = 30
ACCESS_TTL_S = 15 * 60
CODE_TTL_S = 60
REQUEST_TTL_S = 600
MAX_PENDING = 20
MAX_CLIENTS = 50
MAX_GRANTS = 100
MAX_REDIRECT_URIS = 10
UNUSED_CLIENT_S = 24 * 3600
MAX_ACCESS_PER_GRANT = 8
USED_REFRESH_KEPT = 16
MAX_NAME_CHARS = 100
MAX_PARAM_CHARS = 2000
FILE_NAME = "mcp_authorization.json"
ACCESS_PREFIX, REFRESH_PREFIX, CODE_PREFIX, CLIENT_PREFIX = "gat_", "grt_", "gac_", "gcl_"
PKCE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
PRIVATE_SCHEME = re.compile(r"^[a-z][a-z0-9+\-]*(\.[a-z0-9+\-]+)+$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class OAuthProblem(Exception):
    """An OAuth error answer: `error` (RFC 6749 / 7591 code), its description, the HTTP status; `redirect`: the
    authorization endpoint may send it back to the client's redirect URI (never for a bad client or redirect)."""

    def __init__(self, error: str, description: str, status: int = 400, redirect: str = ""):
        super().__init__(description)
        self.error, self.description, self.status, self.redirect = error, description, status, redirect

    def body(self) -> dict:
        return {"error": self.error, "error_description": self.description}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogateescape")).hexdigest()


def s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")


def _loopback(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def redirect_problem(uri: Any) -> str:
    """'' when `uri` may be registered as a redirect URI, otherwise why not."""
    if not isinstance(uri, str) or not uri or len(uri) > MAX_PARAM_CHARS or CONTROL.search(uri) or " " in uri:
        return "not a valid address"
    try:
        parts = urlsplit(uri)
        parts.port                                                     # noqa: B018 - raises on a bad port
    except ValueError:
        return "not a valid address"
    if "#" in uri:
        return "a redirect URI cannot carry a fragment"
    scheme = parts.scheme.lower()
    if scheme in ("https", "http"):
        if not parts.hostname or "@" in parts.netloc:
            return "a redirect URI needs a host and no user information"
        if scheme == "http" and not _loopback(parts.hostname):
            return "http is accepted only on a loopback address (127.0.0.1, [::1], localhost); use https"
        return ""
    if PRIVATE_SCHEME.match(scheme):                                   # com.example.app:/callback (RFC 8252 7.1)
        return ""
    return f"the scheme {scheme or '(none)'} is not accepted"


def redirect_matches(registered: str, given: str) -> bool:
    """Exact match, except the port of a loopback http redirect (the native app picks a free port: RFC 8252 7.3)."""
    if hmac.compare_digest(registered.encode(), given.encode()):
        return True
    try:
        mine, theirs = urlsplit(registered), urlsplit(given)
        mine.port, theirs.port                                         # noqa: B018 - raise on a bad port
    except ValueError:
        return False
    return (mine.scheme == theirs.scheme == "http" and _loopback(mine.hostname or "")
            and (mine.hostname or "").lower() == (theirs.hostname or "").lower() and "@" not in theirs.netloc
            and mine.path == theirs.path and mine.query == theirs.query and not theirs.fragment)


def with_params(uri: str, params: dict[str, str]) -> str:
    """`uri` with `params` added to its query (what it already carries is kept)."""
    parts = urlsplit(uri)
    query = parse_qsl(parts.query, keep_blank_values=True) + [(k, v) for k, v in params.items() if v]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _clean_name(value: Any) -> str:
    """The client's own name for the owner's dialog: no control or format characters (a right-to-left override could
    show another name than the one written)."""
    text = "".join(char for char in CONTROL.sub("", str(value or "")) if unicodedata.category(char) != "Cf").strip()
    return text[:MAX_NAME_CHARS] or "MCP client"


def _scopes(text: str) -> list[str]:
    asked = set(str(text or "").split())
    return [scope for scope in SCOPES if scope in asked]


def _allowed(asked: list[str]) -> list[str]:
    """What the owner may grant: never more than asked (nothing asked: either), and always read-only, the narrower
    one (RFC 6749 3.3: the server may grant less than asked; the client reads the granted scope in the answer)."""
    return [scope for scope in SCOPES if scope == SCOPE_READ or not asked or scope in asked]


class McpAuthorization:
    """The authorization server's state (module docstring). Thread-safe; `clock` is the wall clock (tests move it)."""

    def __init__(self, path: Path | str, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.RLock()
        self._loaded = False
        self.clients: dict[str, dict] = {}
        self.grants: dict[str, dict] = {}
        self.access: dict[str, dict] = {}                # sha256(access token) -> its record
        self.pending: dict[str, dict] = {}               # request id -> the authorization request waiting
        self.codes: dict[str, dict] = {}                 # sha256(code) -> what the owner approved
        self.last_used: dict[str, float] = {}            # grant id -> last time one of its tokens was checked

    # -- storage ---------------------------------------------------------------------------------

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.clients = dict(data.get("clients") or {})
            self.grants = dict(data.get("grants") or {})
            self.access = dict(data.get("access") or {})
        except (OSError, ValueError, AttributeError) as exc:
            from engine.core.atomic_write import keep_unreadable

            keep_unreadable(self.path, exc)              # a copy is kept; nobody is signed in until a new approval
            self.clients, self.grants, self.access = {}, {}, {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps({"version": 1, "clients": self.clients, "grants": self.grants, "access": self.access},
                          ensure_ascii=False, indent=1)
        handle, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)   # mode 600
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        try:
            from engine.core.platform.os_support import protect_secret_file
            protect_secret_file(self.path)
        except OSError:
            pass

    def _prune(self, now: float) -> bool:
        """Forgets what expired; True when the stored part changed."""
        self.pending = {key: found for key, found in self.pending.items() if found["expires"] > now}
        self.codes = {key: found for key, found in self.codes.items() if found["expires"] > now - CODE_TTL_S}
        changed = False
        for grant_id in [key for key, grant in self.grants.items() if grant["expires"] <= now]:
            self._drop_grant(grant_id)
            changed = True
        expired = [key for key, token in self.access.items() if token["expires"] <= now]
        for key in expired:
            del self.access[key]
        used = {grant["client_id"] for grant in self.grants.values()}
        unused = [key for key, client in self.clients.items()
                  if key not in used and not client.get("approved") and now - client["created"] > UNUSED_CLIENT_S]
        for key in unused:
            del self.clients[key]
        return changed or bool(expired) or bool(unused)

    def _drop_grant(self, grant_id: str) -> None:
        self.grants.pop(grant_id, None)
        self.last_used.pop(grant_id, None)
        for key in [key for key, token in self.access.items() if token["grant_id"] == grant_id]:
            del self.access[key]

    # -- registration (RFC 7591) -------------------------------------------------------------------

    def register(self, metadata: dict) -> dict:
        if not isinstance(metadata, dict):
            raise OAuthProblem("invalid_client_metadata", "the registration must be a JSON object")
        uris = metadata.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECT_URIS:
            raise OAuthProblem("invalid_redirect_uri", f"redirect_uris: one to {MAX_REDIRECT_URIS} addresses")
        for uri in uris:
            problem = redirect_problem(uri)
            if problem:
                raise OAuthProblem("invalid_redirect_uri", f"{str(uri)[:200]}: {problem}")
        grant_types = metadata.get("grant_types") or ["authorization_code", "refresh_token"]
        if not isinstance(grant_types, list) or "authorization_code" not in grant_types \
                or set(grant_types) - {"authorization_code", "refresh_token"}:
            raise OAuthProblem("invalid_client_metadata", "grant_types: authorization_code and refresh_token only")
        response_types = metadata.get("response_types") or ["code"]
        if response_types != ["code"]:
            raise OAuthProblem("invalid_client_metadata", "response_types: code only")
        now = self.clock()
        with self._lock:
            self._load()
            self._prune(now)
            if len(self.clients) >= MAX_CLIENTS:
                raise OAuthProblem("invalid_client_metadata", "too many registered clients: revoke unused ones in "
                                   "CarlEgid's Settings, or wait a day for the unapproved ones to be forgotten")
            client_id = CLIENT_PREFIX + secrets.token_urlsafe(18)
            client = {"client_id": client_id, "client_name": _clean_name(metadata.get("client_name")),
                      "redirect_uris": list(uris), "grant_types": ["authorization_code", "refresh_token"],
                      "created": int(now), "approved": False}
            self.clients[client_id] = client
            self._save()
        logger.info("MCP OAuth: client %s registered (%s)", client_id, client["client_name"])
        return {"client_id": client_id, "client_id_issued_at": client["created"], "client_name": client["client_name"],
                "redirect_uris": client["redirect_uris"], "grant_types": client["grant_types"],
                "response_types": ["code"], "token_endpoint_auth_method": "none"}

    # -- authorization request ---------------------------------------------------------------------

    def begin(self, params: dict, resource: str) -> str:
        """The request id the owner answers; OAuthProblem (with `redirect` when it may go back to the client)."""
        now = self.clock()
        with self._lock:
            self._load()
            self._prune(now)
            client = self.clients.get(str(params.get("client_id") or ""))
            if client is None:
                raise OAuthProblem("invalid_request", "unknown client_id: register first")
            given = params.get("redirect_uri")
            if given is None:
                if len(client["redirect_uris"]) != 1:
                    raise OAuthProblem("invalid_request", "redirect_uri is required")
                redirect = client["redirect_uris"][0]
            else:
                redirect = str(given)
                if not any(redirect_matches(known, redirect) for known in client["redirect_uris"]):
                    raise OAuthProblem("invalid_request", "redirect_uri is not one this client registered")
            state = str(params.get("state") or "")

            def fail(error: str, description: str) -> OAuthProblem:
                return OAuthProblem(error, description,
                                    redirect=with_params(redirect, {"error": error, "error_description": description,
                                                                    "state": state}))

            if len(state) > MAX_PARAM_CHARS:
                raise fail("invalid_request", "state is too long")
            if params.get("response_type") != "code":
                raise fail("unsupported_response_type", "only response_type=code is supported")
            challenge = str(params.get("code_challenge") or "")
            if not PKCE.match(challenge):
                raise fail("invalid_request", "a PKCE code_challenge is required")
            if params.get("code_challenge_method") != "S256":
                raise fail("invalid_request", "code_challenge_method must be S256")
            if not resource:
                raise fail("invalid_target", "no resource to bind the token to")
            asked = _scopes(str(params.get("scope") or ""))
            if len(self.pending) >= MAX_PENDING:
                raise fail("temporarily_unavailable", "too many authorizations are waiting for the owner")
            request_id = secrets.token_urlsafe(24)
            self.pending[request_id] = {
                "client_id": client["client_id"], "redirect_uri": redirect, "redirect_given": given is not None,
                "state": state, "challenge": challenge, "allowed": _allowed(asked), "asked": asked,
                "resource": resource, "expires": now + REQUEST_TTL_S}
        return request_id

    def view(self, request_id: str) -> dict | None:
        """What the owner's approval page shows; None when the request is unknown or expired."""
        with self._lock:
            self._load()
            self._prune(self.clock())
            found = self.pending.get(request_id)
            if found is None:
                return None
            client = self.clients.get(found["client_id"]) or {}
            target = urlsplit(found["redirect_uri"])
            return {"request_id": request_id, "client_id": found["client_id"],
                    "client_name": client.get("client_name", "MCP client"), "redirect_uri": found["redirect_uri"],
                    "redirect_host": target.netloc or f"{target.scheme}:",
                    "local": target.scheme == "http" and _loopback(target.hostname or ""),
                    "scopes_requested": found["asked"], "scopes_allowed": found["allowed"],
                    "resource": found["resource"], "expires_in": max(0, int(found["expires"] - self.clock())),
                    "grant_days": list(GRANT_DAYS), "default_days": DEFAULT_GRANT_DAYS}

    def decide(self, request_id: str, approve: bool, scope: str = SCOPE_READ, days: int = DEFAULT_GRANT_DAYS) -> str:
        """The address the owner's browser goes to (the client's redirect URI with a code, or access_denied).
        LookupError: unknown or expired request; ValueError: a scope not asked for, or a duration not offered."""
        now = self.clock()
        with self._lock:
            self._load()
            self._prune(now)
            found = self.pending.get(request_id)
            if found is None:
                raise LookupError("unknown or expired authorization request")
            if approve and (scope not in found["allowed"] or days not in GRANT_DAYS):
                raise ValueError("a scope the client did not ask for, or a duration that is not offered")
            del self.pending[request_id]
            if not approve:
                logger.info("MCP OAuth: the owner denied client %s", found["client_id"])
                return with_params(found["redirect_uri"], {"error": "access_denied", "error_description":
                                                           "the owner of CarlEgid denied the request",
                                                           "state": found["state"]})
            code = CODE_PREFIX + secrets.token_urlsafe(32)
            self.codes[digest(code)] = {**found, "scope": scope, "days": int(days), "expires": now + CODE_TTL_S,
                                        "used": False, "grant_id": ""}
        logger.info("MCP OAuth: the owner approved client %s (%s, %d days)", found["client_id"], scope, days)
        return with_params(found["redirect_uri"], {"code": code, "state": found["state"]})

    # -- token endpoint -----------------------------------------------------------------------------

    def token(self, form: dict, access_ttl_s: float = ACCESS_TTL_S) -> dict:
        grant_type = form.get("grant_type")
        if grant_type not in ("authorization_code", "refresh_token"):
            raise OAuthProblem("unsupported_grant_type", "grant_type: authorization_code or refresh_token")
        now = self.clock()
        with self._lock:
            self._load()
            changed = self._prune(now)
            client = self.clients.get(str(form.get("client_id") or ""))
            if client is None:
                if changed:
                    self._save()
                raise OAuthProblem("invalid_client", "unknown client_id", 401)
            try:
                if grant_type == "authorization_code":
                    grant, scope = self._redeem(form, client, now), ""
                else:
                    grant, scope = self._refreshed(form, client, now)
                answer = self._issue(grant, now, access_ttl_s, scope or grant["scope"])
            finally:
                self._save()                                     # a revocation by reuse is kept too
        return answer

    def _redeem(self, form: dict, client: dict, now: float) -> dict:
        code = self.codes.get(digest(str(form.get("code") or "")))
        if code is not None and code["used"]:                    # RFC 6749 4.1.2: a code used twice
            self._drop_grant(code["grant_id"])
            raise OAuthProblem("invalid_grant", "authorization code already used: its grant is revoked")
        if code is None or code["expires"] <= now:
            raise OAuthProblem("invalid_grant", "unknown or expired authorization code")
        if code["client_id"] != client["client_id"]:
            raise OAuthProblem("invalid_grant", "the code was issued to another client")
        given = form.get("redirect_uri")
        if (code["redirect_given"] or given is not None) and given != code["redirect_uri"]:
            raise OAuthProblem("invalid_grant", "redirect_uri differs from the authorization request")
        verifier = str(form.get("code_verifier") or "")
        if not PKCE.match(verifier) or not hmac.compare_digest(s256(verifier), code["challenge"]):
            raise OAuthProblem("invalid_grant", "the PKCE code_verifier does not match")
        if form.get("resource") and form.get("resource") != code["resource"]:
            raise OAuthProblem("invalid_target", "the resource differs from the authorization request")
        code["used"] = True
        if len(self.grants) >= MAX_GRANTS:
            oldest = min(self.grants.values(), key=lambda grant: grant["created"])
            self._drop_grant(oldest["id"])
        grant_id = "gr_" + secrets.token_urlsafe(12)
        grant = {"id": grant_id, "client_id": client["client_id"], "client_name": client["client_name"],
                 "scope": code["scope"], "resource": code["resource"], "created": int(now),
                 "expires": int(now + code["days"] * 86400), "refresh": "", "used_refresh": []}
        self.grants[grant_id] = grant
        code["grant_id"] = grant_id
        client["approved"] = True
        return grant

    def _refreshed(self, form: dict, client: dict, now: float) -> tuple[dict, str]:
        """The grant of a refresh token (rotated) and the scope asked (narrower only: RFC 6749 6; '' = the grant's)."""
        given = digest(str(form.get("refresh_token") or ""))
        grant = next((found for found in self.grants.values() if hmac.compare_digest(found["refresh"], given)), None)
        if grant is None:
            reused = next((found for found in self.grants.values() if given in found["used_refresh"]), None)
            if reused is not None:                               # a stolen copy or a replay: the whole grant goes
                logger.warning("MCP OAuth: a used refresh token came back: grant %s revoked", reused["id"])
                self._drop_grant(reused["id"])
            raise OAuthProblem("invalid_grant", "unknown, used or revoked refresh token")
        if grant["client_id"] != client["client_id"]:
            raise OAuthProblem("invalid_grant", "the refresh token was issued to another client")
        if form.get("resource") and form.get("resource") != grant["resource"]:
            raise OAuthProblem("invalid_target", "the resource differs from the grant's")
        scope = ""
        if str(form.get("scope") or "").strip():
            asked = _scopes(str(form.get("scope")))
            if not asked or set(asked) - {grant["scope"], SCOPE_READ}:
                raise OAuthProblem("invalid_scope", "a refresh cannot widen the granted scope")
            scope = SCOPE_FULL if SCOPE_FULL in asked else SCOPE_READ
        grant["used_refresh"] = (grant["used_refresh"] + [grant["refresh"]])[-USED_REFRESH_KEPT:]
        return grant, scope

    def _issue(self, grant: dict, now: float, access_ttl_s: float, scope: str) -> dict:
        access, refresh = ACCESS_PREFIX + secrets.token_urlsafe(32), REFRESH_PREFIX + secrets.token_urlsafe(32)
        expires = min(now + max(60.0, float(access_ttl_s)), grant["expires"])
        mine = sorted((key for key, token in self.access.items() if token["grant_id"] == grant["id"]),
                      key=lambda key: self.access[key]["expires"])
        for key in mine[:max(0, len(mine) - MAX_ACCESS_PER_GRANT + 1)]:
            del self.access[key]
        self.access[digest(access)] = {"grant_id": grant["id"], "client_id": grant["client_id"],
                                       "scope": scope, "resource": grant["resource"], "expires": int(expires)}
        grant["refresh"] = digest(refresh)
        return {"access_token": access, "token_type": "Bearer", "expires_in": max(1, int(expires - now)),
                "refresh_token": refresh, "scope": scope}

    # -- revocation (RFC 7009) and introspection ----------------------------------------------------

    def revoke(self, token: str, client_id: str) -> None:
        """Always succeeds for the caller (RFC 7009 2.2); a token of another client is left alone."""
        given = digest(str(token or ""))
        with self._lock:
            self._load()
            found = self.access.get(given)
            if found is not None and found["client_id"] == client_id:
                del self.access[given]
                self._save()
                return
            grant = next((g for g in self.grants.values() if g["refresh"] == given or given in g["used_refresh"]),
                         None)
            if grant is not None and grant["client_id"] == client_id:
                self._drop_grant(grant["id"])
                self._save()
                logger.info("MCP OAuth: client %s revoked its grant %s", client_id, grant["id"])

    def introspect(self, token: str) -> dict:
        now = self.clock()
        with self._lock:
            self._load()
            found = self.access.get(digest(str(token or "")))
            grant = self.grants.get(found["grant_id"]) if found else None
            if found is None or grant is None or found["expires"] <= now or grant["expires"] <= now:
                return {"active": False}
            self.last_used[grant["id"]] = now
            return {"active": True, "grant_id": grant["id"], "client_id": grant["client_id"], "scope": found["scope"],
                    "read_only": found["scope"] != SCOPE_FULL, "resource": found["resource"], "exp": found["expires"]}

    # -- the owner's list ---------------------------------------------------------------------------

    def listed(self) -> list[dict]:
        with self._lock:
            self._load()
            if self._prune(self.clock()):
                self._save()
            return [{"id": grant["id"], "client_id": grant["client_id"], "client_name": grant["client_name"],
                     "scope": grant["scope"], "resource": grant["resource"], "created": grant["created"],
                     "expires": grant["expires"], "last_used": int(self.last_used.get(grant["id"], 0)) or None}
                    for grant in sorted(self.grants.values(), key=lambda grant: -grant["created"])]

    def revoke_grant(self, grant_id: str) -> bool:
        with self._lock:
            self._load()
            if grant_id not in self.grants:
                return False
            self._drop_grant(grant_id)
            self._save()
        logger.info("MCP OAuth: the owner revoked grant %s", grant_id)
        return True


_STORES: dict[Path, McpAuthorization] = {}
_STORES_LOCK = threading.Lock()


def authorization_for(data_dir: Path | str) -> McpAuthorization:
    """The one authorization server of a data folder (made on first use: nothing at start-up)."""
    path = (Path(data_dir) / FILE_NAME).resolve()
    with _STORES_LOCK:
        if path not in _STORES:
            _STORES[path] = McpAuthorization(path)
        return _STORES[path]
