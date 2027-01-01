"""
Settings > Connectors (owner only): the native connectors of engine/integrations/connectors, docs/CONNECTORS.md.

  GET    /api/connectors                      every catalogue entry with the owner's settings, its secret's source
                                              (env | file | none: never the value), the archived MCP entries with
                                              the one to use instead
  PUT    /api/connectors/{name}               {enabled?, url?, account?, writes?, permission?, verify_tls?, options?}
                                              saved in data/connectors.json and applied at once (the tool is
                                              registered again: on, off, writes, trusted reads)
  PUT    /api/connectors/{name}/secret        {secret}: the token or refresh record, written to
                                              data/secrets/connector_<name> (mode 600); never sent back
  DELETE /api/connectors/{name}/secret        removes that file (an environment variable, when set, still wins)
  POST   /api/connectors/{name}/oauth/start   {origin, client_id, client_secret?}: the provider's sign-in page (PKCE
                                              S256, state bound to this account); the browser comes back to this
                                              interface, which posts the answer to
  POST   /api/connectors/oauth/complete       {state, code, error?}: the code exchanged, the refresh record stored
                                              where the connector reads it
  POST   /api/connectors/openapi/preview      {url | text}: the operations of an OpenAPI specification (FEAT-5)
  POST   /api/connectors/openapi              {url | text, name, operations, base_url?}: the chosen ones as the
                                              connector api_<name> (off; its address saved), its row
  DELETE /api/connectors/openapi/{name}       an imported connector, its settings' tool and its saved secret

`permission: auto` is the connector's "trusted reads": its reads run without a dialog; every write keeps its dialog
on every call (ConnectorTool.always_confirm), and the owner's own agent.permissions entry for the tool wins.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.connectors import (ConnectorRemoved, ConnectorRow, Connectors, ConnectorSignedIn,
                                             ConnectorSignIn, OpenApiPreview)
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.i18n import msg
from engine.security.auth.access_policy import Access
from engine.core.service_views import McpAccess, McpTools, SettingsView, ToolCatalogue

router = APIRouter(prefix="/api/connectors", tags=["connectors"], dependencies=[Depends(require_owner)])

MAX_SECRET_CHARS = 16_384


class ConnectorBody(BaseModel):
    enabled: bool | None = None
    url: str | None = None
    account: str | None = None
    writes: bool | None = None
    permission: str | None = None          # ask | auto (trusted reads)
    verify_tls: bool | None = None
    options: dict[str, Any] | None = None


class SecretBody(BaseModel):
    secret: str


class SignInBody(BaseModel):
    origin: str                            # the interface's address as the browser sees it (location.origin)
    client_id: str
    client_secret: str = ""


class CompleteBody(BaseModel):
    state: str
    code: str = ""
    error: str = ""


class OpenApiSource(BaseModel):
    url: str = ""
    text: str = ""


class OpenApiImport(OpenApiSource):
    name: str
    operations: list[str]
    label: str = ""
    base_url: str = ""


async def _parsed(body: OpenApiSource) -> tuple[dict, str]:
    """(the parsed specification, where it came from); 400 naming why it cannot be read."""
    import asyncio

    from engine.integrations.connectors import openapi_import

    try:
        text = body.text if body.text.strip() else await openapi_import.fetch(body.url)
        document = await asyncio.to_thread(openapi_import.load_text, text)
        source = "" if body.text.strip() else body.url.strip()
        return await asyncio.to_thread(openapi_import.parse, document, source), source
    except openapi_import.ImportProblem as exc:
        raise HTTPException(status_code=400, detail=msg("The specification cannot be imported: {reason}",
                                                        reason=str(exc))) from None


def _spec(name: str):
    from engine.integrations.connectors import catalog

    spec = catalog.get(name)
    if spec is None:
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    return spec


def _applied(services: McpTools, name: str) -> dict:
    from engine.integrations.connectors import hub, panel

    hub.apply(services.tools, services.permissions, services.settings, name, services.tool_selector)
    return panel.one(services.settings, services.tools, name)


def _credential(services: SettingsView, name: str):
    from engine.integrations.connectors import hub
    from engine.integrations.connectors.config import Credential, ServiceConfig

    config = hub.configured(services.settings).get(name) or ServiceConfig(name=name)
    return config, Credential(config, hub.secrets_dir(services.settings))


@router.get("", **typed(Connectors))
async def list_connectors(services: ToolCatalogue = Depends(get_services)):
    from engine.integrations.connectors import panel

    return panel.view(services.settings, services.tools)


@router.post("/openapi/preview", **typed(OpenApiPreview))
async def preview_openapi(body: OpenApiSource):
    parsed, _ = await _parsed(body)
    keys = ("name", "summary", "method", "path", "write", "warning")
    return {**parsed, "operations": [{key: op[key] for key in keys} for op in parsed["operations"]]}


@router.post("/openapi", dependencies=[Depends(recent_sign_in)], **typed(ConnectorRow))
async def import_openapi(body: OpenApiImport, services: McpTools = Depends(get_services)):
    from engine.integrations.connectors import openapi_import, saved

    parsed, source = await _parsed(body)
    try:
        entry = openapi_import.record(parsed, body.name, body.operations, body.label, source)
        openapi_import.keep(services.settings, entry)
        address = body.base_url.strip() or entry["base_url"]
        if address:
            saved.save(services.settings, entry["name"], {"url": address})
    except (openapi_import.ImportProblem, ValueError) as exc:
        raise HTTPException(status_code=400, detail=msg("The specification cannot be imported: {reason}",
                                                        reason=str(exc))) from None
    return _applied(services, entry["name"])


@router.delete("/openapi/{name}", **typed(ConnectorRemoved))
async def remove_openapi(name: str, services: McpTools = Depends(get_services)):
    from engine.integrations.connectors import openapi_import

    spec = _spec(name)
    if spec.name not in openapi_import.records(services.settings):
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    _, credential = _credential(services, spec.name)
    services.tools.unregister(f"connector_{spec.name}")
    credential.store.delete()
    return {"removed": openapi_import.forget(services.settings, spec.name)}


@router.put("/{name}", **typed(ConnectorRow))
async def put_connector(name: str, body: ConnectorBody, services: McpTools = Depends(get_services)):
    from engine.integrations.connectors import saved

    spec = _spec(name)
    try:
        saved.save(services.settings, spec.name, body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    return _applied(services, spec.name)


@router.put("/{name}/secret", dependencies=[Depends(recent_sign_in)], **typed(ConnectorRow))
async def put_secret(name: str, body: SecretBody, services: McpTools = Depends(get_services)):
    spec = _spec(name)
    _, credential = _credential(services, spec.name)
    value = body.secret.strip()
    if not value or len(value) > MAX_SECRET_CHARS or any(ord(char) < 32 for char in value):
        raise HTTPException(status_code=400, detail=msg("This credential does not look valid"))
    try:
        credential.store.save(value)
    except (OSError, ValueError):                  # never the value, never the path's error text
        raise HTTPException(status_code=400, detail=msg("This credential does not look valid")) from None
    return _applied(services, spec.name)


@router.delete("/{name}/secret", dependencies=[Depends(recent_sign_in)], **typed(ConnectorRow))
async def delete_secret(name: str, services: McpTools = Depends(get_services)):
    spec = _spec(name)
    _, credential = _credential(services, spec.name)
    credential.store.delete()
    return _applied(services, spec.name)


@router.post("/{name}/oauth/start", dependencies=[Depends(recent_sign_in)], **typed(ConnectorSignIn))
async def start_sign_in(name: str, body: SignInBody, request: Request, access: Access = Depends(require_owner),
                        services: McpAccess = Depends(get_services)):
    from engine.api.routes.system.system import _redirect_uri
    from engine.integrations.connectors import oauth
    from engine.integrations.mcp_oauth import OAuthError, user_key

    spec = _spec(name)
    if not oauth.signs_in(spec) or services.mcp_oauth is None:
        raise HTTPException(status_code=404, detail=msg("This connector does not sign in with OAuth"))
    config, credential = _credential(services, spec.name)
    redirect = _redirect_uri(body.origin, request, services)
    try:
        url = oauth.start(services.mcp_oauth, spec, config, credential, user_key(access.user_id), redirect,
                          body.client_id, body.client_secret)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    return {"authorization_url": url, "redirect_uri": redirect}


@router.post("/oauth/complete", **typed(ConnectorSignedIn))
async def complete_sign_in(body: CompleteBody, access: Access = Depends(require_owner),
                           services: McpTools = Depends(get_services)):
    """Accepted only from the account that started the flow, once, within 10 minutes (mcp_oauth.complete)."""
    from engine.integrations.connectors import oauth
    from engine.integrations.mcp_oauth import OAuthError, user_key

    if services.mcp_oauth is None or oauth.connector_of_flow(services.mcp_oauth.pending_server(body.state)) is None:
        raise HTTPException(status_code=400, detail=msg("This sign-in is unknown or expired: start it again"))
    try:
        server = await services.mcp_oauth.complete(body.state, body.code, user_key(access.user_id), body.error)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    except (OSError, ValueError):                  # the secret file could not be written
        raise HTTPException(status_code=500, detail=msg("The sign-in could not be saved")) from None
    return {"connector": _applied(services, oauth.connector_of_flow(server))}
