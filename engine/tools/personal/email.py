"""
Email tools (IMAP to read, SMTP to send).

Credentials are NOT in the code: host and user are in settings.yaml
(email section), the password in an environment variable (Gmail needs
an "app password"), or, with `auth: oauth2` (Outlook.com, Microsoft 365,
Gmail), the OAuth sign-in of engine/security/auth/mail_oauth.py (SASL
XOAUTH2). Sending and reading always ask for permission.
"""

from __future__ import annotations

import asyncio
import email
import html
import imaplib
import mimetypes
import os
import re
import smtplib
from email.header import decode_header, make_header
from email.message import EmailMessage
from pathlib import Path

from engine.core.i18n import msg
from engine.core.settings import EmailSettings
from engine.security.auth import mail_tls
from engine.security.auth.mail_oauth import MailLogin
from engine.tools.framework.base import Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.receipts import message_sent
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView


def _password(settings: EmailSettings) -> str:
    password = os.environ.get(settings.password_env_var, "")
    if not password:
        raise RuntimeError(
            f"Email not configured: set the environment variable {settings.password_env_var} "
            "and the 'email' section of config/settings.yaml"
        )
    return password


IMAP_TIMEOUT_S = 60
SMTP_TIMEOUT_S = 60
DEFAULT_READ_COUNT = 5
MAX_READ_COUNT = 50


def address_list(value) -> list[str]:
    """Recipients / attachments given as a list or as one comma-separated string (never split into letters)."""
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = [str(item) for item in value if item is not None]
    else:
        items = [str(value)] if value else []
    return [item.strip() for item in items if item.strip()]


def _decode(value: str | None) -> str:
    return str(make_header(decode_header(value))) if value else ""


def _part_text(part: email.message.Message) -> str:
    payload = part.get_payload(decode=True) or b""
    try:
        return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    except LookupError:                                   # an unknown charset name in the header
        return payload.decode("utf-8", errors="replace")


def html_to_text(markup: str) -> str:
    """Readable text of an HTML-only email: scripts/styles dropped, tags removed, entities decoded, blank runs folded."""
    text = re.sub(r"(?is)<(script|style|head)\b.*?</\1\s*>", " ", markup)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6])\s*>", "\n", text)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _plain_body(message: email.message.Message) -> str:
    """The text/plain body; an HTML-only email (newsletters, most invoices) as text instead of "(no plain text)"."""
    parts = list(message.walk()) if message.is_multipart() else [message]
    bodies = [part for part in parts if not part.get_filename()]
    for part in bodies:
        if part.get_content_type() == "text/plain":
            return _part_text(part)
    for part in bodies:
        if part.get_content_type() == "text/html":
            return html_to_text(_part_text(part))
    return "(no plain text)"


def one_line(value: str) -> str:
    """A header value on one line: a line break in a subject or an address would be a header injection (and
    EmailMessage refuses it with an exception)."""
    return " ".join(str(value or "").split())


# ---------------------------------------------------------------------------
# Synchronous operations (run in a thread)
# ---------------------------------------------------------------------------

def send_email_sync(settings: EmailSettings, to: list[str], subject: str, body: str, attachments: list[Path],
                    headers: dict[str, str] | None = None, attachment_names: dict[Path, str] | None = None,
                    secrets_dir: Path | None = None) -> dict:
    """
    headers: extra headers (In-Reply-To / References of the email channel); attachment_names: display names.
    Returns the recipients the server refused ({address: (code, reason)}; {} = all accepted).
    """
    message = EmailMessage()
    message["From"] = settings.address or settings.username
    message["To"] = ", ".join(one_line(address) for address in to)
    message["Subject"] = one_line(subject)
    for name, value in (headers or {}).items():
        message[name] = value
    message.set_content(body)
    for path in attachments:
        filename = (attachment_names or {}).get(path) or path.name
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        major, minor = mime.split("/", 1)
        message.add_attachment(path.read_bytes(), maintype=major, subtype=minor, filename=filename)
    login = mail_login(settings, secrets_dir)    # not configured: refused before any contact with the mail server
    with smtp_connection(settings, login) as smtp:
        login.smtp(smtp)
        refused = smtp.send_message(message)
    return refused if isinstance(refused, dict) else {}


def mail_login(settings: EmailSettings, secrets_dir: Path | None = None) -> MailLogin:
    """The account's login (password or OAuth2), prepared: RuntimeError when it is not configured or signed in."""
    return MailLogin(settings, lambda: _password(settings), secrets_dir).prepare()


def starttls(settings: EmailSettings) -> bool:
    """Whether SMTP starts in clear text and upgrades with STARTTLS (port 587, Microsoft's smtp.office365.com)."""
    security = str(getattr(settings, "smtp_security", "auto") or "auto").lower()
    return security == "starttls" or (security == "auto" and int(settings.smtp_port) == 587)


def smtp_connection(settings: EmailSettings, login: MailLogin) -> smtplib.SMTP:
    """The SMTP connection: TLS from the start (465, as before) or STARTTLS; the certificate is always verified
    (engine/security/auth/mail_tls.py, email.ca_file for a private certificate)."""
    if starttls(settings):
        return mail_tls.smtp_starttls(settings.smtp_host, settings.smtp_port, settings, SMTP_TIMEOUT_S,
                                      login.ssl_context)
    return mail_tls.smtp_ssl(settings.smtp_host, settings.smtp_port, settings, SMTP_TIMEOUT_S, login.ssl_context)


def imap_connection(settings: EmailSettings, login: MailLogin, timeout: float = IMAP_TIMEOUT_S) -> imaplib.IMAP4_SSL:
    """An IMAP connection over verified TLS, not yet signed in (login.imap does it)."""
    return mail_tls.imap_ssl(settings.imap_host, settings.imap_port, settings, timeout, login.ssl_context)


def read_inbox_sync(settings: EmailSettings, count: int, search: str, secrets_dir: Path | None = None) -> str:
    login = mail_login(settings, secrets_dir)    # not configured: refused before any contact with the mail server
    with imap_connection(settings, login) as imap:
        login.imap(imap)
        imap.select("INBOX", readonly=True)
        criteria = f'(OR SUBJECT "{search}" FROM "{search}")' if search else "ALL"
        if criteria.isascii():
            _, data = imap.search(None, criteria)
        else:                                             # "perché", "Müller": the search needs the UTF-8 charset
            _, data = imap.search("UTF-8", criteria.encode("utf-8"))
        ids = data[0].split()[-count:]
        summaries = []
        for message_id in reversed(ids):
            _, fetched = imap.fetch(message_id, "(RFC822)")
            message = email.message_from_bytes(fetched[0][1])
            summaries.append(
                f"From: {_decode(message['From'])}\nDate: {message['Date']}\nSubject: {_decode(message['Subject'])}\n"
                f"{_plain_body(message)[:1500].strip()}"
            )
        return "\n\n=====\n\n".join(summaries) or "No emails found."


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _oauth_folder(context: ToolContext) -> dict:
    """{"secrets_dir": data/secrets of the running engine} for an OAuth2 account (where its sign-in is kept); {} for
    a password account, whose call stays as before."""
    from engine.security.auth.mail_oauth import uses_oauth

    settings = getattr(context.services, "settings", None)
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    if not data_dir or not uses_oauth(getattr(settings, "email", None)):
        return {}
    return {"secrets_dir": Path(data_dir) / "secrets"}


class SendEmailTool(Tool):
    name = "send_email"
    path_scope = "file_read"
    path_arguments = ("attachments",)                   # a relative path starts from the open project / working folder
    group = "email"
    # A relative attachment path starts from the open project / working folder (path_base)
    description = "Sends a plain-text email from the user's configured account."
    input_schema = {
        "type": "object",
        "properties": {
            "to": {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "Recipients"},
            "subject": {"type": "string", "description": "Subject"},
            "body": {"type": "string", "description": "Text"},
            "attachments": {"type": "array", "items": {"type": "string"}, "description": "File paths"},
        },
        "required": ["to", "subject", "body"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        recipients = ", ".join(address_list(arguments.get("to")))
        attachments = ", ".join(address_list(arguments.get("attachments")))
        if attachments:
            return msg("Send an email to {recipients}\nSubject: {subject}\nAttachments: {attachments}\n\n{body}",
                       recipients=recipients, subject=arguments.get("subject"), attachments=attachments,
                       body=arguments.get("body", ""))
        return msg("Send an email to {recipients}\nSubject: {subject}\nAttachments: none\n\n{body}",
                   recipients=recipients, subject=arguments.get("subject"), body=arguments.get("body", ""))

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        """The recipients: an email leaves this computer (engine/security/privacy/sensitive.py gate)."""
        return "email to " + (", ".join(address_list(arguments.get("to"))) or "?")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        recipients = address_list(arguments.get("to"))
        if not recipients:
            return ToolResult.failure("no recipient (to)")
        base = self.path_base(context)
        attachments = [resolve_target(p, base) for p in address_list(arguments.get("attachments"))]
        missing = [str(p) for p in attachments if not p.is_file()]
        if missing:
            return ToolResult.failure("attachments not found: " + ", ".join(missing))
        try:
            services: SettingsView = context.services
            refused = await asyncio.to_thread(
                send_email_sync, services.settings.email, recipients,
                str(arguments.get("subject", "")), str(arguments.get("body", "")), attachments,
                **_oauth_folder(context),
            )
        except (smtplib.SMTPException, OSError, RuntimeError, ValueError) as exc:
            return ToolResult.failure(f"email NOT sent: {type(exc).__name__}: {exc}")
        return ToolResult(f"Email sent to {', '.join(recipients)}",     # the server's own answer kept (SG-2)
                          receipts=[message_sent("email", recipients, refused=refused if isinstance(refused, dict) else None)])


class ReadEmailTool(Tool):
    name = "read_email"
    group = "email"
    # Read-only over IMAP (nothing marked), newest first, up to 1500 characters of each text body
    description = "Reads the latest emails of the user's inbox (optionally filtered by sender/subject)."
    input_schema = {
        "type": "object",
        "properties": {
            "count": {"type": "integer", "default": DEFAULT_READ_COUNT,
                      "description": f"How many (1-{MAX_READ_COUNT}, clamped)"},
            "search": {"type": "string", "description": "Text in sender or subject"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        count = arguments.get("count") or DEFAULT_READ_COUNT
        if arguments.get("search"):
            return msg("Read the latest {count} emails about '{search}'", count=count, search=arguments["search"])
        return msg("Read the latest {count} emails", count=count)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        # Inside an IMAP quoted string: a quote or a backslash would end it, a line break would start a new command
        search = re.sub(r"[\r\n]+", " ", re.sub(r'["\\]', "", str(arguments.get("search") or ""))).strip()
        try:
            count = max(1, min(int(arguments.get("count") or DEFAULT_READ_COUNT), MAX_READ_COUNT))
        except (TypeError, ValueError):
            count = DEFAULT_READ_COUNT
        services: SettingsView = context.services
        try:
            text = await asyncio.to_thread(read_inbox_sync, services.settings.email, count, search,
                                           **_oauth_folder(context))
        except (imaplib.IMAP4.error, OSError, RuntimeError) as exc:
            return ToolResult.failure(f"emails not read: {type(exc).__name__}: {exc}")
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))
