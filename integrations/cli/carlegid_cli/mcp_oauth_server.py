"""
The public OAuth endpoints of `carlegid mcp-serve --http` (MCPP-C4), on the same origin as /mcp: the MCP authorization
spec (2025-06-18, 2025-11-25, kept by 2026-07-28) with CarlEgid's own small authorization server. The rules and the
state live in the engine (engine/integrations/mcp_authorization.py); every endpoint here only checks the HTTP shape
and relays to the owner-only routes /api/mcp-serve/oauth/* with the CLI's own engine sign-in. The OWNER's approval is
never relayed: it happens in CarlEgid's interface, where the owner is signed in (?mcp_approve=<id>).

Only while integrations.mcp_serve.http_oauth is on (off by default); API keys keep working beside it.

  GET  /.well-known/oauth-protected-resource[/mcp]   RFC 9728: resource = this server's /mcp as the client named it
                                                      (its Host, already checked), authorization_servers = [this
                                                      origin], scopes mcp:read / mcp:full, bearer in the header only
  GET  /.well-known/oauth-authorization-server       RFC 8414: issuer = this origin; code + PKCE S256 only; public
                                                      clients (token_endpoint_auth_method none); registration_endpoint
                                                      (RFC 7591) and revocation_endpoint (RFC 7009)
  GET  /authorize      the request checked by the engine, then 302 to the owner's approval page (or back to the client
                       with an error; a bad client or redirect URI gets a plain page, never a redirect)
  POST /register       application/json: a public client
  POST /token          application/x-www-form-urlencoded: authorization_code / refresh_token (Cache-Control no-store)
  POST /revoke         application/x-www-form-urlencoded: token (+ client_id)

A parameter sent twice is refused (RFC 6749 3.1). The `resource` a client names (RFC 8707) must be this server's own
/mcp; the token it gets is bound to it, and /mcp accepts an access token only for one of its own addresses
(audience). An access token is checked by the engine (introspection) and remembered at most 15 s and never past its
expiry, like an API key: a revoked grant stops within that time.
"""

from __future__ import annotations

import base64
import html
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, unquote

from carlegid_cli.client import EngineError

ENDPOINT = "/mcp"
PRM_PATH = "/.well-known/oauth-protected-resource"
AS_PATH = "/.well-known/oauth-authorization-server"
AUTHORIZE, TOKEN, REGISTER, REVOKE = "/authorize", "/token", "/register", "/revoke"
GET_PATHS = (PRM_PATH, PRM_PATH + ENDPOINT, AS_PATH, AUTHORIZE)
POST_PATHS = (TOKEN, REGISTER, REVOKE)
SCOPES = ("mcp:read", "mcp:full")
ACCESS_PREFIX = "gat_"
MAX_FORM_BYTES = 64 * 1024
FORM_TYPE = "application/x-www-form-urlencoded"
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
PAGE_HEADERS = {**NO_STORE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                "frame-ancestors 'none'", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff"}


class OAuthRefused(Exception):
    """An access token that does not open /mcp (unknown, expired, revoked, or bound to another resource)."""


@dataclass
class Answer:
    status: int
    body: Any = None                       # dict: JSON; str: an HTML page; None: no body
    headers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class TokenInfo:
    grant_id: str
    read_only: bool
    expires: float                         # wall-clock seconds


def _error(status: int, error: str, description: str) -> Answer:
    return Answer(status, {"error": error, "error_description": description}, dict(NO_STORE))


def _page(status: int, title: str, text: str, headers: dict | None = None) -> Answer:
    body = (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title></head>"
            f"<body style='font-family:sans-serif;max-width:40em;margin:3em auto'><h1>{html.escape(title)}</h1>"
            f"<p>{html.escape(text)}</p></body></html>")
    return Answer(status, body, {**PAGE_HEADERS, **(headers or {})})


def single_params(text: str) -> dict[str, str]:
    """The parameters of a query or form; ValueError when one is sent twice (RFC 6749 3.1)."""
    pairs = parse_qsl(text, keep_blank_values=True, max_num_fields=64)
    found: dict[str, str] = {}
    for name, value in pairs:
        if name in found:
            raise ValueError(f"the parameter {name} is sent more than once")
        found[name] = value
    return found


class OAuthEndpoints:
    """The OAuth side of one HTTP server (module docstring); `client` is the CLI's engine client."""

    def __init__(self, client: Any, public_url: str = ""):
        self.client = client
        self.public_url = public_url.strip().rstrip("/")

    # -- addresses ---------------------------------------------------------------------------------

    def base(self, host: str) -> str:
        return self.public_url or f"http://{host}"

    def resource(self, host: str) -> str:
        return self.base(host) + ENDPOINT

    def challenge(self, host: str, error: str = "") -> str:
        """The WWW-Authenticate of a 401 (RFC 9728 5.1: where the protected-resource metadata is)."""
        parts = [f'error="{error}"'] if error else []
        parts += [f'resource_metadata="{self.base(host)}{PRM_PATH}{ENDPOINT}"', f'scope="{" ".join(SCOPES)}"']
        return "Bearer " + ", ".join(parts)

    def protected_resource(self, host: str) -> dict:
        return {"resource": self.resource(host), "authorization_servers": [self.base(host)],
                "scopes_supported": list(SCOPES), "bearer_methods_supported": ["header"], "resource_name": "CarlEgid"}

    def authorization_server(self, host: str) -> dict:
        base = self.base(host)
        return {"issuer": base, "authorization_endpoint": base + AUTHORIZE, "token_endpoint": base + TOKEN,
                "registration_endpoint": base + REGISTER, "revocation_endpoint": base + REVOKE,
                "response_types_supported": ["code"], "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
                "revocation_endpoint_auth_methods_supported": ["none"], "scopes_supported": list(SCOPES)}

    # -- the endpoints -----------------------------------------------------------------------------

    def get(self, path: str, query: str, host: str, resources: set[str]) -> Answer:
        if path in (PRM_PATH, PRM_PATH + ENDPOINT):
            return Answer(200, self.protected_resource(host))
        if path == AS_PATH:
            return Answer(200, self.authorization_server(host))
        return self.authorize(query, host, resources)

    def post(self, path: str, content_type: str, raw: bytes, headers: Any, resources: set[str]) -> Answer:
        if path == REGISTER:
            if content_type != "application/json":
                return _error(400, "invalid_client_metadata", "send the registration as application/json")
            try:
                metadata = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return _error(400, "invalid_client_metadata", "the registration is not JSON")
            return self._relay("/api/mcp-serve/oauth/register", {"metadata": metadata})
        if content_type != FORM_TYPE:
            return _error(400, "invalid_request", f"send the request as {FORM_TYPE}")
        try:
            form = single_params(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            return _error(400, "invalid_request", str(exc) if isinstance(exc, ValueError) else "not UTF-8")
        basic = _basic_client(headers.get("Authorization"))
        if basic and form.setdefault("client_id", basic) != basic:
            return _error(400, "invalid_request", "two different client ids")
        if path == REVOKE:
            if not form.get("token"):
                return _error(400, "invalid_request", "token is required")
            answer = self._relay("/api/mcp-serve/oauth/revoke", {"token": form["token"],
                                                                 "client_id": form.get("client_id", "")})
            return Answer(200, {}, dict(NO_STORE)) if answer.status < 500 else answer
        if form.get("resource") and form["resource"] not in resources:
            return _error(400, "invalid_target", "the resource is not this server")
        return self._relay("/api/mcp-serve/oauth/token", {"form": form})

    def authorize(self, query: str, host: str, resources: set[str]) -> Answer:
        try:
            params = single_params(query)
        except ValueError as exc:
            return _page(400, "Authorization refused", str(exc))
        given = params.get("resource")
        resource = self.resource(host) if not given else (given if given in resources else "")
        try:
            answer = self.client.post("/api/mcp-serve/oauth/authorize", {"params": params, "resource": resource}) or {}
        except EngineError as exc:
            return _page(502, "CarlEgid's engine did not answer", exc.detail or "")
        location = str(answer.get("location") or "")
        if int(answer.get("status") or 0) == 302 and location:
            return _page(302, "Approval in CarlEgid", "Continue in CarlEgid to approve or deny this client.",
                         {"Location": location})
        body = answer.get("body") or {}
        return _page(int(answer.get("status") or 400), "Authorization refused",
                     str(body.get("error_description") or body.get("error") or "invalid request"))

    def _relay(self, path: str, body: dict) -> Answer:
        try:
            answer = self.client.post(path, body) or {}
        except EngineError as exc:
            return _error(503, "temporarily_unavailable", exc.detail or "CarlEgid's engine did not answer")
        return Answer(int(answer.get("status") or 500), answer.get("body") or {}, dict(NO_STORE))

    # -- the resource server's check ---------------------------------------------------------------

    def check(self, token: str, resources: set[str]) -> TokenInfo:
        """The grant of an access token that opens THIS server; OAuthRefused otherwise; EngineError passes up."""
        found = self.client.post("/api/mcp-serve/oauth/introspect", {"token": token}) or {}
        if found.get("active") is not True:
            raise OAuthRefused("The access token is unknown, expired or revoked")
        if str(found.get("resource") or "") not in resources:
            raise OAuthRefused("The access token was issued for another resource")
        return TokenInfo(str(found.get("grant_id") or ""), found.get("read_only") is not False,
                         float(found.get("exp") or 0))


def _basic_client(value: Any) -> str:
    """The client id of an "Authorization: Basic" header (RFC 6749 2.3.1; a public client's secret is empty)."""
    text = str(value or "")
    if text[:6].lower() != "basic ":
        return ""
    try:
        user = base64.b64decode(text[6:].strip(), validate=True).decode("utf-8").split(":", 1)[0]
    except (ValueError, UnicodeDecodeError):
        return ""
    return unquote(user)
