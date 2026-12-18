"""
The OAuth2 sign-in of the mail account (Settings > Integrations, owner only; engine/security/auth/mail_oauth.py):
Outlook.com and Microsoft 365 (Microsoft identity platform v2.0) or Gmail, for the email channel and the mail tools.

  GET    /api/email/oauth             the account's state: password | signed_in | missing | expired | mismatch
  POST   /api/email/oauth/start       {origin, client_id, client_secret?}: the provider's sign-in page (PKCE S256,
                                      single-use state bound to this account, 10 minutes); the browser comes back to
                                      the interface root, which posts the answer to
  POST   /api/email/oauth/complete    {state, code, error?}: the code exchanged, the refresh record written to
                                      data/secrets/email_oauth (mode 600); the access token stays in memory
  DELETE /api/email/oauth             sign out (the record removed)

The flow is McpOAuthManager.start_direct / complete (the connectors' sign-in of 2026-10-29); the flow's name is
FLOW_NAME, which neither the MCP nor the connector completion route accepts, and this route accepts only it.
No answer carries a token, a refresh token or the client secret.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.connectors import MailSignIn, MailSignInStatus
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.i18n import msg
from engine.security.auth.access_policy import Access
from engine.core.service_views import McpAccess, SettingsView

router = APIRouter(prefix="/api/email/oauth", tags=["email"], dependencies=[Depends(require_owner)])

FLOW_NAME = "mail-account:oauth"           # never the name of an MCP server nor of a connector flow ("connector:")
MAX_CLIENT_CHARS = 400


class MailSignInBody(BaseModel):
    origin: str                            # the interface's address as the browser sees it (location.origin)
    client_id: str
    client_secret: str = ""


class MailCompleteBody(BaseModel):
    state: str
    code: str = ""
    error: str = ""


def _keeper(services: SettingsView):
    from engine.security.auth import mail_oauth

    return mail_oauth.keeper(Path(services.settings.paths.data_dir) / "secrets")


def _status(services: SettingsView) -> dict:
    status = _keeper(services).status(services.settings.email)
    answer = {key: str(status.get(key) or "") for key in ("auth", "state", "provider", "label", "tenant")}
    if status.get("problem"):
        answer["problem"] = str(status["problem"])
    return answer


@router.get("", **typed(MailSignInStatus))
async def sign_in_status(services: SettingsView = Depends(get_services)):
    return _status(services)


@router.post("/start", dependencies=[Depends(recent_sign_in)], **typed(MailSignIn))
async def start_sign_in(body: MailSignInBody, request: Request, access: Access = Depends(require_owner),
                        services: McpAccess = Depends(get_services)):
    from engine.api.routes.system.system import _redirect_uri
    from engine.integrations.mcp_oauth import OAuthError, user_key
    from engine.security.auth import mail_oauth

    settings = services.settings.email
    if not mail_oauth.uses_oauth(settings):
        raise HTTPException(status_code=400, detail=msg("The mail account signs in with a password (email.auth)"))
    if services.mcp_oauth is None:
        raise HTTPException(status_code=404, detail=msg("This connector does not sign in with OAuth"))
    client_id, client_secret = body.client_id.strip(), body.client_secret.strip()
    if (not client_id or len(client_id) > MAX_CLIENT_CHARS or len(client_secret) > MAX_CLIENT_CHARS
            or any(ord(char) < 32 for char in client_id + client_secret)):
        raise HTTPException(status_code=400, detail=msg("Type the client id first"))
    try:
        provider = mail_oauth.provider_of(settings)
        authorize, token = mail_oauth.endpoints(settings)
    except mail_oauth.MailAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    redirect = _redirect_uri(body.origin, request, services)
    keeper = _keeper(services)

    def keep(tokens: dict) -> None:
        try:
            keeper.keep_sign_in(settings, tokens, client_id, client_secret)
        except mail_oauth.MailAuthError as exc:
            raise OAuthError(str(exc)) from None

    params = dict(provider.params)
    if mail_oauth.mail_user(settings):
        params["login_hint"] = mail_oauth.mail_user(settings)
    try:
        url = services.mcp_oauth.start_direct(FLOW_NAME, user_key(access.user_id), redirect,
                                              authorization_endpoint=authorize, token_endpoint=token,
                                              client_id=client_id, client_secret=client_secret,
                                              scope=provider.scope, params=params, on_tokens=keep)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    return {"authorization_url": url, "redirect_uri": redirect}


@router.post("/complete", **typed(MailSignInStatus))
async def complete_sign_in(body: MailCompleteBody, access: Access = Depends(require_owner),
                           services: McpAccess = Depends(get_services)):
    """Accepted only from the account that started the flow, once, within 10 minutes (mcp_oauth.complete)."""
    from engine.integrations.mcp_oauth import OAuthError, user_key

    if services.mcp_oauth is None or services.mcp_oauth.pending_server(body.state) != FLOW_NAME:
        raise HTTPException(status_code=400, detail=msg("This sign-in is unknown or expired: start it again"))
    try:
        await services.mcp_oauth.complete(body.state, body.code, user_key(access.user_id), body.error)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    except (OSError, ValueError):                  # the secret file could not be written
        raise HTTPException(status_code=500, detail=msg("The sign-in could not be saved")) from None
    return _status(services)


@router.delete("", dependencies=[Depends(recent_sign_in)], **typed(MailSignInStatus))
async def sign_out(services: SettingsView = Depends(get_services)):
    _keeper(services).delete()
    return _status(services)
