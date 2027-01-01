"""
Email as a channel (opt-in): write to CarlEgid's mailbox, CarlEgid answers by email.

Setup
  Uses the mail account of the `email` section of config/settings.yaml (IMAP + SMTP of CarlEgid's account; the
  password stays in the environment variable CHATBOT_EMAIL_PASSWORD, never in a file; with `auth: oauth2`, for
  Outlook.com / Microsoft 365 / Gmail, the OAuth sign-in of Settings > Integrations, engine/security/auth/
  mail_oauth.py). In Settings > Integrations choose the subject tag (default "[CarlEgid]") and optionally a dedicated address (e.g. a "+carlegid" alias of
  the same mailbox): only mails with the tag in the subject, or sent to that address, are looked at. Pair by
  sending a mail whose subject is the tag followed by the one-time code. From then on only mails FROM that address
  are answered, and only when the receiving server vouches for the sender: its Authentication-Results header must
  show DMARC pass or a DKIM pass aligned with the From address (a forged sender is ignored, and so is a mail with no
  Authentication-Results at all). channels.email.require_authentication: paired (default) = that rule once paired,
  the pairing mail itself is checked only when the header is there | always = the pairing mail too | if_present =
  the old rule (a mail without the header is accepted: only for a mail server that never adds it).

How it works
  IMAP polling made BY CarlEgid every poll_interval_s seconds (outgoing connection; nothing listens): only new mails
  (UID above the last one seen; the mails already in the box when the channel starts are never read), headers first,
  the full mail only for the ones addressed to CarlEgid; those are marked as read once handled. The answer is one
  reply by SMTP in the same thread (In-Reply-To / References), with the cards as text and the images and files of
  the answer attached. Voice notes and images sent as attachments go through speech-to-text / the vision pipeline.
"""

from __future__ import annotations

import asyncio
import email
import email.policy
import imaplib
import logging
import os
import re
import time
from email.utils import getaddresses, parseaddr
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.core.i18n import msg
from engine.core.settings import EmailSettings
from engine.integrations.channels.base import ChannelAdapter, ChannelApiError, Inbound, InboundFile, PeerState
from engine.integrations.channels.cards import render_cards
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

DEFAULT_TAG = "[CarlEgid]"
MAX_NEW_PER_POLL = 20
MAX_MAIL_BYTES = 25 * 1024 * 1024
MAX_ATTACHMENTS_BYTES = 20 * 1024 * 1024
IMAP_TIMEOUT_S = 60
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
QUOTE_HEADER = re.compile(
    r"^\s*(on|il|le|el|am|em|op|в|在|)\s.{0,200}(wrote|scritto|écrit|escribió|schrieb|escreveu|schreef|написал|写道|書きました)\s*:\s*$",
    re.IGNORECASE)
SEPARATORS = ("-----original message-----", "-------- messaggio originale --------", "________________________________")


def strip_quoted(text: str) -> str:
    """The new part of a reply: quoted lines and everything after "On ... wrote:" are dropped."""
    lines = []
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        if QUOTE_HEADER.match(line) or line.strip().lower() in SEPARATORS:
            break
        if line.lstrip().startswith(">"):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def without_tag(subject: str, tag: str) -> str:
    subject = re.sub(r"^\s*((re|fwd?|r|i|aw|sv|antw)\s*:\s*)+", "", subject or "", flags=re.IGNORECASE)
    return subject.replace(tag, " ").strip() if tag else subject.strip()


AUTH_METHOD = re.compile(r"\b(dmarc|dkim)\s*=\s*(\w+)([^;]*)")
DKIM_DOMAIN = re.compile(r"\bheader\.[di]\s*=\s*@?([^\s;()]+)")


def _aligned(signing_domain: str, from_domain: str) -> bool:
    """Relaxed DMARC alignment: the signing domain is the From domain or a parent of it (example.com signs a.example.com)."""
    signing, sender = signing_domain.strip(".").lower(), from_domain.strip(".").lower()
    return bool(signing and sender) and (sender == signing or sender.endswith("." + signing))


AUTH_ALWAYS, AUTH_PAIRED, AUTH_IF_PRESENT = "always", "paired", "if_present"


def authentication_required(policy: str, paired: bool) -> bool:
    """
    Whether a mail WITHOUT Authentication-Results is refused: always with "always", once the channel is paired with
    "paired" (the default; the old value "auto" means the same), never with "if_present".
    """
    policy = (policy or AUTH_PAIRED).strip().lower()
    if policy == AUTH_IF_PRESENT:
        return False
    return policy == AUTH_ALWAYS or paired


def authenticated(message: email.message.Message, policy: str = AUTH_IF_PRESENT, *, paired: bool = False) -> bool:
    """
    The topmost Authentication-Results (added by CarlEgid's own mail server) must show DMARC pass, or a DKIM pass
    whose signing domain is aligned with the From address. A DKIM pass alone proves only that SOME domain signed the
    mail: anybody can sign with their own domain and write the owner's address in From. A mail without the header is
    refused when authentication_required(policy, paired).
    """
    results = message.get_all("Authentication-Results") or []
    if not results:
        return not authentication_required(policy, paired)
    top = str(results[0]).lower()
    from_domain = parseaddr(str(message.get("From") or ""))[1].rpartition("@")[2]
    dkim_passed = False
    for method, result, properties in AUTH_METHOD.findall(top):
        if method == "dmarc":
            if result == "pass":
                return True
            if result == "fail":
                return False                       # the From domain's own policy says the mail is forged
        elif result == "pass":
            dkim_passed = True
            signer = DKIM_DOMAIN.search(properties)
            if signer and _aligned(signer.group(1).rpartition("@")[2], from_domain):
                return True
    # A DKIM pass that names no signing domain cannot be checked: kept as before (servers that omit header.d)
    return dkim_passed and not DKIM_DOMAIN.search(top)


def _imap_ok(typ: str, data: Any, what: str) -> Any:
    if typ != "OK":
        raise ChannelApiError(f"IMAP {what} failed: {data!r}"[:300])
    return data


class EmailTransport:
    """IMAP polling and SMTP sending with the account of the `email` settings (reuses engine/tools/personal/email.py)."""

    def __init__(self, settings: EmailSettings, secrets_dir: Path | None = None):
        self.settings = settings
        self.secrets_dir = secrets_dir

    def _login(self):
        """The account's login (password or OAuth2, engine/security/auth/mail_oauth.py), prepared."""
        from engine.tools.personal.email import mail_login
        try:
            return mail_login(self.settings, self.secrets_dir)
        except RuntimeError as exc:
            raise ChannelApiError(str(exc), fatal=True) from None

    def _connect(self, login):
        from engine.tools.personal.email import imap_connection
        return imap_connection(self.settings, login, IMAP_TIMEOUT_S)

    def check_sync(self) -> None:
        login = self._login()                     # not configured: refused before any contact with the mail server
        with self._connect(login) as imap:
            try:
                login.imap(imap)
            except imaplib.IMAP4.error as exc:
                raise ChannelApiError(f"IMAP login refused: {login.scrub(str(exc))}", fatal=True) from None
            except RuntimeError as exc:           # the OAuth token could not be refreshed
                raise ChannelApiError(str(exc), fatal=True) from None

    def fetch_sync(self, cursor: int, validity: str, wanted: Callable[[email.message.Message], bool]) -> tuple[list, str, int]:
        """(new mails addressed to CarlEgid as (uid, bytes), UIDVALIDITY, new cursor). Cursor 0: baseline only."""
        login = self._login()                     # not configured: refused before any contact with the mail server
        try:
            with self._connect(login) as imap:
                try:
                    login.imap(imap)
                except imaplib.IMAP4.error as exc:
                    raise ChannelApiError(f"IMAP login refused: {login.scrub(str(exc))}", fatal=True) from None
                except RuntimeError as exc:       # the OAuth token could not be refreshed
                    raise ChannelApiError(str(exc), fatal=True) from None
                data = _imap_ok(*imap.status("INBOX", "(UIDNEXT UIDVALIDITY)"), "status")
                text = data[0].decode() if isinstance(data[0], bytes) else str(data[0])
                current = (re.search(r"UIDVALIDITY (\d+)", text) or [None, ""])[1]
                uid_next = int((re.search(r"UIDNEXT (\d+)", text) or [None, "1"])[1])
                if not cursor or current != validity:
                    return [], current, max(0, uid_next - 1)           # start listening from now on
                _imap_ok(*imap.select("INBOX"), "select")
                found = _imap_ok(*imap.uid("search", None, f"UID {cursor + 1}:*"), "search")
                uids = sorted(int(u) for u in (found[0] or b"").split() if int(u) > cursor)[:MAX_NEW_PER_POLL]
                mails = []
                for uid in uids:
                    head = _imap_ok(*imap.uid("fetch", str(uid), "(BODY.PEEK[HEADER])"), "fetch")
                    raw_head = next((part[1] for part in head if isinstance(part, tuple)), b"")
                    if not wanted(email.message_from_bytes(raw_head, policy=email.policy.default)):
                        continue                                       # not for CarlEgid: never read in full
                    full = _imap_ok(*imap.uid("fetch", str(uid), "(RFC822.SIZE BODY.PEEK[])"), "fetch")
                    raw = next((part[1] for part in full if isinstance(part, tuple)), b"")
                    if raw and len(raw) <= MAX_MAIL_BYTES:
                        mails.append((uid, raw))
                return mails, current, max(uids) if uids else cursor
        except (OSError, imaplib.IMAP4.error) as exc:
            raise ChannelApiError(f"IMAP: {type(exc).__name__}: {exc}"[:300]) from None

    def mark_seen_sync(self, uids: list[int]) -> None:
        if not uids:
            return
        login = self._login()                     # not configured: refused before any contact with the mail server
        try:
            with self._connect(login) as imap:
                login.imap(imap)
                imap.select("INBOX")
                imap.uid("store", ",".join(str(u) for u in uids), "+FLAGS", "(\\Seen)")
        except (OSError, imaplib.IMAP4.error, RuntimeError) as exc:
            logger.info("Email channel: mails not marked as read: %s", login.scrub(str(exc)))

    def send_sync(self, to: str, subject: str, body: str, attachments: list[Path], headers: dict[str, str],
                  names: dict[Path, str]) -> None:
        from engine.tools.personal.email import send_email_sync
        try:
            send_email_sync(self.settings, [to], subject, body, attachments, headers=headers, attachment_names=names,
                            secrets_dir=self.secrets_dir)
        except Exception as exc:              # smtplib errors, network, missing password
            raise ChannelApiError(f"SMTP: {type(exc).__name__}: {exc}"[:300]) from None

    async def check(self) -> None:
        await asyncio.to_thread(self.check_sync)

    async def fetch(self, cursor: int, validity: str, wanted) -> tuple[list, str, int]:
        return await asyncio.to_thread(self.fetch_sync, cursor, validity, wanted)

    async def mark_seen(self, uids: list[int]) -> None:
        await asyncio.to_thread(self.mark_seen_sync, uids)

    async def send(self, to: str, subject: str, body: str, attachments: list[Path], headers: dict[str, str],
                   names: dict[Path, str]) -> None:
        await asyncio.to_thread(self.send_sync, to, subject, body, attachments, headers, names)


class EmailChannel(ChannelAdapter):
    name = "email"
    label = "Email"
    message_limit = 100_000
    supports_files = True
    max_file_bytes = MAX_ATTACHMENTS_BYTES

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 transport_factory: Callable[[EmailSettings], EmailTransport] | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], Any] = asyncio.sleep):
        super().__init__(services, runner, clock)
        self._transport_factory = transport_factory or (lambda settings: EmailTransport(settings, self.secrets_dir()))
        self._transport: EmailTransport | None = None
        self._sleep = sleep
        self._last_poll = 0.0
        self._threads: dict[str, tuple[str, str]] = {}      # address -> (Message-ID, subject) of the last mail

    @property
    def settings(self) -> EmailSettings:
        return self._services.settings.email

    def tag(self, state: PeerState | None = None) -> str:
        state = state or self.load_state()
        return str(state.options.get("subject_tag") or self.config.get("subject_tag") or DEFAULT_TAG)

    def alias(self, state: PeerState | None = None) -> str:
        state = state or self.load_state()
        return str(state.options.get("alias") or "").lower()

    def secrets_dir(self) -> Path | None:
        paths = getattr(getattr(self._services, "settings", None), "paths", None)
        return Path(paths.data_dir) / "secrets" if getattr(paths, "data_dir", None) else None

    def availability(self) -> tuple[bool, str]:
        from engine.security.auth import mail_oauth

        settings = self.settings
        if not (settings.username and settings.imap_host and settings.smtp_host):
            return False, "email_not_configured"
        if mail_oauth.uses_oauth(settings):
            state = mail_oauth.keeper(self.secrets_dir()).status(settings)["state"]
            return (True, "") if state == "signed_in" else (False, "email_oauth_missing")
        if not os.environ.get(settings.password_env_var, ""):
            return False, "email_password_missing"
        return True, ""

    def configured(self) -> bool:
        return bool(self.load_state().options.get("subject_tag"))

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        return {"account_name": self.settings.address or self.settings.username, "password_env_var": self.settings.password_env_var,
                "mail_auth": "oauth2" if getattr(self.settings, "auth", "") == "oauth2" else "password",
                "options": {"subject_tag": self.tag(state), "alias": self.alias(state)}}

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        tag = str(options.get("subject_tag") or DEFAULT_TAG).strip()
        alias = str(options.get("alias") or "").strip().lower()
        if not 3 <= len(tag) <= 40 or not re.search(r"\w", tag):
            raise ValueError(msg("The subject tag must be 3 to 40 characters, e.g. [CarlEgid]"))
        if alias and not EMAIL.match(alias):
            raise ValueError(msg("The dedicated address is not a valid email address"))
        available, reason = self.availability()
        if not available and reason == "email_oauth_missing":
            raise ValueError(msg("Sign in the mail account first: Settings > Integrations > Mail account sign-in"))
        if not available:
            raise ValueError(msg("Set the email account in config/settings.yaml (email section) and the password in the "
                                 "environment variable {name} first", name=self.settings.password_env_var))
        transport = self._transport_factory(self.settings)
        try:
            await transport.check()
        except ChannelApiError as exc:
            raise ValueError(msg("{channel} refused the credentials: {error}", channel=self.label, error=exc.description)) from None
        await self.stop()
        state = self.load_state()
        self.clear_peer(state)
        state.options = {"subject_tag": tag, "alias": alias}
        state.cursor, state.paired_at, state.enabled, state.last_error = "", "", False, ""
        self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.unpair()
        state = self.load_state()
        state.options, state.cursor = {}, ""
        self.save_state(state)

    async def open(self) -> None:
        self._transport = self._transport_factory(self.settings)

    async def close(self) -> None:
        self._transport = None

    def _addressed_to_carlegid(self, state: PeerState):
        tag, alias = self.tag(state), self.alias(state)

        def wanted(message: email.message.Message) -> bool:
            if tag and tag.lower() in str(message.get("Subject") or "").lower():
                return True
            if alias:
                recipients = getaddresses([str(v) for h in ("To", "Cc", "Delivered-To", "X-Original-To")
                                           for v in message.get_all(h) or []])
                return any(address.lower() == alias for _, address in recipients)
            return False
        return wanted

    async def fetch(self, state: PeerState) -> list:
        interval = max(15.0, float(self.config.get("poll_interval_s", 60)))
        wait = self._last_poll + interval - self._clock()
        if self._last_poll and wait > 0:
            await self._sleep(wait)
        self._last_poll = self._clock()
        cursor = int(state.cursor or 0)
        mails, validity, new_cursor = await self._transport.fetch(cursor, str(state.options.get("uidvalidity") or ""),
                                                                  self._addressed_to_carlegid(state))
        state = self.load_state()
        state.cursor = str(new_cursor)
        state.options = {**state.options, "uidvalidity": validity}
        self.save_state(state)
        return mails

    async def process_update(self, update: tuple[int, bytes]) -> None:
        uid, raw = update
        message = email.message_from_bytes(raw, policy=email.policy.default)
        state = self.load_state()
        sender = parseaddr(str(message.get("From") or ""))[1].lower()
        if not EMAIL.match(sender) or sender in (self.settings.address.lower(), self.settings.username.lower()):
            return
        policy = str(self.config.get("require_authentication", AUTH_PAIRED))
        if not authenticated(message, policy, paired=state.paired):
            if not message.get_all("Authentication-Results"):
                logger.warning("Email channel: a mail from %s carries no Authentication-Results (the mail server did "
                               "not check the sender) and was ignored; channels.email.require_authentication: "
                               "if_present accepts such mails", sender)
            else:
                logger.warning("Email channel: a mail from %s failed the DKIM/DMARC check and was ignored", sender)
            return
        subject = str(message.get("Subject") or "")
        body, files = self._content(message)
        rest = without_tag(subject, self.tag(state))
        inbound = Inbound(sender_id=sender, address=sender, text=strip_quoted(body) or rest,
                          sender_name=parseaddr(str(message.get("From") or ""))[0], files=files,
                          pairing_text=rest or (strip_quoted(body).splitlines() or [""])[0], raw=message)
        if state.paired and not self.is_owner(inbound, state) and not self.pairing_pending(state):
            return
        self._threads[sender] = (str(message.get("Message-ID") or ""), subject)
        await self.accept(inbound, state)
        if self._transport is not None:
            await self._transport.mark_seen([uid])

    @staticmethod
    def _content(message: email.message.EmailMessage) -> tuple[str, list[InboundFile]]:
        body_part = message.get_body(preferencelist=("plain", "html"))
        body = ""
        if body_part is not None:
            try:
                body = body_part.get_content()
            except (LookupError, ValueError):
                body = ""
            if body_part.get_content_type() == "text/html":
                body = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", "", body))
        files = []
        for part in message.iter_attachments():
            data = part.get_payload(decode=True) or b""
            if not data or len(data) > MAX_ATTACHMENTS_BYTES:
                continue
            files.append(InboundFile(str(part.get_filename() or "attachment")[:120], part.get_content_type(),
                                     _constant(data), len(data)))
        return body, files

    def _reply_headers(self, address: str) -> tuple[str, dict[str, str]]:
        message_id, subject = self._threads.get(address, ("", ""))
        tag = self.tag()
        subject = subject or f"{tag} CarlEgid"
        if tag not in subject:
            subject = f"{tag} {subject}"
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        headers = {"In-Reply-To": message_id, "References": message_id} if message_id else {}
        return subject, headers

    async def send_text(self, address: Any, text: str) -> None:
        subject, headers = self._reply_headers(str(address))
        await self._transport.send(str(address), subject, text, [], headers, {})

    async def deliver(self, address: Any, answer: str, attachments: list[dict], report: bool = False) -> None:
        """One reply: the answer, its cards as text, its images and files attached (up to the size limit)."""
        texts, files = render_cards(attachments, files=True, max_file_bytes=self.max_file_bytes)
        total, paths, names = 0, [], {}
        for file in files:
            if total + file.size > self.max_file_bytes:
                texts.append(msg("{name} (open CarlEgid to see it)", name=file.name))
                continue
            total += file.size
            paths.append(file.path)
            names[file.path] = file.name
        body = "\n\n".join([answer, *texts])
        subject, headers = self._reply_headers(str(address))
        try:
            await self._transport.send(str(address), subject, body, paths, headers, names)
        except ChannelApiError as exc:
            self._record_error(exc.description)


def _constant(data: bytes):
    async def fetch() -> bytes:
        return data
    return fetch
