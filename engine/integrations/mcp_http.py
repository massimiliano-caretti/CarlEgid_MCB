"""
The HTTP transports of an MCP connector (engine/integrations/mcp_bridge.py open_transport).

  transport   "streamable-http" (the default, MCP 2025-03-26 and later) or "sse" (the legacy HTTP+SSE transport of
              MCP 2024-11-05: many servers of the Internet still speak only that; the official registry lists it
              as a remote type)
  headers     {name: value} sent with every request (an API key some free servers accept as "Authorization: Bearer
              ..." for higher limits, a tenant header...): stored 0600 with the connector (mcp_catalog
              McpConfigStore), never shown (masked()), never sent to another origin (they belong to the client of
              this server only), never logged; a value may name ${VARIABLE}s of the connector's own env and
              env_file (re-read at every connection, so a rotated token is picked up; the engine's environment is
              never read: it holds other secrets), e.g. "Authorization: Bearer ${GITHUB_TOKEN}"
Both use the client the MCP library would create (its timeouts, the headers, the auth), plus the SSRF guard on every
request (url_guard: owner-typed address, so private addresses are allowed but never CarlEgid's own ports or
link-local / metadata addresses) and, for a connector that signs in, the bearer token of its account. The address is
used as written.
DNS rebinding: the client's transport is pinned_http.httpx2_transport (the MCP library builds its clients with httpx2,
its own copy of httpx): every request, redirects included, is checked and connects to the address the guard checked,
the name kept in the Host header and in the TLS server name and certificate check, so a name whose DNS answer changes
after the check (e.g. to 169.254.169.254 or a host of the home network) never reaches it.
Environment proxy: when HTTP(S)_PROXY / ALL_PROXY (minus NO_PROXY) applies to the address, the client is the library's
own, which goes through the proxy as before (a client with its own transport would ignore it), with the guard as an
event hook on every request: the proxy resolves the name, so pinning means nothing there.
"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from typing import Any

TRANSPORTS = ("streamable-http", "sse")
FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "mcp-session-id",
                     "mcp-protocol-version"}
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def transport_of(config: dict) -> str:
    value = str(config.get("transport") or "streamable-http").strip().lower().replace("_", "-")
    return "sse" if value == "sse" else "streamable-http"


def _variables(config: dict) -> dict[str, str]:
    """The connector's own variables: its inline env, then its credentials file (read now)."""
    values = {str(key): str(value) for key, value in (config.get("env") or {}).items()}
    if config.get("env_file"):
        from engine.integrations.mcp_bridge import load_env_file
        values.update(load_env_file(config["env_file"]))
    return values


def _filled(value: str, variables: dict[str, str] | None, config: dict) -> str:
    """${NAME} replaced by the connector's variable; a name it does not have is a credentials error, never sent."""
    if "${" not in value:
        return value
    if variables is None:
        variables = _variables(config)

    def one(match: re.Match) -> str:
        name = match.group(1)
        if name not in variables:
            from engine.integrations.mcp_bridge import CredentialsFileError
            raise CredentialsFileError(f"header variable ${{{name}}} is not in the connector's env or env_file")
        return variables[name]

    return VARIABLE.sub(one, value)


def headers_of(config: dict) -> dict[str, str]:
    """The connector's own headers (the protocol's and the transport's are never overridden), their ${VARIABLE}s
    filled from its env / env_file."""
    headers = config.get("headers") or {}
    if not isinstance(headers, dict):
        return {}
    variables = _variables(config) if any("${" in str(value) for value in headers.values()) else None
    out = {}
    for name, value in headers.items():
        if not str(name).strip() or str(name).lower() in FORBIDDEN_HEADERS:
            continue
        filled = _filled(str(value), variables, config)
        if "\n" not in f"{name}{filled}" and "\r" not in f"{name}{filled}":
            out[str(name)] = filled
    return out


def client_factory(url: str):
    """The httpx2 client factory of the connector at `url` (the signature of the MCP library's
    create_mcp_http_client: headers, timeout, auth): pinned and checked (see the module docstring)."""
    from mcp.shared._httpx_utils import MCP_DEFAULT_SSE_READ_TIMEOUT, MCP_DEFAULT_TIMEOUT, create_mcp_http_client

    from engine.core.platform.pinned_http import environment_proxy, httpx2_transport
    from engine.security.guards.url_guard import checked_address, guard_hooks, problem_only, refusing

    async def check(address: str) -> tuple[str | None, str | None]:
        return await checked_address(address, allow_private=True)

    proxied = environment_proxy(url)

    def factory(headers=None, timeout=None, auth=None):
        if proxied:
            client = create_mcp_http_client(headers=headers, timeout=timeout, auth=auth)
            client.event_hooks = guard_hooks(problem_only(check))
            return client
        import httpx2

        options: dict[str, Any] = {
            "timeout": httpx2.Timeout(MCP_DEFAULT_TIMEOUT, read=MCP_DEFAULT_SSE_READ_TIMEOUT) if timeout is None else timeout,
            "transport": httpx2_transport(refusing(check))}
        if headers is not None:
            options["headers"] = headers
        if auth is not None:
            options["auth"] = auth
        return httpx2.AsyncClient(**options)

    return factory


@asynccontextmanager
async def http_transport(config: dict, oauth: Any = None, name: str = "", sign_in_status: str = "sign-in required"):
    from engine.integrations.mcp_bridge import oauth_account
    from engine.integrations.mcp_oauth import bearer_auth, uses_oauth

    url = str(config["url"])
    auth = None
    if uses_oauth(config):
        if oauth is None or not await oauth.access_token(oauth_account(config), name, url):
            raise PermissionError(sign_in_status)
        auth = bearer_auth(oauth, oauth_account(config), name, url)

    factory = client_factory(url)
    headers = headers_of(config) or None
    if transport_of(config) == "sse":
        from mcp.client.sse import sse_client

        async with sse_client(url, headers=headers, auth=auth, httpx_client_factory=factory) as streams:
            yield streams
        return
    from mcp.client.streamable_http import streamable_http_client

    async with factory(headers=headers, auth=auth) as client:
        async with streamable_http_client(url, http_client=client) as streams:
            yield streams


__all__ = ["TRANSPORTS", "client_factory", "headers_of", "http_transport", "transport_of"]
