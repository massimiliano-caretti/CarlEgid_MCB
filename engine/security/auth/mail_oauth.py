"""
OAuth2 (SASL XOAUTH2) sign-in of the mail account (`email` settings) for IMAP and SMTP: Microsoft (Outlook.com,
Microsoft 365) and Google (Gmail). Owner decision 2026-10-29 (TODO.md CN-8 question 2).

Why: Exchange Online refuses Basic authentication (a password) on IMAP and POP in every tenant, and SMTP AUTH
Basic is switched off by default for existing tenants at the end of December 2026 (new tenants created after that
have none), with a final removal date announced in the second half of 2027 (CN-8 2026-10-29:
https://learn.microsoft.com/en-us/exchange/clients-and-mobile-in-exchange-online/deprecation-of-basic-authentication-exchange-online
and Message Center MC786329, updated 2026-01-27: https://techcommunity.microsoft.com/blog/exchange/updated-exchange-online-smtp-auth-basic-authentication-deprecation-timeline/4489835).

The protocol (CN-8 2026-10-29:
https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth,
https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow,
https://developers.google.com/workspace/gmail/imap/xoauth2-protocol):

  - the authorization code flow with PKCE S256 of the Microsoft identity platform v2.0,
    https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize and /token, tenant `common` (work and personal
    accounts), `consumers` (Outlook.com only), `organizations` (Microsoft 365 only) or the tenant id / domain;
    scopes https://outlook.office.com/IMAP.AccessAsUser.All, https://outlook.office.com/SMTP.Send and
    offline_access (the refresh token); Google: https://mail.google.com/ with access_type=offline;
  - the SASL XOAUTH2 initial response "user=<address>^Aauth=Bearer <access token>^A^A" (^A = \\x01), base64:
    IMAP `AUTHENTICATE XOAUTH2`, SMTP `AUTH XOAUTH2`. On a failure the server sends an error challenge that the
    client answers with an empty line (both documents).

Settings (email section): `auth: password | oauth2` (default password: an existing account changes nothing),
`oauth_provider: microsoft | google`, `oauth_tenant` (Microsoft only, default common). The owner registers the app
(Entra ID: platform "Mobile and desktop applications" with the redirect address of CarlEgid's interface, no
secret; or "Web" with a client secret) and types its client id at the sign-in (engine/api/routes/integrations/
mail_oauth.py, the flow of engine/integrations/mcp_oauth.McpOAuthManager.start_direct).

What is kept: the refresh record JSON {"provider", "tenant", "client_id", "client_secret", "refresh_token"} in
data/secrets/email_oauth (mode 600, the layout of the connectors' secrets). The access token lives only in memory,
is refreshed REFRESH_MARGIN_S before it expires and once after the mail server refuses it; a rotated refresh token
replaces the old one. A refused refresh (invalid_grant) marks the record "refused": the doctor and the settings say
"sign in again". No secret is logged, sent to the model or left in an error text (scrub()).

TLS: every login, OAuth and password alike, verifies the server's certificate (engine/security/auth/mail_tls.py,
2026-10-29): neither the bearer token nor the password is sent to a server that did not prove its name; a private
certificate is trusted through `email.ca_file`.
"""

from __future__ import annotations

import base64
import imaplib
import json
import logging
import os
import re
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import msg

logger = logging.getLogger(__name__)

AUTH_PASSWORD = "password"
AUTH_OAUTH2 = "oauth2"
RECORD_FILE = "email_oauth"
REFRESH_MARGIN_S = 300                   # refreshed this long before the access token expires
DEFAULT_LIFETIME_S = 3000.0              # a token answer without expires_in
TOKEN_TIMEOUT_S = 30
TENANT = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")   # common | consumers | organizations | id | domain


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    authorize_url: str                   # {tenant} filled for Microsoft
    token_url: str
    scope: str
    params: dict[str, str] = field(default_factory=dict)
    refresh_scope: bool = False          # the scope sent again with a refresh (Microsoft: one resource per token)


PROVIDERS: dict[str, Provider] = {
    "microsoft": Provider(
        "microsoft", "Microsoft",
        "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        "https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send offline_access",
        refresh_scope=True),
    "google": Provider(
        "google", "Google",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "https://mail.google.com/",
        params={"access_type": "offline", "prompt": "consent"}),
}


class MailAuthError(RuntimeError):
    """The OAuth sign-in of the mail account cannot give a token (never carries a secret)."""


# --------------------------------------------------------------------------- settings

def uses_oauth(settings: Any) -> bool:
    return str(getattr(settings, "auth", AUTH_PASSWORD) or AUTH_PASSWORD).strip().lower() == AUTH_OAUTH2


def provider_of(settings: Any) -> Provider:
    name = str(getattr(settings, "oauth_provider", "microsoft") or "microsoft").strip().lower()
    provider = PROVIDERS.get(name)
    if provider is None:
        raise MailAuthError(msg("Unknown mail sign-in provider {name}: microsoft or google", name=name[:40]))
    return provider


def tenant_of(settings: Any) -> str:
    tenant = str(getattr(settings, "oauth_tenant", "common") or "common").strip()
    if not TENANT.match(tenant):
        raise MailAuthError(msg("The Microsoft tenant is not valid: common, consumers, organizations or the tenant id"))
    return tenant


def endpoints(settings: Any) -> tuple[str, str]:
    """(authorization endpoint, token endpoint) of the account's provider, https only."""
    provider = provider_of(settings)
    tenant = tenant_of(settings) if "{tenant}" in provider.authorize_url else ""
    return provider.authorize_url.format(tenant=tenant), provider.token_url.format(tenant=tenant)


def mail_user(settings: Any) -> str:
    return str(getattr(settings, "username", "") or getattr(settings, "address", "") or "")


def xoauth2(user: str, token: str) -> str:
    """The SASL XOAUTH2 initial client response before base64 (both providers' documents)."""
    return f"user={user}\x01auth=Bearer {token}\x01\x01"


def scrub(text: str, secrets: list[str]) -> str:
    """`text` without any of `secrets` (and without the base64 XOAUTH2 strings they make)."""
    for secret in sorted((s for s in secrets if s and len(s) >= 6), key=len, reverse=True):
        text = text.replace(secret, "[secret]")
    return re.sub(r"dXNlcj[A-Za-z0-9+/=]{16,}", "[secret]", text)   # base64 of "user=..."


# --------------------------------------------------------------------------- the refresh record and the tokens

class TokenKeeper:
    """The refresh record of one data/secrets folder and the access token in memory (thread-safe)."""

    def __init__(self, secrets_dir: Path, transport: Any = None, clock: Callable[[], float] = time.time):
        self.secrets_dir = Path(secrets_dir)
        self._transport = transport          # tests: an httpx.MockTransport plays the token endpoint
        self._clock = clock
        self._lock = threading.Lock()
        self._access: tuple[str, float, str] | None = None       # (token, expiry, refresh token it came from)

    @property
    def path(self) -> Path:
        return self.secrets_dir / RECORD_FILE

    # ------------------------------------------------------------------ the file

    def record(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("refresh_token"), str) or not data["refresh_token"]:
            return None
        return data

    def save(self, record: dict[str, Any]) -> None:
        from engine.core.platform.os_support import protect_secret_file

        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.secrets_dir, 0o700)
        temporary = self.secrets_dir / f".{RECORD_FILE}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        protect_secret_file(temporary)
        os.replace(temporary, self.path)
        with self._lock:
            self._access = None

    def delete(self) -> bool:
        with self._lock:
            self._access = None
        existed = self.path.is_file()
        self.path.unlink(missing_ok=True)
        return existed

    def keep_sign_in(self, settings: Any, tokens: dict[str, Any], client_id: str, client_secret: str) -> None:
        """The token answer of a completed sign-in: the refresh record saved, the access token kept in memory."""
        refresh = tokens.get("refresh_token")
        if not isinstance(refresh, str) or not refresh:
            raise MailAuthError(msg("The service sent no refresh token: check that the OAuth client allows offline access"))
        provider = provider_of(settings)
        record = {"provider": provider.name, "tenant": tenant_of(settings) if provider.name == "microsoft" else "",
                  "client_id": client_id, "client_secret": client_secret, "refresh_token": refresh}
        self.save(record)
        token = tokens.get("access_token")
        if isinstance(token, str) and token:
            with self._lock:
                self._access = (token, self._clock() + _lifetime(tokens), refresh)

    def secrets(self) -> list[str]:
        """Every secret this keeper holds (for scrub)."""
        record = self.record() or {}
        found = [str(record.get("refresh_token") or ""), str(record.get("client_secret") or "")]
        with self._lock:
            if self._access:
                found.append(self._access[0])
        return found

    # ------------------------------------------------------------------ status

    def status(self, settings: Any) -> dict[str, Any]:
        """For the settings and the doctor: never a secret. state: password | signed_in | missing | expired | mismatch."""
        if not uses_oauth(settings):
            return {"auth": AUTH_PASSWORD, "state": AUTH_PASSWORD, "provider": "", "label": "", "tenant": ""}
        try:
            provider = provider_of(settings)
            tenant = tenant_of(settings) if provider.name == "microsoft" else ""
        except MailAuthError as exc:
            return {"auth": AUTH_OAUTH2, "state": "invalid", "provider": "", "label": "", "tenant": "",
                    "problem": str(exc)}
        record = self.record()
        state = "missing"
        if record is not None:
            if record.get("provider") != provider.name or (tenant and record.get("tenant") != tenant):
                state = "mismatch"
            elif record.get("refused"):
                state = "expired"
            else:
                state = "signed_in"
        with self._lock:
            expires_at = self._access[1] if self._access and state == "signed_in" else 0
        return {"auth": AUTH_OAUTH2, "state": state, "provider": provider.name, "label": provider.label,
                "tenant": tenant, "account": mail_user(settings), "access_expires_at": expires_at}

    # ------------------------------------------------------------------ access tokens

    def access_token(self, settings: Any, force: bool = False) -> str:
        """A valid access token (refreshed when due, or always with `force`); MailAuthError when there is none."""
        provider = provider_of(settings)
        record = self.record()
        if record is None:
            raise MailAuthError(msg("The mail account is not signed in: Settings > Integrations > Sign in with {name}",
                                    name=provider.label))
        if record.get("provider") != provider.name or (provider.name == "microsoft"
                                                       and record.get("tenant") != tenant_of(settings)):
            raise MailAuthError(msg("The mail sign-in was made for another provider or tenant: sign in again"))
        with self._lock:
            access = self._access
            if (access and not force and access[2] == record["refresh_token"]
                    and access[1] - self._clock() > REFRESH_MARGIN_S):
                return access[0]
            return self._refresh(settings, provider, record)

    def _refresh(self, settings: Any, provider: Provider, record: dict[str, Any]) -> str:
        import httpx

        _, token_url = endpoints(settings)
        form = {"grant_type": "refresh_token", "refresh_token": record["refresh_token"],
                "client_id": str(record.get("client_id") or "")}
        if record.get("client_secret"):
            form["client_secret"] = str(record["client_secret"])
        if provider.refresh_scope:
            form["scope"] = provider.scope
        options: dict[str, Any] = {"follow_redirects": False, "timeout": TOKEN_TIMEOUT_S}
        if self._transport is not None:
            options["transport"] = self._transport
        try:
            with httpx.Client(**options) as client:
                response = client.post(token_url, data=form, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise MailAuthError(msg("The mail token could not be refreshed: {error}", error=type(exc).__name__)) from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        token = data.get("access_token")
        if response.status_code != 200 or not isinstance(token, str) or not token:
            reason = str(data.get("error") or f"HTTP {response.status_code}")[:60]
            if reason in ("invalid_grant", "interaction_required", "consent_required"):
                self._mark_refused(record)
            logger.warning("Mail OAuth token not refreshed (%s)", reason)              # the error code only
            raise MailAuthError(msg("The mail sign-in was refused ({reason}): sign in again", reason=reason))
        rotated = data.get("refresh_token")
        refresh = record["refresh_token"]
        if isinstance(rotated, str) and rotated and rotated != refresh:
            refresh = rotated                                                         # the old one is discarded
            self._write_quietly({**record, "refresh_token": rotated})
        self._access = (token, self._clock() + _lifetime(data), refresh)
        return token

    def _mark_refused(self, record: dict[str, Any]) -> None:
        self._access = None
        self._write_quietly({**record, "refused": True})

    def _write_quietly(self, record: dict[str, Any]) -> None:
        """Called under the lock: save() would take it again."""
        from engine.core.platform.os_support import protect_secret_file

        try:
            temporary = self.secrets_dir / f".{RECORD_FILE}.tmp"
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            protect_secret_file(temporary)
            os.replace(temporary, self.path)
        except OSError as exc:
            logger.warning("Mail OAuth record not updated: %s", type(exc).__name__)


def _lifetime(tokens: dict[str, Any]) -> float:
    value = tokens.get("expires_in")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return DEFAULT_LIFETIME_S
    return seconds if seconds > 0 else DEFAULT_LIFETIME_S


_KEEPERS: dict[str, TokenKeeper] = {}
_KEEPERS_LOCK = threading.Lock()


def default_secrets_dir() -> Path:
    from engine.core.settings import get_settings

    return Path(get_settings().paths.data_dir) / "secrets"


def keeper(secrets_dir: Path | None = None) -> TokenKeeper:
    """The one keeper of a secrets folder in this process (the access token is shared by the channel and tools)."""
    folder = Path(secrets_dir) if secrets_dir is not None else default_secrets_dir()
    key = str(folder.resolve())
    with _KEEPERS_LOCK:
        if key not in _KEEPERS:
            _KEEPERS[key] = TokenKeeper(folder)
        return _KEEPERS[key]


def install_keeper(found: TokenKeeper) -> None:
    """Tests: a keeper with a fake token endpoint for its folder."""
    with _KEEPERS_LOCK:
        _KEEPERS[str(found.secrets_dir.resolve())] = found


# --------------------------------------------------------------------------- the login on a connection

class MailLogin:
    """
    How one IMAP / SMTP connection signs in: the password (as before) or XOAUTH2 with one refresh and retry after a
    refusal. prepare() runs BEFORE any contact with the mail server (an account not configured is refused first).
    """

    def __init__(self, settings: Any, password: Callable[[], str], secrets_dir: Path | None = None,
                 keeper_: TokenKeeper | None = None, user: str | None = None):
        self.settings = settings
        # the password login keeps its user (`username`, as before); XOAUTH2 names the mailbox (username or address)
        self.user = user if user is not None else (mail_user(settings) if uses_oauth(settings)
                                                   else str(getattr(settings, "username", "") or ""))
        self.oauth = uses_oauth(settings)
        self._password_of = password
        self._secrets_dir = secrets_dir
        self._keeper = keeper_
        self._password = ""
        self._token = ""

    @property
    def keeper(self) -> TokenKeeper:
        if self._keeper is None:
            self._keeper = keeper(self._secrets_dir)
        return self._keeper

    def prepare(self) -> "MailLogin":
        if self.oauth:
            self._token = self.keeper.access_token(self.settings)
        else:
            self._password = self._password_of()
        return self

    @property
    def ssl_context(self) -> ssl.SSLContext:
        """The verifying context of every mail connection (mail_tls: system CAs + email.ca_file, CERT_REQUIRED)."""
        from engine.security.auth.mail_tls import mail_ssl_context

        return mail_ssl_context(self.settings)

    def scrub(self, text: str) -> str:
        return scrub(str(text), [self._token, self._password] + (self.keeper.secrets() if self.oauth else []))

    def _next_token(self) -> str:
        self._token = self.keeper.access_token(self.settings, force=True)
        return self._token

    def imap(self, imap: imaplib.IMAP4) -> None:
        user = self.user
        if not self.oauth:
            imap.login(user, self._password)
            return
        for attempt in range(2):
            token = self._token if attempt == 0 else self._next_token()
            answered = [False]

            def answer(_challenge: bytes, token=token, answered=answered) -> bytes:
                if answered[0]:
                    return b""                   # the server's error challenge: SASL wants an empty answer
                answered[0] = True
                return xoauth2(user, token).encode("utf-8")

            try:
                imap.authenticate("XOAUTH2", answer)
                return
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error as exc:
                if attempt:
                    raise imaplib.IMAP4.error(self.scrub(str(exc))) from None
                logger.info("IMAP XOAUTH2 refused: the token is refreshed once")

    def smtp(self, smtp: smtplib.SMTP) -> None:
        user = self.user
        if not self.oauth:
            smtp.login(user, self._password)
            return
        for attempt in range(2):
            token = self._token if attempt == 0 else self._next_token()

            def answer(challenge: bytes | None = None, token=token) -> str:
                return xoauth2(user, token) if challenge is None else ""   # an error challenge: an empty line

            try:
                smtp.auth("XOAUTH2", answer, initial_response_ok=True)
                return
            except smtplib.SMTPAuthenticationError as exc:
                if attempt:
                    detail = exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) \
                        else str(exc.smtp_error)
                    raise smtplib.SMTPAuthenticationError(exc.smtp_code, self.scrub(detail)) from None
                logger.info("SMTP XOAUTH2 refused: the token is refreshed once")


def encoded(user: str, token: str) -> str:
    """The base64 XOAUTH2 string as it travels on the wire (tests and documentation)."""
    return base64.b64encode(xoauth2(user, token).encode("utf-8")).decode("ascii")
