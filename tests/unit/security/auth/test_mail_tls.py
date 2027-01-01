"""
Mail TLS (engine/security/auth/mail_tls.py, owner decision 2026-10-29): every IMAP / SMTP connection, password and
OAuth2 logins alike, verifies the server's certificate. Offline: loopback TLS servers with a self-signed certificate
generated here (cryptography); no real mail server is contacted.
"""

from __future__ import annotations

import datetime
import ipaddress
import socket
import ssl
import threading
from pathlib import Path

import pytest

cryptography = pytest.importorskip("cryptography")
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

from engine.core.settings import EmailSettings  # noqa: E402
from engine.security.auth import mail_tls  # noqa: E402
from engine.security.auth.mail_oauth import MailLogin  # noqa: E402

PASSWORD = "pw-Secret-98765"


def make_cert(folder: Path, names: list[str], label: str) -> tuple[Path, Path]:
    """A self-signed certificate (PEM) for these DNS names / IP addresses, and its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    alt = []
    for name in names:
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            alt.append(x509.DNSName(name))
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = folder / f"{label}.pem", folder / f"{label}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path


class Server:
    """A loopback mail server: IMAP over TLS, SMTP over TLS, or SMTP with STARTTLS. Records the lines it receives."""

    def __init__(self, cert: Path, key: Path, kind: str):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.kind = kind
        self.lines: list[str] = []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.listener.close()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            conn.settimeout(10)
            try:
                if self.kind == "imap":
                    self._imap(self.context.wrap_socket(conn, server_side=True))
                elif self.kind == "smtps":
                    self._smtp(self.context.wrap_socket(conn, server_side=True), tls=True)
                else:
                    self._smtp(conn, tls=False)
            except (OSError, ssl.SSLError, ValueError):
                pass
            finally:
                conn.close()

    def _lines(self, sock):
        stream = sock.makefile("rb")
        while True:
            line = stream.readline()
            if not line:
                return
            text = line.decode().rstrip("\r\n")
            self.lines.append(text)
            yield text

    def _imap(self, sock) -> None:
        sock.sendall(b"* OK IMAP4rev1 fake ready\r\n")
        for line in self._lines(sock):
            tag, command = (line.split(" ") + [""])[:2]
            command = command.upper()
            if command == "CAPABILITY":
                sock.sendall(b"* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n" + tag.encode() + b" OK done\r\n")
            elif command == "LOGOUT":
                sock.sendall(b"* BYE\r\n" + tag.encode() + b" OK bye\r\n")
                return
            else:
                sock.sendall(tag.encode() + b" OK done\r\n")

    def _smtp(self, sock, tls: bool) -> None:
        sock.sendall(b"220 fake ESMTP\r\n")
        stream = self._lines(sock)
        for line in stream:
            verb = line.split(" ")[0].upper()
            if verb in ("EHLO", "HELO"):
                extra = b"250 AUTH PLAIN\r\n" if tls else b"250 STARTTLS\r\n"
                sock.sendall(b"250-fake\r\n" + extra)
            elif verb == "STARTTLS" and not tls:
                sock.sendall(b"220 go ahead\r\n")
                self._smtp_after(self.context.wrap_socket(sock, server_side=True))
                return
            elif verb == "AUTH":
                sock.sendall(b"235 ok\r\n")
            elif verb == "QUIT":
                sock.sendall(b"221 bye\r\n")
                return
            else:
                sock.sendall(b"250 ok\r\n")

    def _smtp_after(self, sock) -> None:
        in_data = False
        for line in self._lines(sock):
            verb = line.split(" ")[0].upper()
            if in_data:
                if line == ".":
                    in_data = False
                    sock.sendall(b"250 queued\r\n")
            elif verb == "DATA":
                in_data = True
                sock.sendall(b"354 go on\r\n")
            elif verb in ("EHLO", "HELO"):
                sock.sendall(b"250-fake\r\n250 AUTH PLAIN\r\n")
            elif verb == "AUTH":
                sock.sendall(b"235 ok\r\n")
            elif verb == "QUIT":
                sock.sendall(b"221 bye\r\n")
                return
            else:
                sock.sendall(b"250 ok\r\n")


@pytest.fixture
def certs(tmp_path):
    good = make_cert(tmp_path, ["localhost", "127.0.0.1"], "loopback")
    other = make_cert(tmp_path, ["mail.example.test"], "other")
    return {"good": good, "other": other}


@pytest.fixture
def password(monkeypatch):
    monkeypatch.setenv("CARLEGID_TEST_MAIL_TLS_PW", PASSWORD)


def settings(port: int, ca_file: str = "", **extra) -> EmailSettings:
    return EmailSettings(username="me@example.test", address="me@example.test",
                         password_env_var="CARLEGID_TEST_MAIL_TLS_PW", imap_host="127.0.0.1", imap_port=port,
                         smtp_host="127.0.0.1", smtp_port=port, ca_file=ca_file, **extra)


def served(certs, which: str, kind: str):
    cert, key = certs[which]
    return Server(cert, key, kind)


def test_the_context_always_verifies(tmp_path, certs):
    context = mail_tls.mail_ssl_context(None)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    password_login = MailLogin(EmailSettings(), lambda: "x").ssl_context
    assert password_login.verify_mode == ssl.CERT_REQUIRED and password_login.check_hostname
    with pytest.raises(mail_tls.MailCertificateError, match="not found"):
        mail_tls.mail_ssl_context(EmailSettings(ca_file=str(tmp_path / "missing.pem")))
    junk = tmp_path / "junk.pem"
    junk.write_text("not a certificate")
    with pytest.raises(mail_tls.MailCertificateError, match="not a readable PEM"):
        mail_tls.mail_ssl_context(EmailSettings(ca_file=str(junk)))


def test_imap_password_login_refuses_a_self_signed_server_by_default(certs, password):
    from engine.tools.personal.email import imap_connection, mail_login, read_inbox_sync

    server = served(certs, "good", "imap")
    try:
        account = settings(server.port)
        with pytest.raises(mail_tls.MailCertificateError) as refused:
            imap_connection(account, mail_login(account))
        with pytest.raises(OSError):                       # the tool's path: an OSError the tool reports
            read_inbox_sync(account, 1, "")
    finally:
        server.close()
    text = str(refused.value)
    assert "127.0.0.1:" in text and "certificate not verified" in text and "email.ca_file" in text
    assert PASSWORD not in text
    assert not any("LOGIN" in line for line in server.lines)       # the password never left this computer


def test_imap_accepts_the_server_with_ca_file(certs, password):
    from engine.tools.personal.email import imap_connection, mail_login

    server = served(certs, "good", "imap")
    try:
        account = settings(server.port, ca_file=str(certs["good"][0]))
        login = mail_login(account)
        imap = imap_connection(account, login)
        login.imap(imap)
        imap.logout()
    finally:
        server.close()
    assert any(line.split(" ")[1].upper() == "LOGIN" and PASSWORD in line for line in server.lines)


def test_a_hostname_mismatch_is_refused_even_with_its_ca_file(certs, password):
    from engine.tools.personal.email import imap_connection, mail_login

    server = served(certs, "other", "imap")                      # a certificate for mail.example.test only
    try:
        account = settings(server.port, ca_file=str(certs["other"][0]))
        with pytest.raises(mail_tls.MailCertificateError) as refused:
            imap_connection(account, mail_login(account))
    finally:
        server.close()
    text = str(refused.value)
    assert "mismatch" in text.lower() or "doesn't match" in text.lower() or "not valid for" in text.lower()
    assert "also trusting email.ca_file" in text and PASSWORD not in text


def test_smtp_starttls_uses_the_verifying_context(certs, password):
    from engine.tools.personal.email import send_email_sync

    server = served(certs, "good", "starttls")
    try:
        account = settings(server.port, smtp_security="starttls")
        with pytest.raises(mail_tls.MailCertificateError) as refused:
            send_email_sync(account, ["you@example.test"], "subject", "body", [])
    finally:
        server.close()
    assert "certificate not verified" in str(refused.value) and PASSWORD not in str(refused.value)
    assert "STARTTLS" in [line.upper() for line in server.lines]
    assert not any(line.upper().startswith("AUTH") for line in server.lines)

    server = served(certs, "good", "starttls")
    try:
        account = settings(server.port, ca_file=str(certs["good"][0]), smtp_security="starttls")
        send_email_sync(account, ["you@example.test"], "subject", "body", [])
    finally:
        server.close()
    assert any(line.upper().startswith("AUTH PLAIN") for line in server.lines)


def test_smtp_tls_from_the_start_verifies(certs, password):
    from engine.tools.personal.email import mail_login, smtp_connection

    server = served(certs, "good", "smtps")
    try:
        account = settings(server.port, smtp_security="ssl")
        with pytest.raises(mail_tls.MailCertificateError) as refused:
            smtp_connection(account, mail_login(account))
    finally:
        server.close()
    assert PASSWORD not in str(refused.value)

    server = served(certs, "good", "smtps")
    try:
        account = settings(server.port, ca_file=str(certs["good"][0]), smtp_security="ssl")
        login = mail_login(account)
        smtp = smtp_connection(account, login)
        login.smtp(smtp)
        smtp.quit()
    finally:
        server.close()
    assert any(line.upper().startswith("AUTH PLAIN") for line in server.lines)


def test_the_knowledge_mailbox_verifies_too(certs):
    from engine.knowledge.mail_source import MailAccount, connect_imap

    server = served(certs, "good", "imap")
    try:
        with pytest.raises(mail_tls.MailCertificateError) as refused:
            connect_imap(MailAccount("127.0.0.1", server.port, "me", PASSWORD))
        imap = connect_imap(MailAccount("127.0.0.1", server.port, "me", PASSWORD, ca_file=str(certs["good"][0])))
        imap.logout()
    finally:
        server.close()
    assert PASSWORD not in str(refused.value)
    assert sum(1 for line in server.lines if " LOGIN " in line.upper()) == 1      # only the trusted connection

def test_the_knowledge_account_carries_ca_file(password):
    from engine.knowledge.mail_source import MailAccount

    account = MailAccount.from_settings(settings(993, ca_file="/etc/mail-ca.pem"))
    assert account.ca_file == "/etc/mail-ca.pem" and account.password == PASSWORD
    assert PASSWORD not in repr(account)


def test_the_doctor_row(tmp_path, certs):
    from types import SimpleNamespace

    from engine.maintenance.doctor_capabilities import mail_tls_checks

    def row(**values):
        found = mail_tls_checks(SimpleNamespace(settings=SimpleNamespace(email=EmailSettings(**values))))
        return found[0] if found else None

    assert row() is None                                           # no account configured: no row
    assert row(username="me")["status"] == "ok" and "system" in row(username="me")["detail"]
    custom = row(username="me", ca_file=str(certs["good"][0]))
    assert custom["status"] == "ok" and "email.ca_file" in custom["detail"]
    assert row(username="me", ca_file=str(tmp_path / "nope.pem"))["status"] == "warn"
    assert row(username="me", smtp_security="none")["status"] == "warn"
