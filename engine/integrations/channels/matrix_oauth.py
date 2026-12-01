"""
Matrix sign-in through the homeserver's OAuth 2.0 API (Matrix 1.15+, served by the Matrix Authentication Service,
"MAS") and the renewal of an expiring access token with its refresh token (CN-8, owner decision 2026-12-01).

Why: a homeserver on MAS gives its OAuth sessions short-lived access tokens (minutes). Without a refresh token the
channel would stop at the first expiry. A token pasted from Element keeps working exactly as before: nothing here
runs for it.

The flow (spec.matrix.org client-server API, "OAuth 2.0 API", v1.15 and later; RFC 7591, RFC 8628, RFC 7009):
  1. discovery   GET /_matrix/client/v1/auth_metadata (then the unstable MSC2965 path of older servers): the
                 issuer's endpoints. A homeserver without them, or without device_authorization_endpoint, is told to
                 the owner (paste an access token instead).
  2. client      dynamic registration (RFC 7591) at registration_endpoint, a new one per sign-in as the spec asks: a
                 public native client (token_endpoint_auth_method "none") with the grant types device_code and
                 refresh_token and no redirect address. Its client_uri (https, required by the spec, shown on the
                 homeserver's consent page) is integrations.matrix.oauth_client_uri.
  3. device code POST device_authorization_endpoint with client_id and the scopes
                 "urn:matrix:client:api:* urn:matrix:client:device:<DEVICE>" (the msc2967 names on an unstable
                 server). The owner opens verification_uri(_complete) in any browser, checks the code and approves.
                 CarlEgid polls the token endpoint (grant_type urn:ietf:params:oauth:grant-type:device_code) no faster
                 than `interval` (slow_down adds 5 s) until the tokens, access_denied or expired_token.
  4. renewal     grant_type refresh_token at token_endpoint REFRESH_MARGIN_S before expires_in runs out, and once
                 after a 401 M_UNKNOWN_TOKEN. A rotated refresh token replaces the old one at once. A refused refresh
                 (invalid_grant) stops the channel with "sign in again".
  5. sign-out    "Forget" revokes the refresh token at revocation_endpoint (best effort) and deletes it.

What is kept: the refresh token in data/secrets/matrix_refresh_token (a SecretStore: mode 600, sealed at rest when
safety.seal_secrets is on, like every other secret), the access token where a pasted one lives
(matrix_access_token). Client id, endpoints, device id and the access token's expiry are not secrets: they live in
the channel's state (options["oauth"]). No token is logged or left in an error text.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import asdict, dataclass
from typing import Any

import httpx

from engine.core.platform.http_client import make_client

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
REFRESH_FILE_NAME = "matrix_refresh_token"
REFRESH_MARGIN_S = 60                     # renewed this long before the access token expires
SLOW_DOWN_S = 5                           # RFC 8628 3.5: every slow_down adds 5 seconds to the interval
DEFAULT_INTERVAL_S = 5                    # RFC 8628 3.2: the interval when the server gives none
DEVICE_ID_LENGTH = 10
METADATA_PATHS = (("/_matrix/client/v1/auth_metadata", True),
                  ("/_matrix/client/unstable/org.matrix.msc2965/auth_metadata", False))
SCOPE_PREFIX = {True: "urn:matrix:client:", False: "urn:matrix:org.matrix.msc2967.client:"}
REFUSED = frozenset({"invalid_grant", "invalid_client", "unauthorized_client", "access_denied", "expired_token"})
ENDPOINT_KEYS = ("token_endpoint", "registration_endpoint", "device_authorization_endpoint", "revocation_endpoint")


class MatrixAuthError(RuntimeError):
    """A failed OAuth call: `code` is the OAuth error code when the server sent one (invalid_grant...)."""

    def __init__(self, description: str, code: str = "", status_code: int = 0):
        super().__init__(description)
        self.description = description
        self.code = code
        self.status_code = status_code

    @property
    def refused(self) -> bool:
        """The grant itself was refused (sign in again), not a network or server hiccup."""
        return self.code in REFUSED


@dataclass
class OAuthSession:
    """The non-secret half of an OAuth session (state.options["oauth"])."""
    client_id: str
    token_endpoint: str
    revocation_endpoint: str = ""
    device_id: str = ""
    expires_at: float = 0.0               # when the access token expires (0 = unknown: renewed only after a 401)

    @classmethod
    def of(cls, options: dict | None) -> "OAuthSession | None":
        data = (options or {}).get("oauth")
        if not isinstance(data, dict) or not data.get("client_id") or not data.get("token_endpoint"):
            return None
        return cls(str(data["client_id"]), str(data["token_endpoint"]), str(data.get("revocation_endpoint") or ""),
                   str(data.get("device_id") or ""), float(data.get("expires_at") or 0))

    def as_option(self) -> dict:
        return asdict(self)

    def due(self, now: float) -> bool:
        return bool(self.expires_at) and now >= self.expires_at - REFRESH_MARGIN_S


def new_device_id() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(DEVICE_ID_LENGTH))


def expiry(tokens: dict, now: float) -> float:
    try:
        lifetime = float(tokens.get("expires_in") or 0)
    except (TypeError, ValueError):
        lifetime = 0.0
    return now + lifetime if lifetime > 0 else 0.0


def check_endpoints(metadata: dict, homeserver: str) -> bool:
    """The endpoints that receive a refresh token or a device code are https (RFC 8414 2: the issuer is https), so a
    token never travels in clear. Plain http only for a homeserver that is itself on http (a local test server)."""
    from urllib.parse import urlsplit

    allowed = ("https", "http") if urlsplit(homeserver).scheme == "http" else ("https",)
    for key in ENDPOINT_KEYS:
        value = str(metadata.get(key) or "")
        if value:
            parts = urlsplit(value)
            if parts.scheme not in allowed or not parts.hostname or parts.username or parts.password:
                return False
    return True


def check_client_uri(uri: str) -> str:
    """The spec's rule for client_uri: https, a host, no user or password. "" when it does not hold."""
    from urllib.parse import urlsplit

    uri = (uri or "").strip()
    parts = urlsplit(uri)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return ""
    return uri


class OAuthClient:
    """The HTTP calls of the flow (httpx; tests inject a transport). Tokens never reach an error text."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout_s: float = 30):
        self._http = make_client("online", timeout=timeout_s, transport=transport, follow_redirects=False)
        self._hidden: list[str] = []

    def hide(self, *values: str) -> None:
        self._hidden.extend(v for v in values if v)

    def scrub(self, text: str) -> str:
        for value in self._hidden:
            text = text.replace(value, "<token>")
        return text

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise MatrixAuthError(self.scrub(f"{type(exc).__name__}: {exc}")) from None

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def _error(self, response: httpx.Response) -> MatrixAuthError:
        body = self._json(response)
        code = str(body.get("error") or body.get("errcode") or "")
        detail = str(body.get("error_description") or body.get("error") or f"HTTP {response.status_code}")
        return MatrixAuthError(self.scrub(detail), code, response.status_code)

    async def metadata(self, homeserver: str) -> tuple[dict, bool]:
        """(the authorization server's metadata, stable API names): MatrixAuthError when the homeserver has none."""
        for path, stable in METADATA_PATHS:
            response = await self._send("GET", homeserver.rstrip("/") + path)
            if response.status_code == 200:
                body = self._json(response)
                if body.get("token_endpoint"):
                    if not check_endpoints(body, homeserver):
                        raise MatrixAuthError("the authorization server's endpoints are not https")
                    return body, stable
            elif response.status_code not in (400, 401, 404, 405):
                raise self._error(response)
        raise MatrixAuthError("no OAuth 2.0 API", "unsupported")

    async def register(self, metadata: dict, client_uri: str) -> str:
        """RFC 7591 dynamic registration of a public native client with the device code grant: its client_id."""
        endpoint = str(metadata.get("registration_endpoint") or "")
        if not endpoint:
            raise MatrixAuthError("no registration endpoint", "unsupported")
        body = {"client_name": "CarlEgid", "client_uri": client_uri, "application_type": "native",
                "token_endpoint_auth_method": "none", "grant_types": [DEVICE_GRANT, "refresh_token"],
                "response_types": []}
        response = await self._send("POST", endpoint, json=body)
        if response.status_code not in (200, 201):
            raise self._error(response)
        client_id = str(self._json(response).get("client_id") or "")
        if not client_id:
            raise MatrixAuthError("the registration returned no client_id")
        return client_id

    async def device_authorization(self, metadata: dict, client_id: str, device_id: str, stable: bool) -> dict:
        endpoint = str(metadata.get("device_authorization_endpoint") or "")
        if not endpoint:
            raise MatrixAuthError("no device authorization endpoint", "unsupported")
        prefix = SCOPE_PREFIX[stable]
        scope = f"{prefix}api:* {prefix}device:{device_id}"
        response = await self._send("POST", endpoint, data={"client_id": client_id, "scope": scope})
        if response.status_code != 200:
            raise self._error(response)
        grant = self._json(response)
        if not grant.get("device_code") or not grant.get("user_code") or not grant.get("verification_uri"):
            raise MatrixAuthError("incomplete device authorization answer")
        self.hide(str(grant["device_code"]))
        return grant

    async def token(self, endpoint: str, form: dict) -> dict:
        """One token request (device code poll or refresh): the token answer, or MatrixAuthError with its code."""
        self.hide(str(form.get("refresh_token") or ""), str(form.get("device_code") or ""))
        response = await self._send("POST", endpoint, data=form)
        if response.status_code != 200:
            raise self._error(response)
        tokens = self._json(response)
        if not tokens.get("access_token"):
            raise MatrixAuthError("the token answer holds no access token")
        self.hide(str(tokens["access_token"]), str(tokens.get("refresh_token") or ""))
        return tokens

    async def refresh(self, session: OAuthSession, refresh_token: str) -> dict:
        return await self.token(session.token_endpoint, {"grant_type": "refresh_token",
                                                         "refresh_token": refresh_token,
                                                         "client_id": session.client_id})

    async def revoke(self, session: OAuthSession, token: str, hint: str = "refresh_token") -> None:
        if not session.revocation_endpoint or not token:
            return
        self.hide(token)
        response = await self._send("POST", session.revocation_endpoint,
                                    data={"token": token, "token_type_hint": hint, "client_id": session.client_id})
        if response.status_code != 200:
            raise self._error(response)

    async def aclose(self) -> None:
        await self._http.aclose()
