"""
IMAP mailbox as a document source.

A mailbox source is a local mirror of the chosen IMAP folders: every mail becomes one .eml file in a folder of the
data directory (data/knowledge_mail/<source id>/), and that folder is indexed like any other with the EML extractor
(headers, text or HTML body, attachment names). Each refresh synchronises the mirror first:

  - only the chosen folders, opened read-only (EXAMINE) and read with BODY.PEEK: nothing is marked as read, moved
    or deleted on the server;
  - the newest MAX_MAILS_PER_FOLDER mails of each folder (by UID), each at most MAX_MAIL_BYTES;
  - mails that left the folder (or a folder whose UIDVALIDITY changed) are removed from the mirror, so the index
    follows the mailbox;
  - the account is the one of the `email` settings; the password comes from its environment variable, never stored
    (or, with `auth: oauth2`, the OAuth sign-in of engine/security/auth/mail_oauth.py: SASL XOAUTH2).

The files of the mirror are flat ("<folder>__<uidvalidity>_<uid>.eml"): the data directory is excluded from folder
scans, so sub-folders would be skipped. Mails are external content: the document guard, the secret redaction and the
semi-trusted fencing of the documents apply to them as to any other file.
"""

from __future__ import annotations

import hashlib
import imaplib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from engine.core.atomic_write import atomic_write

logger = logging.getLogger(__name__)

MAX_MAILS_PER_FOLDER = 2000
MAX_MAIL_BYTES = 10 * 1024 * 1024
IMAP_TIMEOUT_S = 60
FETCH_BATCH = 50
MAIL_SUFFIX = ".eml"
LIST_PATTERN = re.compile(r'\((?P<flags>[^)]*)\)\s+(?:"(?P<sep>[^"]*)"|NIL)\s+(?P<name>.+)$')


class MailSourceError(Exception):
    pass


@dataclass(frozen=True)
class MailAccount:
    host: str
    port: int
    username: str
    password: str = field(repr=False)        # never in a repr (a log line, a traceback)
    # auth: oauth2 (engine/security/auth/mail_oauth.py): the settings and the secrets folder of the sign-in
    oauth_settings: Any = field(default=None, compare=False, repr=False)
    secrets_dir: Path | None = field(default=None, compare=False, repr=False)
    ca_file: str = ""                  # email.ca_file: a private certificate trusted besides the system's (mail_tls)

    @classmethod
    def from_settings(cls, email_settings, secrets_dir: Path | None = None) -> "MailAccount":
        """The account of the `email` settings; MailSourceError when it is not configured."""
        import os

        from engine.security.auth import mail_oauth, mail_tls

        host = str(getattr(email_settings, "imap_host", "") or "")
        username = str(getattr(email_settings, "username", "") or getattr(email_settings, "address", "") or "")
        port = int(getattr(email_settings, "imap_port", 993) or 993)
        if not host or not username:
            raise MailSourceError("Email not configured: fill the 'email' section of config/settings.yaml")
        if mail_oauth.uses_oauth(email_settings):
            return cls(host, port, username, "", oauth_settings=email_settings, secrets_dir=secrets_dir,
                       ca_file=mail_tls.ca_file(email_settings))
        variable = str(getattr(email_settings, "password_env_var", "") or "")
        password = os.environ.get(variable, "") if variable else ""
        if not password:
            raise MailSourceError(f"Email password missing: set the environment variable {variable}")
        return cls(host, port, username, password, ca_file=mail_tls.ca_file(email_settings))


def connect_imap(account: MailAccount):
    """A logged-in IMAP connection over verified TLS (the default connector; tests pass their own)."""
    from engine.security.auth.mail_tls import imap_ssl

    if account.oauth_settings is not None:
        return _connect_oauth(account)
    imap = imap_ssl(account.host, account.port, account, IMAP_TIMEOUT_S)
    try:
        imap.login(account.username, account.password)
    except imaplib.IMAP4.error as exc:
        imap.logout()
        raise MailSourceError(f"IMAP login refused: {exc}") from None
    return imap


def _connect_oauth(account: MailAccount):
    """XOAUTH2 (the token asked before any contact with the mail server), the certificate verified."""
    from engine.security.auth.mail_oauth import MailLogin
    from engine.security.auth.mail_tls import imap_ssl

    login = MailLogin(account.oauth_settings, lambda: "", account.secrets_dir, user=account.username)
    try:
        login.prepare()
    except RuntimeError as exc:
        raise MailSourceError(str(exc)) from None
    imap = imap_ssl(account.host, account.port, account.oauth_settings, IMAP_TIMEOUT_S, login.ssl_context)
    try:
        login.imap(imap)
    except (imaplib.IMAP4.error, RuntimeError) as exc:
        imap.logout()
        raise MailSourceError(f"IMAP login refused: {login.scrub(str(exc))}") from None
    return imap


def _ok(result, what: str):
    typ, data = result
    if typ != "OK":
        raise MailSourceError(f"IMAP {what} failed: {data!r}"[:300])
    return data


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _decode_folder_name(raw: str) -> str:
    name = raw.strip()
    if name.startswith('"') and name.endswith('"'):
        name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return name


def folder_slug(folder: str, others: Iterable[str] = ()) -> str:
    """
    A file-name-safe, stable prefix of a folder ("[Gmail]/Sent Mail" -> "Gmail_Sent_Mail"). others: the other
    folders synced with it; when one of them gets the same prefix ("Work/A" and "Work_A"), a folder whose name was
    changed by the slug gets a short hash of its name, so their mails never overwrite each other.
    """
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", folder).strip("._-")[:60] or "folder"
    if slug != folder and any(other != folder and folder_slug(other) == slug for other in others):
        slug = f"{slug}_{hashlib.sha1(folder.encode('utf-8')).hexdigest()[:8]}"
    return slug


def list_folders(account: MailAccount, connect: Callable = connect_imap) -> list[str]:
    """The selectable folders of the mailbox, as the server names them."""
    imap = connect(account)
    try:
        folders = []
        for line in _ok(imap.list(), "list") or []:
            text = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
            match = LIST_PATTERN.match(text)
            if not match or "\\noselect" in match.group("flags").lower():
                continue
            folders.append(_decode_folder_name(match.group("name")))
        return sorted(set(folders), key=lambda name: (name.upper() != "INBOX", name.lower()))
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def _uid_validity(imap, folder: str) -> str:
    data = _ok(imap.status(_quote(folder), "(UIDVALIDITY)"), "status")
    text = data[0].decode() if isinstance(data[0], bytes) else str(data[0])
    found = re.search(r"UIDVALIDITY (\d+)", text)
    return found.group(1) if found else "0"


def _fetch_raw(imap, uids: list[int]) -> dict[int, bytes]:
    """uid -> raw mail for these uids (BODY.PEEK: the server does not mark them as read)."""
    found: dict[int, bytes] = {}
    for start in range(0, len(uids), FETCH_BATCH):
        batch = uids[start:start + FETCH_BATCH]
        data = _ok(imap.uid("fetch", ",".join(str(u) for u in batch), "(UID RFC822.SIZE BODY.PEEK[])"), "fetch")
        for part in data or []:
            if not isinstance(part, tuple) or len(part) < 2:
                continue
            header = part[0].decode("utf-8", "replace") if isinstance(part[0], bytes) else str(part[0])
            uid_match = re.search(r"UID (\d+)", header)
            if uid_match and isinstance(part[1], (bytes, bytearray)) and len(part[1]) <= MAX_MAIL_BYTES:
                found[int(uid_match.group(1))] = bytes(part[1])
    return found


def sync_mailbox(account: MailAccount, folders: list[str], target: Path, *, max_per_folder: int = MAX_MAILS_PER_FOLDER,
                 connect: Callable = connect_imap) -> dict[str, int]:
    """
    Brings the mirror folder up to date with the chosen IMAP folders: new mails written, gone ones removed.
    Returns {"folders", "mails", "added", "removed"}. MailSourceError when the mailbox cannot be read.
    """
    target.mkdir(parents=True, exist_ok=True)
    stats = {"folders": 0, "mails": 0, "added": 0, "removed": 0}
    wanted: set[str] = set()
    imap = connect(account)
    try:
        for folder in folders:
            slug = folder_slug(folder, folders)
            validity = _uid_validity(imap, folder)
            _ok(imap.select(_quote(folder), readonly=True), "examine")
            found = _ok(imap.uid("search", None, "ALL"), "search")
            uids = sorted(int(u) for u in (found[0] or b"").split())[-max(1, int(max_per_folder)):]
            names = {uid: f"{slug}__{validity}_{uid}{MAIL_SUFFIX}" for uid in uids}
            wanted.update(names.values())
            missing = [uid for uid, name in names.items() if not (target / name).exists()]
            for uid, raw in _fetch_raw(imap, missing).items():
                atomic_write(target / names[uid], raw)    # a mail cut by a crash would never be fetched again
                stats["added"] += 1
            stats["folders"] += 1
            stats["mails"] += sum(1 for name in names.values() if (target / name).exists())
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailSourceError(f"IMAP: {type(exc).__name__}: {exc}"[:300]) from None
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    for path in target.glob(f"*{MAIL_SUFFIX}"):
        if path.name not in wanted:
            path.unlink(missing_ok=True)
            stats["removed"] += 1
    return stats


class MailSyncer:
    """What the knowledge index calls before indexing a mailbox source (wired by engine/app/container.py)."""

    def __init__(self, settings, connect: Callable = connect_imap):
        self._settings = settings
        self._connect = connect

    def account(self) -> MailAccount:
        paths = getattr(self._settings, "paths", None)
        secrets = Path(paths.data_dir) / "secrets" if getattr(paths, "data_dir", None) else None
        return MailAccount.from_settings(self._settings.email, secrets)

    def folders(self) -> list[str]:
        return list_folders(self.account(), self._connect)

    def sync(self, folders: list[str], target: Path) -> dict[str, int]:
        return sync_mailbox(self.account(), folders, target, connect=self._connect)
