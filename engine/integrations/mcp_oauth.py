"""
Sign-in to remote MCP servers with OAuth 2.1 (authorization code + PKCE S256), owner only for now.

Flow
  1. discovery    the MCP address is asked without a token: a 401 answer names the protected-resource metadata
                  (RFC 9728, WWW-Authenticate resource_metadata=...), otherwise the well-known locations are tried;
                  the metadata names the authorization server, whose metadata (RFC 8414 / OpenID discovery) gives the
                  endpoints. The issuer must match the server asked (mix-up protection) and S256 must be supported.
  2. client       the client id typed by the owner, or dynamic client registration (RFC 7591) when the server
                  offers it (a public client: no secret, redirect URI of this interface)
  3. authorize    the owner's browser goes to the authorization endpoint with a random `state`, the S256 code
                  challenge and the resource indicator (RFC 8707); the code verifier stays here
  4. callback     the interface posts back code + state with the owner's session. The state is single-use, expires,
                  and is BOUND to the account and the connector that started the flow: a code delivered to another
                  account is refused and the flow destroyed (LibreChat CVE-2026-31944: a callback not bound to the
                  user let an attacker attach their own token to the victim's account, or the reverse)
  5. tokens       exchanged with the verifier, stored ENCRYPTED per account (AES-256-GCM, key derived per account with
                  HKDF from a master key kept like the other CarlEgid credentials: environment variable or
                  data/secrets, mode 600), refreshed shortly before they expire and once after a 401

Tokens are only ever sent as the Authorization header of requests to the origin of the MCP address they were issued
for (and the refresh token only to the token endpoint recorded with it). Nothing coming from a server is ever
interpolated: no placeholder in a server address, header or metadata value is resolved with a secret (LibreChat
CVE-2026-31951). Every address, typed or discovered, passes the SSRF guard (engine/security/guards/url_guard.py,
CVE-2026-31945) before each request, and OAuth requests never follow redirects. Each request connects to the address
the guard checked (pinned_http.PinnedTransport: Host header and TLS server name of the name kept), so a name whose DNS
answer changes after the check (DNS rebinding) never reaches an address the guard refused. When an environment proxy
(HTTP(S)_PROXY, ALL_PROXY, minus NO_PROXY) applies to the MCP address, the client goes through it as before: the
proxy resolves the names, so nothing can be pinned, and the guard checks each request before it leaves (url_guard
guard_hooks).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from engine.core.platform.os_support import protect_secret_file
from engine.core.i18n import mark, msg
from engine.security.guards.url_guard import (UrlRefused, guard_hooks, problem_only, refusing, same_origin,
                                              server_checked_address, server_url_problem, url_problem)

logger = logging.getLogger(__name__)

FLOW_TTL_S = 600                     # an authorization not completed within 10 minutes is forgotten
MAX_PENDING_FLOWS = 20
REFRESH_MARGIN_S = 60                # a token expiring within a minute is refreshed before use
HTTP_TIMEOUT_S = 20
MAX_METADATA_BYTES = 256 * 1024
OWNER_KEY = "owner"                  # the owner at this computer without an account
KEY_ENV_VAR = "CARLEGID_MCP_OAUTH_KEY"
KEY_FILE = "mcp_oauth.key"
CLIENT_NAME = "CarlEgid"
STATUS_SIGN_IN = mark("sign-in required")


class OAuthError(ValueError):
    """A step of the sign-in failed; the message is shown to the owner."""


def uses_oauth(config: Any) -> bool:
    """A connector that signs in with OAuth: its configuration has an "oauth" section (possibly empty)."""
    return isinstance(config, dict) and isinstance(config.get("oauth"), dict)


def user_key(user_id: str | None) -> str:
    """Who owns a token: the account id, or the owner at this computer when there is no account."""
    return f"user:{user_id}" if user_id else OWNER_KEY


# --------------------------------------------------------------------------- #
# PKCE and small helpers
# --------------------------------------------------------------------------- #

def pkce_pair() -> tuple[str, str]:
    """(code verifier, S256 code challenge): RFC 7636, 64 random bytes -> 86 characters."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
    return verifier, challenge


def parse_www_authenticate(header: str) -> dict[str, str]:
    """Parameters of a Bearer challenge: resource_metadata, scope, error..."""
    if not header or not header.strip().lower().startswith("bearer"):
        return {}
    quoted = re.findall(r'([A-Za-z_]+)\s*=\s*"([^"]*)"', header)
    bare = re.findall(r'([A-Za-z_]+)\s*=\s*([^",\s]+)', re.sub(r'"[^"]*"', '""', header))
    return {key.lower(): value for key, value in bare + quoted}


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def well_known_urls(url: str, suffix: str) -> list[str]:
    """RFC 8414 / 9728 locations: the well-known path inserted before the path of `url`, then at the root."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    urls = []
    if path:
        urls.append(urlunsplit((parts.scheme, parts.netloc, f"/.well-known/{suffix}{path}", "", "")))
    urls.append(urlunsplit((parts.scheme, parts.netloc, f"/.well-known/{suffix}", "", "")))
    return urls


def resource_matches(resource: str, mcp_url: str) -> bool:
    """The resource of the metadata covers the MCP address: same origin, and the address is under its path."""
    if not same_origin(resource, mcp_url):
        return False
    resource_path = urlsplit(resource).path.rstrip("/")
    return urlsplit(mcp_url).path.rstrip("/").startswith(resource_path)


def add_query(url: str, params: dict[str, str]) -> str:
    """The endpoint with the parameters appended (its own query kept, nothing interpolated)."""
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True) + [(k, v) for k, v in params.items() if v]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


# --------------------------------------------------------------------------- #
# Encrypted token storage
# --------------------------------------------------------------------------- #

class TokenVault:
    """
    Tokens of the connectors per account, encrypted at rest (data/mcp_oauth_tokens.json, mode 600).
    Every record is sealed with AES-256-GCM under a key derived for its account (HKDF-SHA256 from the master key);
    the account, the connector and the resource are the associated data, so a record copied to another account or
    connector does not decrypt.
    """

    def __init__(self, file_path: Path, key_store):
        self._file = Path(file_path)
        self._keys = key_store                     # channels.base.SecretStore: environment variable or data/secrets

    def _master_key(self, create: bool) -> bytes | None:
        raw = self._keys.token()
        if not raw and create:
            raw = base64.urlsafe_b64encode(os.urandom(32)).decode()
            self._keys.save(raw)
        if not raw:
            return None
        try:
            key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        except ValueError:
            key = b""
        if len(key) < 32:
            key = hashlib.sha256(raw.encode()).digest()      # a passphrase set by hand in the environment variable
        return key

    def _aead(self, account: str, create: bool = False):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        master = self._master_key(create)
        if master is None:
            return None
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                   info=b"carlegid-mcp-oauth:" + account.encode()).derive(master)
        return AESGCM(key)

    @staticmethod
    def _record_id(account: str, server: str) -> str:
        return hashlib.sha256(f"{account}\x00{server}".encode()).hexdigest()[:32]

    @staticmethod
    def _associated(account: str, server: str) -> bytes:
        return json.dumps([account, server]).encode()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, records: dict[str, Any]) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{self._file.name}.", dir=self._file.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(records, indent=1))
            protect_secret_file(temporary)
            os.replace(temporary, self._file)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def put(self, account: str, server: str, data: dict[str, Any]) -> None:
        aead = self._aead(account, create=True)
        nonce = os.urandom(12)
        sealed = aead.encrypt(nonce, json.dumps(data).encode(), self._associated(account, server))
        records = self._load()
        records[self._record_id(account, server)] = {
            "server": server, "nonce": base64.b64encode(nonce).decode(), "data": base64.b64encode(sealed).decode()}
        self._save(records)

    def get(self, account: str, server: str) -> dict[str, Any] | None:
        record = self._load().get(self._record_id(account, server))
        aead = self._aead(account) if record else None
        if not record or aead is None:
            return None
        try:
            plain = aead.decrypt(base64.b64decode(record["nonce"]), base64.b64decode(record["data"]),
                                 self._associated(account, server))
            return json.loads(plain)
        except Exception:                    # wrong key, tampered or moved record
            logger.warning("MCP sign-in of %s not readable (key changed or record altered)", server)
            return None

    def delete(self, account: str, server: str) -> bool:
        records = self._load()
        if records.pop(self._record_id(account, server), None) is None:
            return False
        self._save(records)
        return True


# --------------------------------------------------------------------------- #
# The flow
# --------------------------------------------------------------------------- #

@dataclass
class PendingFlow:
    account: str
    server: str
    mcp_url: str
    redirect_uri: str
    verifier: str
    client_id: str
    client_secret: str
    token_endpoint: str
    issuer: str
    resource: str
    scope: str
    created: float = field(default_factory=time.monotonic)
    on_tokens: Callable[[dict[str, Any]], None] | None = None   # start_direct: who keeps the tokens (not the vault)
    secret_in_body: bool = False                                # the client secret as a form field, not HTTP basic


class McpOAuthManager:
    """Discovery, authorization, callback and tokens of the remote MCP connectors that sign in with OAuth."""

    def __init__(self, vault: TokenVault, http_factory: Callable[..., Any] | None = None, resolver=None,
                 ports: set[int] | None = None, http_transport: Any = None):
        self.vault = vault
        self._http_factory = http_factory          # tests: an httpx.AsyncClient factory with a mock transport
        self._network = http_transport             # tests: the transport under the pinned one (a mock network)
        self._resolver = resolver
        self._ports = ports
        self._flows: dict[str, PendingFlow] = {}
        self._refresh_locks: dict[str, asyncio.Lock] = {}

    # -------------------------------------------------------------- HTTP with the guard

    def _client(self, owner_url: str):
        """A client whose every request is checked (server_checked_address) and connects to the checked address; a
        refusal raises UrlRefused. Through an environment proxy, or with the http_factory test hook (its transport is
        the network), the check runs as an event hook instead (see the module docstring)."""
        from engine.core.platform.http_client import make_client
        from engine.core.platform.pinned_http import environment_proxy

        async def check(url: str) -> tuple[str | None, str | None]:
            return await server_checked_address(url, owner_url, resolver=self._resolver, ports=self._ports)

        options = dict(timeout=HTTP_TIMEOUT_S, follow_redirects=False)
        if self._http_factory:
            return self._http_factory(**options, event_hooks=guard_hooks(problem_only(check)))
        if self._network is None and environment_proxy(owner_url):
            return make_client("online", **options, event_hooks=guard_hooks(problem_only(check)))
        return make_client("online", check=refusing(check), network=self._network, **options)

    async def _json(self, response) -> dict[str, Any]:
        if len(response.content) > MAX_METADATA_BYTES:
            raise OAuthError(msg("The sign-in server sent an answer that is too large"))
        try:
            data = response.json()
        except ValueError as exc:
            raise OAuthError(msg("The sign-in server did not answer with JSON")) from exc
        if not isinstance(data, dict):
            raise OAuthError(msg("The sign-in server did not answer with JSON"))
        return data

    async def _get_json(self, client, url: str) -> dict[str, Any] | None:
        try:
            response = await client.get(url, headers={"Accept": "application/json"})
        except UrlRefused:
            raise
        except Exception as exc:
            logger.debug("OAuth discovery %s: %s", url, exc)
            return None
        return await self._json(response) if response.status_code == 200 else None

    # -------------------------------------------------------------- discovery

    async def discover(self, mcp_url: str) -> dict[str, Any]:
        """Protected-resource metadata and authorization-server metadata of an MCP address (all URLs guarded)."""
        problem = await url_problem(mcp_url, allow_private=True, resolver=self._resolver, ports=self._ports)
        if problem:
            raise OAuthError(msg("Address refused: {reason}", reason=problem))
        async with self._client(mcp_url) as client:
            candidates = []
            try:
                probe = await client.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": CLIENT_NAME, "version": "1"}}},
                    headers={"Accept": "application/json, text/event-stream"})
                if probe.status_code == 401:
                    challenge = parse_www_authenticate(probe.headers.get("www-authenticate", ""))
                    if challenge.get("resource_metadata"):
                        candidates.append(challenge["resource_metadata"])
            except UrlRefused:
                raise
            except Exception as exc:
                logger.debug("MCP OAuth probe of %s: %s", mcp_url, exc)
            candidates += well_known_urls(mcp_url, "oauth-protected-resource")
            resource_meta = None
            for url in candidates:
                resource_meta = await self._guarded_json(client, url, mcp_url)
                if resource_meta:
                    break
            if resource_meta:
                resource = str(resource_meta.get("resource") or mcp_url)
                if not resource_matches(resource, mcp_url):
                    raise OAuthError(msg("The server's metadata names another resource: {resource}", resource=resource))
                servers = resource_meta.get("authorization_servers") or []
                if not servers or not isinstance(servers[0], str):
                    raise OAuthError(msg("The server does not name an authorization server"))
                issuer = servers[0]
            else:                                  # older servers (MCP 2025-03-26): the sign-in lives at their origin
                resource, issuer = mcp_url, _origin(mcp_url)
            problem = await server_url_problem(issuer, mcp_url, resolver=self._resolver, ports=self._ports)
            if problem:
                raise OAuthError(msg("Address refused: {reason}", reason=problem))
            auth_meta = None
            for url in (well_known_urls(issuer, "oauth-authorization-server") + well_known_urls(issuer, "openid-configuration")
                        + [issuer.rstrip("/") + "/.well-known/openid-configuration"]):
                auth_meta = await self._guarded_json(client, url, mcp_url)
                if auth_meta:
                    break
        if not auth_meta:
            raise OAuthError(msg("The server does not publish how to sign in (no authorization server metadata)"))
        if str(auth_meta.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
            raise OAuthError(msg("The authorization server's issuer does not match: {issuer}", issuer=str(auth_meta.get("issuer"))))
        if "S256" not in (auth_meta.get("code_challenge_methods_supported") or []):
            raise OAuthError(msg("The authorization server does not support PKCE with S256"))
        for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
            value = auth_meta.get(key)
            if key != "registration_endpoint" and not isinstance(value, str):
                raise OAuthError(msg("The authorization server metadata has no {field}", field=key))
            if isinstance(value, str):
                problem = await server_url_problem(value, mcp_url, resolver=self._resolver, ports=self._ports)
                if problem:
                    raise OAuthError(msg("Address refused: {reason}", reason=problem))
        scopes = (resource_meta or {}).get("scopes_supported") or []
        return {"resource": resource, "issuer": issuer, "authorization_endpoint": auth_meta["authorization_endpoint"],
                "token_endpoint": auth_meta["token_endpoint"], "registration_endpoint": auth_meta.get("registration_endpoint"),
                "scope": " ".join(s for s in scopes if isinstance(s, str))}

    async def _guarded_json(self, client, url: str, mcp_url: str) -> dict[str, Any] | None:
        problem = await server_url_problem(url, mcp_url, resolver=self._resolver, ports=self._ports)
        if problem:
            raise OAuthError(msg("Address refused: {reason}", reason=problem))
        try:
            return await self._get_json(client, url)
        except UrlRefused as exc:
            raise OAuthError(msg("Address refused: {reason}", reason=str(exc))) from exc

    async def _register(self, endpoint: str, redirect_uri: str, mcp_url: str) -> tuple[str, str]:
        async with self._client(mcp_url) as client:
            try:
                response = await client.post(endpoint, json={
                    "client_name": CLIENT_NAME, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"], "token_endpoint_auth_method": "none"})
            except UrlRefused as exc:
                raise OAuthError(msg("Address refused: {reason}", reason=str(exc))) from exc
            except Exception as exc:
                raise OAuthError(msg("Client registration failed: {error}", error=str(exc))) from exc
        if response.status_code not in (200, 201):
            raise OAuthError(msg("Client registration failed: {error}", error=f"HTTP {response.status_code}"))
        data = await self._json(response)
        if not isinstance(data.get("client_id"), str) or not data["client_id"]:
            raise OAuthError(msg("Client registration failed: {error}", error="no client_id"))
        return data["client_id"], str(data.get("client_secret") or "")

    # -------------------------------------------------------------- authorization

    def _prune(self) -> None:
        now = time.monotonic()
        for state in [s for s, flow in self._flows.items() if now - flow.created > FLOW_TTL_S]:
            del self._flows[state]
        while len(self._flows) >= MAX_PENDING_FLOWS:
            del self._flows[min(self._flows, key=lambda s: self._flows[s].created)]

    async def start(self, server: str, config: dict[str, Any], account: str, redirect_uri: str) -> str:
        """The authorization URL the owner's browser must open (the flow is remembered for FLOW_TTL_S)."""
        mcp_url = str(config.get("url") or "")
        if not uses_oauth(config) or not mcp_url:
            raise OAuthError(msg("This connector does not sign in with OAuth"))
        meta = await self.discover(mcp_url)
        oauth = config.get("oauth") or {}
        if isinstance(oauth.get("scope"), str) and oauth["scope"].strip():
            # A catalog entry that asks for less (e.g. Linear's documented read-only `read` scope): that scope is
            # requested instead of every scope the server lists (the server still decides what it grants)
            meta = {**meta, "scope": oauth["scope"].strip()}
        client_id, client_secret = str(oauth.get("client_id") or ""), str(oauth.get("client_secret") or "")
        if not client_id:
            if not meta.get("registration_endpoint"):
                raise OAuthError(msg("This server needs a client id: create one on the service and type it in the connector"))
            client_id, client_secret = await self._register(meta["registration_endpoint"], redirect_uri, mcp_url)
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(32)
        self._prune()
        self._flows[state] = PendingFlow(account, server, mcp_url, redirect_uri, verifier, client_id, client_secret,
                                         meta["token_endpoint"], meta["issuer"], meta["resource"], meta["scope"])
        return add_query(meta["authorization_endpoint"], {
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": meta["resource"],
            "scope": meta["scope"]})

    def start_direct(self, server: str, account: str, redirect_uri: str, *, authorization_endpoint: str,
                     token_endpoint: str, client_id: str, client_secret: str = "", scope: str = "",
                     params: dict[str, str] | None = None,
                     on_tokens: Callable[[dict[str, Any]], None]) -> str:
        """
        The same flow (S256 PKCE, single-use state bound to the account, FLOW_TTL_S) for a provider whose endpoints
        are KNOWN (the native connectors' catalogue: Google, Microsoft, Dropbox, Box, Salesforce), without discovery
        or registration: the owner's own client id. complete() then hands the token answer to `on_tokens` instead of
        the vault, and the client secret travels in the form (as the connectors' refresh sends it).
        """
        if not client_id:
            raise OAuthError(msg("This server needs a client id: create one on the service and type it in the connector"))
        for endpoint in (authorization_endpoint, token_endpoint):
            if not endpoint.startswith("https://"):
                raise OAuthError(msg("Address refused: {reason}", reason="https only"))
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(32)
        self._prune()
        self._flows[state] = PendingFlow(account, server, token_endpoint, redirect_uri, verifier, client_id,
                                         client_secret, token_endpoint, _origin(authorization_endpoint), "", scope,
                                         on_tokens=on_tokens, secret_in_body=True)
        return add_query(authorization_endpoint, {
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", "scope": scope, **(params or {})})

    def pending_server(self, state: str) -> str | None:
        flow = self._flows.get(state)
        return flow.server if flow else None

    async def complete(self, state: str, code: str, account: str, error: str = "") -> str:
        """
        Finishes the flow started with `state` by the same account: exchanges the code and stores the tokens.
        Returns the connector name. The state is consumed whatever happens (one attempt only).
        """
        flow = self._flows.pop(state or "", None)
        if flow is None or time.monotonic() - flow.created > FLOW_TTL_S:
            raise OAuthError(msg("This sign-in is unknown or expired: start it again"))
        if flow.account != account:
            logger.warning("MCP sign-in of %s completed by another account: refused", flow.server)
            raise OAuthError(msg("This sign-in was started by another account"))
        if error:
            raise OAuthError(msg("The sign-in was not completed: {error}", error=error[:200]))
        if not code:
            raise OAuthError(msg("The sign-in server sent no code"))
        tokens = await self._token_request(flow.token_endpoint, flow.mcp_url, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": flow.redirect_uri,
            "code_verifier": flow.verifier, "client_id": flow.client_id, "resource": flow.resource}, flow.client_secret,
            secret_in_body=flow.secret_in_body)
        if flow.on_tokens is not None:
            flow.on_tokens(tokens)
            return flow.server
        self._store(flow.account, flow.server, tokens, {
            "client_id": flow.client_id, "client_secret": flow.client_secret, "token_endpoint": flow.token_endpoint,
            "issuer": flow.issuer, "resource": flow.resource, "mcp_url": flow.mcp_url})
        return flow.server

    async def _token_request(self, endpoint: str, mcp_url: str, form: dict[str, str], client_secret: str,
                             secret_in_body: bool = False) -> dict[str, Any]:
        problem = await server_url_problem(endpoint, mcp_url, resolver=self._resolver, ports=self._ports)
        if problem:
            raise OAuthError(msg("Address refused: {reason}", reason=problem))
        auth = None
        if client_secret and secret_in_body:
            form = {**form, "client_secret": client_secret}
        elif client_secret:
            import httpx
            auth = httpx.BasicAuth(form["client_id"], client_secret)
        async with self._client(mcp_url) as client:
            try:
                response = await client.post(endpoint, data={k: v for k, v in form.items() if v},
                                             headers={"Accept": "application/json"}, auth=auth)
            except UrlRefused as exc:
                raise OAuthError(msg("Address refused: {reason}", reason=str(exc))) from exc
            except Exception as exc:
                raise OAuthError(msg("The token request failed: {error}", error=str(exc))) from exc
        data = await self._json(response)
        if response.status_code != 200 or not isinstance(data.get("access_token"), str):
            raise OAuthError(msg("The token request failed: {error}", error=str(data.get("error") or f"HTTP {response.status_code}")))
        if str(data.get("token_type", "bearer")).lower() != "bearer":
            raise OAuthError(msg("The token request failed: {error}", error="unsupported token type"))
        return data

    def _store(self, account: str, server: str, tokens: dict[str, Any], client: dict[str, Any],
               previous_refresh: str = "") -> None:
        expires_in = tokens.get("expires_in")
        record = {**client, "access_token": tokens["access_token"],
                  "refresh_token": str(tokens.get("refresh_token") or previous_refresh),
                  "expires_at": time.time() + float(expires_in) if isinstance(expires_in, (int, float)) and expires_in > 0 else 0,
                  "scope": str(tokens.get("scope") or "")}
        self.vault.put(account, server, record)

    # -------------------------------------------------------------- tokens in use

    def status(self, account: str, server: str, mcp_url: str) -> dict[str, Any]:
        record = self.vault.get(account, server)
        signed = bool(record and record.get("mcp_url") == mcp_url)
        return {"signed_in": signed, "expires_at": record.get("expires_at", 0) if signed else 0}

    def sign_out(self, account: str, server: str) -> bool:
        return self.vault.delete(account, server)

    async def access_token(self, account: str, server: str, mcp_url: str, force_refresh: bool = False) -> str | None:
        """
        A valid access token for `server`, refreshed when it is about to expire (or after a 401). None when there is no
        sign-in, or it was made for another address (the connector's address changed: sign in again).
        """
        record = self.vault.get(account, server)
        if not record or record.get("mcp_url") != mcp_url:
            return None
        expires_at = float(record.get("expires_at") or 0)
        due = force_refresh or (expires_at and expires_at - time.time() < REFRESH_MARGIN_S)
        if not due:
            return record["access_token"]
        if not record.get("refresh_token"):
            return None if force_refresh or expires_at <= time.time() else record["access_token"]
        lock = self._refresh_locks.setdefault(f"{account}\x00{server}", asyncio.Lock())
        async with lock:
            fresh = self.vault.get(account, server)
            if fresh and fresh.get("access_token") != record.get("access_token"):
                return fresh["access_token"]           # refreshed by a concurrent request
            try:
                tokens = await self._token_request(record["token_endpoint"], mcp_url, {
                    "grant_type": "refresh_token", "refresh_token": record["refresh_token"],
                    "client_id": record["client_id"], "resource": record.get("resource", "")}, record.get("client_secret", ""))
            except OAuthError as exc:
                logger.warning("MCP token of %s not refreshed: %s", server, exc)
                return None
            client = {k: record.get(k, "") for k in ("client_id", "client_secret", "token_endpoint", "issuer", "resource", "mcp_url")}
            self._store(account, server, tokens, client, previous_refresh=record["refresh_token"])
            return tokens["access_token"]


def bearer_auth(manager: McpOAuthManager, account: str, server: str, mcp_url: str):
    """
    httpx2 authentication of a connector: the Authorization header is added ONLY to requests for the origin of the
    MCP address the token was issued for; a 401 triggers one refresh and one retry.
    """
    import httpx2

    class _Bearer(httpx2.Auth):
        async def async_auth_flow(self, request):
            mine = same_origin(str(request.url), mcp_url)
            token = await manager.access_token(account, server, mcp_url) if mine else None
            if token:
                request.headers["Authorization"] = f"Bearer {token}"
            response = yield request
            if mine and response.status_code == 401:
                token = await manager.access_token(account, server, mcp_url, force_refresh=True)
                if token:
                    request.headers["Authorization"] = f"Bearer {token}"
                    yield request

    return _Bearer()


def build_mcp_oauth(data_dir: Path) -> McpOAuthManager:
    """The manager of the engine: tokens in data/mcp_oauth_tokens.json, master key like the other credentials."""
    from engine.integrations.channels.base import SecretStore
    keys = SecretStore(Path(data_dir) / "secrets", KEY_FILE, KEY_ENV_VAR)
    return McpOAuthManager(TokenVault(Path(data_dir) / "mcp_oauth_tokens.json", keys))
