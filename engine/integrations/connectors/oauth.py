"""
The sign-in button of the OAuth connectors (Settings > Connectors): Google, Microsoft 365, Dropbox, Box, and Salesforce
through a connected app.

The flow is McpOAuthManager's (engine/integrations/mcp_oauth.py start_direct / complete): authorization code with
PKCE S256, a single-use `state` bound to the account that started it and expiring after 10 minutes, the code sent
back by the interface (CarlEgid's own page is the redirect address). The endpoints and the scopes are the
catalogue's (spec.Auth oauth_authorize_url / oauth_token_url / oauth_scope; the write scopes only while the
connector's writes are on). The owner creates the OAuth client at the provider and types its client id (and secret
when the provider needs one); no client of CarlEgid's own is shipped.

What is kept is the refresh record the connectors already read (config.Credential): JSON {"client_id",
"client_secret", "refresh_token"} in data/secrets/connector_<name> (mode 600). The access token of the exchange is
not kept: the connector asks the token endpoint for a fresh one at its first call (rest.py), as it always did.
"""

from __future__ import annotations

import json
from typing import Any

from engine.core.i18n import msg
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.spec import ConnectorError, ConnectorSpec
from engine.integrations.mcp_oauth import McpOAuthManager, OAuthError

FLOW_PREFIX = "connector:"                 # the flow's name in the manager: never the name of an MCP server


def signs_in(spec: ConnectorSpec | None) -> bool:
    """A connector the sign-in button serves (its catalogue entry names both OAuth endpoints)."""
    return spec is not None and bool(spec.auth.oauth_authorize_url and spec.auth.oauth_token_url)


def scope_of(spec: ConnectorSpec, config: ServiceConfig) -> str:
    """The scopes asked: the read ones, and the write ones only while writes are on (never for a read-only entry)."""
    scopes = spec.auth.oauth_scope.split()
    if config.writes and not spec.read_only:
        scopes += [item for item in spec.auth.oauth_write_scope.split() if item not in scopes]
    return " ".join(scopes)


def connector_of_flow(server: str | None) -> str | None:
    return server[len(FLOW_PREFIX):] if server and server.startswith(FLOW_PREFIX) else None


def start(manager: McpOAuthManager, spec: ConnectorSpec, config: ServiceConfig, credential: Credential, account: str,
          redirect_uri: str, client_id: str, client_secret: str = "") -> str:
    """The provider's authorization address for the owner's browser (OAuthError when it cannot be built)."""
    if not signs_in(spec):
        raise OAuthError(msg("This connector does not sign in with OAuth"))
    try:
        authorize = config.oauth_endpoint(spec.auth.oauth_authorize_url)
        token = config.oauth_endpoint(spec.auth.oauth_token_url)
    except ConnectorError as exc:
        raise OAuthError(msg("Address refused: {reason}", reason=str(exc))) from None
    client_id, client_secret = client_id.strip(), client_secret.strip()

    def keep(tokens: dict[str, Any]) -> None:
        refresh = tokens.get("refresh_token")
        if not isinstance(refresh, str) or not refresh:
            raise OAuthError(msg("The service sent no refresh token: check that the OAuth client allows offline access"))
        credential.store.save(json.dumps({"client_id": client_id, "client_secret": client_secret,
                                          "refresh_token": refresh}))

    return manager.start_direct(FLOW_PREFIX + spec.name, account, redirect_uri, authorization_endpoint=authorize,
                                token_endpoint=token, client_id=client_id, client_secret=client_secret,
                                scope=scope_of(spec, config), params=dict(spec.auth.oauth_params), on_tokens=keep)
