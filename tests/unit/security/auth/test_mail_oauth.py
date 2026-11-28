"""
The OAuth2 (SASL XOAUTH2) login of the mail account, engine/security/auth/mail_oauth.py (owner 2026-10-29, CN-8):

  - the XOAUTH2 string is exactly Microsoft's documented example (and Google's format);
  - a fake IMAP server and a fake SMTP server on loopback check the exact wire: `AUTHENTICATE XOAUTH2` + the
    base64 answer to the "+" continuation, `AUTH XOAUTH2 <base64>`; a refused token gets the empty answer SASL asks
    for, ONE refresh and one retry; a second refusal is an error without the token;
  - the access token is refreshed before it expires (a fake clock), the rotated refresh token replaces the old one
    in data/secrets/email_oauth (mode 600), a refused refresh marks the sign-in "expired";
  - the password login is unchanged (LOGIN, the library's default TLS context), STARTTLS only on 587;
  - the doctor row: no row with a password, signed in / missing / expired with OAuth2.
No network: httpx.MockTransport plays the token endpoint, the mail servers listen on 127.0.0.1.
"""

from __future__ import annotations

import base64
import imaplib
import json
import smtplib
import socketserver
import stat
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from engine.core.settings.integrations import EmailSettings
from engine.security.auth import mail_oauth
from engine.security.auth.mail_oauth import MailAuthError, MailLogin, TokenKeeper

USER = "carlegid@contoso.onmicrosoft.com"
REFRESH = "refresh-secret-0123456789"
CLIENT_SECRET = "client-secret-0123456789"


def settings(**changes) -> EmailSettings:
    values = dict(address=USER, username=USER, auth="oauth2", oauth_provider="microsoft", oauth_tenant="common",
                  smtp_host="smtp.office365.com", smtp_port=587, imap_host="outlook.office365.com", imap_port=993)
    values.update(changes)
    return EmailSettings(**values)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class TokenEndpoint:
    """login.microsoftonline.com/{tenant}/oauth2/v2.0/token for refresh grants: access-1, access-2, ..."""

    def __init__(self, rotate: bool = False, refuse: bool = False):
        self.forms: list[dict] = []
        self.urls: list[str] = []
        self.rotate = rotate
        self.refuse = refuse

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.forms.append(form)
        if self.refuse:
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": f"bad {form['refresh_token']}"})
        body = {"access_token": f"access-{len(self.forms)}", "expires_in": 3600, "token_type": "Bearer"}
        if self.rotate:
            body["refresh_token"] = f"rotated-refresh-{len(self.forms)}"
        return httpx.Response(200, json=body)


def keeper_with(tmp_path, endpoint: TokenEndpoint, clock: Clock | None = None, secret: str = "") -> TokenKeeper:
    keeper = TokenKeeper(tmp_path / "secrets", transport=httpx.MockTransport(endpoint.handler), clock=clock or Clock())
    keeper.save({"provider": "microsoft", "tenant": "common", "client_id": "cid", "client_secret": secret,
                 "refresh_token": REFRESH})
    return keeper


# --------------------------------------------------------------------------- the SASL string

def test_the_xoauth2_string_is_microsofts_documented_example():
    # learn.microsoft.com "Authenticate an IMAP, POP or SMTP connection using OAuth", SASL XOAUTH2
    assert mail_oauth.xoauth2("test@contoso.onmicrosoft.com", "EwBAAl3BAAUFFpUAo7J3Ve0bjLBWZWCclRC3EoAA") == (
        "user=test@contoso.onmicrosoft.com\x01auth=Bearer EwBAAl3BAAUFFpUAo7J3Ve0bjLBWZWCclRC3EoAA\x01\x01")
    assert mail_oauth.encoded("test@contoso.onmicrosoft.com", "EwBAAl3BAAUFFpUAo7J3Ve0bjLBWZWCclRC3EoAA") == (
        "dXNlcj10ZXN0QGNvbnRvc28ub25taWNyb3NvZnQuY29tAWF1dGg9QmVhcmVy"
        "IEV3QkFBbDNCQUFVRkZwVUFvN0ozVmUwYmpMQldaV0NjbFJDM0VvQUEBAQ==")


def test_the_providers_endpoints_and_scopes():
    assert mail_oauth.endpoints(settings(oauth_tenant="consumers")) == (
        "https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize",
        "https://login.microsoftonline.com/consumers/oauth2/v2.0/token")
    assert mail_oauth.PROVIDERS["microsoft"].scope.split() == [
        "https://outlook.office.com/IMAP.AccessAsUser.All", "https://outlook.office.com/SMTP.Send", "offline_access"]
    assert mail_oauth.PROVIDERS["google"].scope == "https://mail.google.com/"
    assert mail_oauth.endpoints(settings(oauth_provider="google"))[1] == "https://oauth2.googleapis.com/token"
    for bad in ("../evil", "a/b", "x?y=1", "common#"):
        with pytest.raises(MailAuthError):
            mail_oauth.endpoints(settings(oauth_tenant=bad))
    with pytest.raises(MailAuthError):
        mail_oauth.provider_of(settings(oauth_provider="yahoo"))


def test_an_existing_account_keeps_the_password_login():
    assert EmailSettings().auth == "password" and not mail_oauth.uses_oauth(EmailSettings())
    assert mail_oauth.uses_oauth(settings())


# --------------------------------------------------------------------------- the fake mail servers

class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(handler_class, accepted: set[str]):
    lines: list[bytes] = []

    class Handler(handler_class):
        def setup(self):
            super().setup()
            self.lines, self.accepted = lines, accepted

    server = _Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, lines


class FakeImap(socketserver.StreamRequestHandler):
    """Just enough IMAP4rev1: CAPABILITY, AUTHENTICATE XOAUTH2 (with Google / Microsoft's error challenge), LOGIN."""

    def send(self, text: str) -> None:
        self.wfile.write(text.encode() + b"\r\n")

    def handle(self):
        self.send("* OK fake IMAP ready")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            self.lines.append(line.rstrip(b"\r\n"))
            tag, command, *rest = line.decode().rstrip("\r\n").split(" ")
            if command == "CAPABILITY":
                self.send("* CAPABILITY IMAP4rev1 AUTH=XOAUTH2")
                self.send(f"{tag} OK done")
            elif command == "AUTHENTICATE":
                self.send("+ ")
                answer = self.rfile.readline().rstrip(b"\r\n")
                self.lines.append(answer)
                if base64.b64decode(answer).decode() in self.accepted:
                    self.send(f"{tag} OK AUTHENTICATE completed.")
                else:
                    self.send("+ " + base64.b64encode(b'{"status":"401","schemes":"bearer"}').decode())
                    self.lines.append(self.rfile.readline().rstrip(b"\r\n"))       # the empty answer
                    self.send(f"{tag} NO AUTHENTICATE failed.")
            elif command == "LOGIN":
                self.send(f"{tag} OK LOGIN completed")
            elif command == "LOGOUT":
                self.send("* BYE")
                self.send(f"{tag} OK")
                return
            else:
                self.send(f"{tag} BAD unknown")


class FakeSmtp(socketserver.StreamRequestHandler):
    """EHLO, AUTH XOAUTH2 with an initial response (334 error challenge, then 535), QUIT."""

    def send(self, text: str) -> None:
        self.wfile.write(text.encode() + b"\r\n")

    def handle(self):
        self.send("220 fake ESMTP")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            self.lines.append(line.rstrip(b"\r\n"))
            words = line.decode().rstrip("\r\n").split(" ")
            verb = words[0].upper()
            if verb == "EHLO":
                self.send("250-fake")
                self.send("250 AUTH XOAUTH2")
            elif verb == "AUTH":
                if base64.b64decode(words[2]).decode() in self.accepted:
                    self.send("235 2.7.0 Authentication successful")
                else:
                    self.send("334 " + base64.b64encode(b'{"status":"400"}').decode())
                    self.lines.append(self.rfile.readline().rstrip(b"\r\n"))       # the empty answer
                    self.send("535 5.7.3 Authentication unsuccessful")
            elif verb == "QUIT":
                self.send("221 bye")
                return
            else:
                self.send("250 ok")


# --------------------------------------------------------------------------- IMAP and SMTP on the wire

def test_imap_authenticate_xoauth2_sends_the_exact_string(tmp_path):
    endpoint = TokenEndpoint()
    keeper = keeper_with(tmp_path, endpoint)
    server, lines = serve(FakeImap, {mail_oauth.xoauth2(USER, "access-1")})
    try:
        login = MailLogin(settings(), lambda: pytest.fail("no password with OAuth2"), keeper_=keeper).prepare()
        imap = imaplib.IMAP4("127.0.0.1", server.server_address[1], timeout=10)
        login.imap(imap)
        assert imap.state == "AUTH"
        imap.logout()
    finally:
        server.shutdown()
        server.server_close()
    authenticate = next(line for line in lines if b" AUTHENTICATE " in line)
    assert authenticate.split(b" ", 1)[1] == b"AUTHENTICATE XOAUTH2"
    assert lines[lines.index(authenticate) + 1] == mail_oauth.encoded(USER, "access-1").encode()
    assert len(endpoint.forms) == 1


def test_a_refused_imap_token_is_refreshed_once_and_retried(tmp_path):
    endpoint = TokenEndpoint()
    keeper = keeper_with(tmp_path, endpoint)
    server, lines = serve(FakeImap, {mail_oauth.xoauth2(USER, "access-2")})          # the first token is refused
    try:
        login = MailLogin(settings(), lambda: "", keeper_=keeper).prepare()
        imap = imaplib.IMAP4("127.0.0.1", server.server_address[1], timeout=10)
        login.imap(imap)
        assert imap.state == "AUTH"
        imap.logout()
    finally:
        server.shutdown()
        server.server_close()
    answers = [line for line in lines if not line or not line[:1].isalnum() or line.startswith(b"dXNlcj")]
    assert answers == [mail_oauth.encoded(USER, "access-1").encode(), b"",               # refused: the empty answer
                       mail_oauth.encoded(USER, "access-2").encode()]
    assert len(endpoint.forms) == 2 and endpoint.forms[1]["grant_type"] == "refresh_token"


def test_a_second_imap_refusal_is_an_error_without_the_token(tmp_path):
    endpoint = TokenEndpoint()
    keeper = keeper_with(tmp_path, endpoint)
    server, _ = serve(FakeImap, set())
    try:
        login = MailLogin(settings(), lambda: "", keeper_=keeper).prepare()
        imap = imaplib.IMAP4("127.0.0.1", server.server_address[1], timeout=10)
        with pytest.raises(imaplib.IMAP4.error) as refused:
            login.imap(imap)
        imap.shutdown()
    finally:
        server.shutdown()
        server.server_close()
    text = str(refused.value)
    assert "AUTHENTICATE failed" in text
    assert "access-1" not in text and "access-2" not in text and REFRESH not in text
    assert len(endpoint.forms) == 2                                                    # one refresh, never a loop


def test_smtp_auth_xoauth2_and_one_retry_after_a_refusal(tmp_path):
    endpoint = TokenEndpoint()
    keeper = keeper_with(tmp_path, endpoint)
    server, lines = serve(FakeSmtp, {mail_oauth.xoauth2(USER, "access-2")})
    try:
        login = MailLogin(settings(), lambda: "", keeper_=keeper).prepare()
        smtp = smtplib.SMTP("127.0.0.1", server.server_address[1], timeout=10)
        login.smtp(smtp)
        smtp.quit()
    finally:
        server.shutdown()
        server.server_close()
    auths = [line for line in lines if line.upper().startswith(b"AUTH ")]
    assert auths == [b"AUTH XOAUTH2 " + mail_oauth.encoded(USER, "access-1").encode(),
                     b"AUTH XOAUTH2 " + mail_oauth.encoded(USER, "access-2").encode()]
    assert lines[lines.index(auths[0]) + 1] == b""                                     # the empty answer to 334


def test_a_second_smtp_refusal_is_an_error_without_the_token(tmp_path):
    keeper = keeper_with(tmp_path, TokenEndpoint())
    server, _ = serve(FakeSmtp, set())
    try:
        login = MailLogin(settings(), lambda: "", keeper_=keeper).prepare()
        smtp = smtplib.SMTP("127.0.0.1", server.server_address[1], timeout=10)
        with pytest.raises(smtplib.SMTPAuthenticationError) as refused:
            login.smtp(smtp)
        smtp.close()
    finally:
        server.shutdown()
        server.server_close()
    assert refused.value.smtp_code == 535
    assert "access-" not in str(refused.value) and REFRESH not in str(refused.value)


def test_the_password_login_is_unchanged(tmp_path):
    server, lines = serve(FakeImap, set())
    try:
        login = MailLogin(settings(auth="password", username="me"), lambda: "pw-1234567").prepare()
        assert login.ssl_context.verify_mode.name == "CERT_REQUIRED"                   # 2026-10-29: verified too
        imap = imaplib.IMAP4("127.0.0.1", server.server_address[1], timeout=10)
        login.imap(imap)
        imap.logout()
    finally:
        server.shutdown()
        server.server_close()
    assert any(line.endswith(b' LOGIN me "pw-1234567"') for line in lines)          # imaplib quotes the password
    assert not any(b"AUTHENTICATE" in line for line in lines)


def test_oauth_verifies_the_certificate_and_587_uses_starttls():
    from engine.tools.personal.email import starttls

    context = MailLogin(settings(), lambda: "").ssl_context
    assert context.verify_mode.name == "CERT_REQUIRED" and context.check_hostname
    assert starttls(settings()) and not starttls(settings(smtp_port=465))
    assert starttls(settings(smtp_port=2525, smtp_security="starttls"))
    assert not starttls(settings(smtp_security="ssl"))


def test_the_tools_send_through_starttls_with_xoauth2(tmp_path, monkeypatch):
    from engine.tools.personal import email as email_tools

    endpoint = TokenEndpoint()
    mail_oauth.install_keeper(keeper_with(tmp_path, endpoint))
    events: list = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            events.append(("connect", host, port))

        def starttls(self, context):
            events.append(("starttls", context.verify_mode.name))

        def auth(self, mechanism, answer, initial_response_ok):
            events.append(("auth", mechanism, answer()))

        def send_message(self, message):
            events.append(("send", message["To"]))

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(email_tools.smtplib, "SMTP", FakeSMTP)
    email_tools.send_email_sync(settings(), ["boss@example.com"], "s", "b", [], secrets_dir=tmp_path / "secrets")
    assert events == [("connect", "smtp.office365.com", 587), ("starttls", "CERT_REQUIRED"),
                      ("auth", "XOAUTH2", mail_oauth.xoauth2(USER, "access-1")), ("send", "boss@example.com")]


# --------------------------------------------------------------------------- the tokens

def test_the_access_token_is_kept_until_shortly_before_it_expires(tmp_path):
    clock = Clock()
    endpoint = TokenEndpoint(rotate=True)
    keeper = keeper_with(tmp_path, endpoint, clock, secret=CLIENT_SECRET)
    assert keeper.access_token(settings()) == "access-1"
    clock.now += 3600 - mail_oauth.REFRESH_MARGIN_S - 10
    assert keeper.access_token(settings()) == "access-1"                               # still valid: no request
    clock.now += 20
    assert keeper.access_token(settings()) == "access-2"                               # due: refreshed
    first, second = endpoint.forms
    assert endpoint.urls[0] == "https://login.microsoftonline.com/common/oauth2/v2.0/token"
    assert first == {"grant_type": "refresh_token", "refresh_token": REFRESH, "client_id": "cid",
                     "client_secret": CLIENT_SECRET, "scope": mail_oauth.PROVIDERS["microsoft"].scope}
    assert second["refresh_token"] == "rotated-refresh-1"                             # the rotated one was kept
    record = json.loads(keeper.path.read_text())
    assert record["refresh_token"] == "rotated-refresh-2"
    assert stat.S_IMODE(keeper.path.stat().st_mode) == 0o600


def test_a_refused_refresh_marks_the_sign_in_expired_and_names_no_secret(tmp_path):
    keeper = keeper_with(tmp_path, TokenEndpoint(refuse=True), secret=CLIENT_SECRET)
    assert keeper.status(settings())["state"] == "signed_in"
    with pytest.raises(MailAuthError) as refused:
        keeper.access_token(settings())
    assert "invalid_grant" in str(refused.value) and REFRESH not in str(refused.value)
    assert keeper.status(settings())["state"] == "expired"
    status = json.dumps(keeper.status(settings()))
    assert REFRESH not in status and CLIENT_SECRET not in status


def test_no_sign_in_is_refused_before_any_contact(tmp_path, monkeypatch):
    from engine.tools.personal import email as email_tools

    def no_connection(*args, **kwargs):
        raise AssertionError("a mail server was contacted")

    monkeypatch.setattr(email_tools.imaplib, "IMAP4_SSL", no_connection)
    monkeypatch.setattr(email_tools.smtplib, "SMTP", no_connection)
    with pytest.raises(MailAuthError, match="not signed in"):
        email_tools.read_inbox_sync(settings(), 5, "", secrets_dir=tmp_path / "nothing")
    with pytest.raises(MailAuthError, match="not signed in"):
        email_tools.send_email_sync(settings(), ["a@example.com"], "s", "b", [], secrets_dir=tmp_path / "nothing")


def test_a_record_for_another_provider_or_tenant_is_not_used(tmp_path):
    keeper = keeper_with(tmp_path, TokenEndpoint())
    assert keeper.status(settings(oauth_tenant="organizations"))["state"] == "mismatch"
    with pytest.raises(MailAuthError, match="another provider or tenant"):
        keeper.access_token(settings(oauth_provider="google"))


def test_scrub_removes_tokens_and_their_base64():
    text = f"refused access-xyz-123456 and {mail_oauth.encoded(USER, 'access-xyz-123456')}"
    assert mail_oauth.scrub(text, ["access-xyz-123456"]) == "refused [secret] and [secret]"


# --------------------------------------------------------------------------- the doctor

def test_the_doctor_row(tmp_path):
    from engine.maintenance.doctor_capabilities import mail_oauth_checks

    def services(email):
        return SimpleNamespace(settings=SimpleNamespace(email=email, paths=SimpleNamespace(data_dir=tmp_path)))

    assert mail_oauth_checks(services(EmailSettings())) == []                          # a password account: no row
    [missing] = mail_oauth_checks(services(settings()))
    assert missing["status"] == "warn" and "not signed in" in missing["detail"]
    keeper = keeper_with(tmp_path, TokenEndpoint(refuse=True))
    mail_oauth.install_keeper(keeper)
    [signed] = mail_oauth_checks(services(settings()))
    assert signed["status"] == "ok" and "signed in" in signed["detail"] and REFRESH not in json.dumps(signed)
    with pytest.raises(MailAuthError):
        keeper.access_token(settings())
    [expired] = mail_oauth_checks(services(settings()))
    assert expired["status"] == "warn" and "sign in again" in expired["detail"]
