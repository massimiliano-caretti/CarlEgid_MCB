"""
Mail archives: mbox files (.mbox, .mbx, Thunderbird / Apple Mail / Google Takeout exports) and Outlook .pst / .ost
through readpst when it is installed (no pure-Python PST reader).

read_mbox(): the messages through the standard library (mailbox.mbox, email with the default policy), at most
max_messages, each at most MAX_MESSAGE_BYTES: Message-ID, subject, sender, recipients, date, In-Reply-To and
References, the text body (plain, else the HTML stripped) and the attachments listed (name, type, size: never
saved or opened). The file is never changed: nothing is added or removed, so the mailbox module never rewrites it
(it opens a writable file "rb+", a read-only one "rb"), and its lock is not taken.

Threads (threads()): the parent of a message is the last message of its References that is in the archive, else its
In-Reply-To; a message whose parent is missing starts a thread, unless its subject is a reply ("Re: ...") to a
thread root with the same normalised subject (the JWZ subject rule). Threads are listed by their latest message.

search(): every word of the query (case-insensitive) in the subject, the people or the body; from_ / since / until
narrow it. Results by date.

read_pst(): readpst (pst-utils / libpst) converts the .pst into one mbox per folder in the sandbox of the document
programs (engine/formats/common/programs.py: no network, writes only in a temporary folder, time limit); the mbox
files are then read as above, each message labelled with its folder.

The knowledge index reads an archive as one document with a section per message (load_mail_archive_document).
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import mailbox
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

MAX_MESSAGE_BYTES = 25 * 1024 * 1024
DEFAULT_MAX_MESSAGES = 20_000
BODY_CHARS = 20_000
SUBJECT_PREFIX = re.compile(r"^\s*((re|r|aw|sv|fw|fwd|wg|tr|rif|i|enc|antw)\s*(\[\d+\])?\s*:\s*)+", re.IGNORECASE)
MBOX_SUFFIXES = (".mbox", ".mbx", ".mbs")
PST_SUFFIXES = (".pst", ".ost")


class MailArchiveError(ValueError):
    """Not a mail archive that can be read."""


@dataclass
class Attachment:
    name: str
    content_type: str
    size: int


@dataclass
class Mail:
    index: int                                # 1-based position in the archive
    message_id: str = ""
    subject: str = ""
    sender: str = ""
    to: str = ""
    cc: str = ""
    date: datetime | None = None
    in_reply_to: str = ""
    references: list[str] = field(default_factory=list)
    body: str = ""
    attachments: list[Attachment] = field(default_factory=list)
    folder: str = ""

    @property
    def date_text(self) -> str:
        return self.date.strftime("%Y-%m-%d %H:%M") if self.date else ""


@dataclass
class Thread:
    root: Mail
    messages: list[Mail]

    @property
    def latest(self) -> datetime:
        dates = [m.date for m in self.messages if m.date]
        return max(dates) if dates else datetime.min.replace(tzinfo=timezone.utc)


@dataclass
class MailArchive:
    messages: list[Mail]
    truncated: bool = False
    skipped: int = 0                          # messages too large or unreadable
    folders: list[str] = field(default_factory=list)


def is_mbox_file(path: Path) -> bool:
    return Path(path).suffix.lower() in MBOX_SUFFIXES


def is_pst_file(path: Path) -> bool:
    return Path(path).suffix.lower() in PST_SUFFIXES


def is_mail_archive(path: Path) -> bool:
    return is_mbox_file(path) or is_pst_file(path)


def normalised_subject(subject: str) -> str:
    return " ".join(SUBJECT_PREFIX.sub("", subject or "").split()).lower()


def _ids(value) -> list[str]:
    return re.findall(r"<[^<>\s]+>", str(value or ""))


def _date(value) -> datetime | None:
    if not value:
        return None
    try:
        moment = email.utils.parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _body(message) -> str:
    from engine.knowledge.loaders.documents import html_text

    try:
        part = message.get_body(preferencelist=("plain", "html"))
    except Exception:                         # noqa: BLE001 - malformed MIME structure: no body
        part = None
    if part is None:
        return ""
    try:
        content = part.get_content()
    except Exception:                         # noqa: BLE001 - unknown charset, broken encoding
        payload = part.get_payload(decode=True) or b""
        content = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else str(payload)
    text = html_text(content) if part.get_content_type() == "text/html" else str(content)
    return text.strip()[:BODY_CHARS]


def _attachments(message) -> list[Attachment]:
    found = []
    try:
        parts = list(message.iter_attachments())
    except Exception:                         # noqa: BLE001
        return found
    for part in parts:
        payload = part.get_payload(decode=True)
        found.append(Attachment(part.get_filename() or "(unnamed)", part.get_content_type(),
                                len(payload) if isinstance(payload, bytes) else 0))
    return found


def parse_message(data: bytes, index: int, folder: str = "") -> Mail:
    message = email.message_from_bytes(data, policy=email.policy.default)

    def header(name: str) -> str:
        try:
            return " ".join(str(message.get(name) or "").split())
        except Exception:                     # noqa: BLE001 - a header the policy cannot decode
            return ""

    references = _ids(header("References"))
    return Mail(index, header("Message-ID"), header("Subject"), header("From"), header("To"), header("Cc"),
                _date(header("Date")), (_ids(header("In-Reply-To")) or [""])[0], references, _body(message),
                _attachments(message), folder)


def read_mbox(path: Path, max_messages: int = DEFAULT_MAX_MESSAGES, folder: str = "", start_index: int = 1) -> MailArchive:
    path = Path(path)
    if not path.is_file():
        raise MailArchiveError(f"{path} is not a file")
    with path.open("rb") as handle:
        head = handle.read(5)
    if head and head != b"From ":
        raise MailArchiveError(f"{path.name} is not an mbox file (it does not start with a 'From ' line)")
    box = mailbox.mbox(str(path), create=False)
    archive = MailArchive([])
    try:
        for key in box.iterkeys():
            if len(archive.messages) >= max_messages:
                archive.truncated = True
                break
            try:
                data = box.get_bytes(key)
            except Exception:                 # noqa: BLE001 - a damaged entry is skipped and counted
                archive.skipped += 1
                continue
            if len(data) > MAX_MESSAGE_BYTES:
                archive.skipped += 1
                continue
            archive.messages.append(parse_message(data, start_index + len(archive.messages), folder))
    finally:
        box.close()
    return archive


def threads(messages: list[Mail]) -> list[Thread]:
    by_id = {m.message_id: m for m in messages if m.message_id}
    parent: dict[int, Mail] = {}
    for mail in messages:
        candidates = mail.references[::-1] + ([mail.in_reply_to] if mail.in_reply_to else [])
        found = next((by_id[ref] for ref in candidates if ref in by_id and by_id[ref] is not mail), None)
        if found is not None:
            parent[mail.index] = found

    def root_of(mail: Mail) -> Mail:
        seen = set()
        while mail.index in parent and mail.index not in seen:
            seen.add(mail.index)
            mail = parent[mail.index]
        return mail

    roots: dict[int, list[Mail]] = {}
    for mail in messages:
        roots.setdefault(root_of(mail).index, []).append(mail)
    # subject rule: a reply whose parent is missing joins the thread of the same subject
    by_subject: dict[str, int] = {}
    for index in sorted(roots):
        root = next(m for m in roots[index] if m.index == index)
        subject = normalised_subject(root.subject)
        is_reply = bool(SUBJECT_PREFIX.match(root.subject or ""))
        if subject and is_reply and subject in by_subject and by_subject[subject] != index:
            roots[by_subject[subject]] += roots.pop(index)
        elif subject and not is_reply:
            by_subject.setdefault(subject, index)
    result = []
    lookup = {m.index: m for m in messages}
    for index, members in roots.items():
        members.sort(key=lambda m: (m.date or datetime.min.replace(tzinfo=timezone.utc), m.index))
        result.append(Thread(lookup[index], members))
    result.sort(key=lambda t: t.latest, reverse=True)
    return result


def search(messages: list[Mail], query: str = "", from_: str = "", since: str = "", until: str = "") -> list[Mail]:
    words = [w.lower() for w in query.split() if w.strip()]
    start = _day(since)
    end = _day(until)
    found = []
    for mail in messages:
        haystack = f"{mail.subject}\n{mail.sender}\n{mail.to}\n{mail.cc}\n{mail.body}\n" + \
            " ".join(a.name for a in mail.attachments)
        haystack = haystack.lower()
        if words and not all(word in haystack for word in words):
            continue
        if from_ and from_.lower() not in mail.sender.lower():
            continue
        if start and (not mail.date or mail.date.date() < start):
            continue
        if end and (not mail.date or mail.date.date() > end):
            continue
        found.append(mail)
    found.sort(key=lambda m: (m.date or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return found


def _day(text: str):
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text)[:10]).date()
    except ValueError as exc:
        raise MailArchiveError(f"date not understood: {text!r} (use YYYY-MM-DD)") from exc


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

def _size(value: int) -> str:
    return f"{value / 1024 / 1024:.1f} MB" if value >= 1024 * 1024 else f"{max(1, value // 1024)} KB"


def mail_line(mail: Mail) -> str:
    clip = f" [{len(mail.attachments)} attachments]" if mail.attachments else ""
    folder = f" ({mail.folder})" if mail.folder else ""
    return f"#{mail.index} {mail.date_text} {mail.sender} - {mail.subject or '(no subject)'}{clip}{folder}"


def describe_mail(mail: Mail, body_chars: int = 4000) -> str:
    lines = [f"Message #{mail.index}" + (f" in {mail.folder}" if mail.folder else ""),
             f"From: {mail.sender}", f"To: {mail.to}"]
    if mail.cc:
        lines.append(f"Cc: {mail.cc}")
    lines += [f"Date: {mail.date_text}", f"Subject: {mail.subject}"]
    if mail.attachments:
        lines.append("Attachments: " + "; ".join(f"{a.name} ({a.content_type}, {_size(a.size)})" for a in mail.attachments))
    body = mail.body if len(mail.body) <= body_chars else mail.body[:body_chars] + "\n[... message cut]"
    return "\n".join(lines) + "\n\n" + body


def describe_thread(thread: Thread, body_chars: int = 1500) -> str:
    people = sorted({m.sender for m in thread.messages if m.sender})
    lines = [f"Thread '{thread.root.subject or '(no subject)'}': {len(thread.messages)} messages, "
             f"{len(people)} people ({'; '.join(people[:10])})"]
    lines += [describe_mail(m, body_chars) for m in thread.messages]
    return "\n\n---\n".join(lines)


def describe_archive(archive: MailArchive, name: str, max_listed: int = 50) -> str:
    messages = archive.messages
    dates = sorted(m.date for m in messages if m.date)
    span = f", {dates[0]:%Y-%m-%d} to {dates[-1]:%Y-%m-%d}" if dates else ""
    found_threads = threads(messages)
    attachments = [a for m in messages for a in m.attachments]
    head = (f"Mail archive {name}: {len(messages)} messages{span}, {len(found_threads)} threads, "
            f"{len(attachments)} attachments")
    if archive.folders:
        head += f", folders: {', '.join(archive.folders[:30])}"
    if archive.truncated:
        head += " (only the first messages were read: limit reached)"
    if archive.skipped:
        head += f"; {archive.skipped} messages skipped (too large or damaged)"
    senders = Counter(m.sender for m in messages if m.sender).most_common(8)
    lines = [head]
    if senders:
        lines.append("Most frequent senders: " + "; ".join(f"{sender} ({count})" for sender, count in senders))
    lines.append("Latest threads:")
    for thread in found_threads[:max_listed]:
        latest = thread.messages[-1]
        lines.append(f"- {thread.root.subject or '(no subject)'}: {len(thread.messages)} messages, last "
                     f"{latest.date_text} from {latest.sender} (#{thread.root.index})")
    if len(found_threads) > max_listed:
        lines.append(f"... and {len(found_threads) - max_listed} more threads")
    if attachments:
        kinds = Counter(a.content_type for a in attachments).most_common(6)
        lines.append("Attachments by type: " + ", ".join(f"{kind} ({count})" for kind, count in kinds))
    return "\n".join(lines)


def short_description(archive: MailArchive) -> str:
    dates = sorted(m.date for m in archive.messages if m.date)
    span = f", {dates[0]:%Y-%m-%d} to {dates[-1]:%Y-%m-%d}" if dates else ""
    return f"Mail archive: {len(archive.messages)} messages{span}, {len(threads(archive.messages))} threads"


# ---------------------------------------------------------------------------
# Outlook .pst through readpst
# ---------------------------------------------------------------------------

def read_pst(path: Path, max_messages: int = DEFAULT_MAX_MESSAGES) -> MailArchive:
    """The .pst / .ost converted by readpst (sandboxed) and read as mbox folders; FormatUnavailable without readpst."""
    from engine.formats.common.programs import (ConversionFailed, _input_checked, conversion_timeout, find_program,
                                                  missing_message, run_program)
    from engine.formats.common.safety import FormatUnavailable

    program = find_program("readpst")
    if program is None:
        raise FormatUnavailable(missing_message(("readpst",), Path(path).suffix.lower()) +
                                ". CarlEgid has no reader of its own for Outlook data files: export the folders as "
                                "mbox or .eml from Outlook / Thunderbird, or install readpst")
    source = _input_checked(Path(path))
    with tempfile.TemporaryDirectory(prefix="carlegid-pst-") as tmp:
        work = Path(tmp)
        out = work / "out"
        out.mkdir()
        # -r folders as directories, each with an "mbox" file; -q quiet; -b no RTF body attachments; -j 1 one process
        try:
            run_program([program, "-q", "-r", "-b", "-j", "1", "-o", str(out), str(source)], work,
                        timeout_s=conversion_timeout(source), readable=[source])
        except ConversionFailed as exc:
            if "failed (exit" not in str(exc):          # timed out, could not start: said as it is
                raise
            raise ConversionFailed(f"{Path(path).name} is not a readable Outlook data file (damaged, truncated or "
                                   f"another format): {exc}") from exc
        archive = MailArchive([])
        for mbox_file in sorted(p for p in out.rglob("*") if p.is_file()):
            try:
                with mbox_file.open("rb") as handle:
                    if handle.read(5) != b"From ":
                        continue
            except OSError:
                continue
            folder = str(mbox_file.parent.relative_to(out)) if mbox_file.name == "mbox" else \
                str(mbox_file.relative_to(out))
            part = read_mbox(mbox_file, max_messages - len(archive.messages), folder,
                             start_index=len(archive.messages) + 1)
            archive.messages += part.messages
            archive.skipped += part.skipped
            archive.folders.append(folder)
            if part.truncated or len(archive.messages) >= max_messages:
                archive.truncated = True
                break
    return archive


def read_archive(path: Path, max_messages: int = DEFAULT_MAX_MESSAGES) -> MailArchive:
    return read_pst(path, max_messages) if is_pst_file(path) else read_mbox(path, max_messages)


# ---------------------------------------------------------------------------
# Knowledge index
# ---------------------------------------------------------------------------

def load_mail_archive_document(path: Path):
    """One document, one section per message (header lines + body + attachment names), for search and indexing."""
    from engine.knowledge.loaders.documents import LoadedDocument, Section

    archive = read_archive(Path(path))
    sections = []
    for mail in archive.messages:
        header = "\n".join(line for line in (f"From: {mail.sender}", f"To: {mail.to}" if mail.to else "",
                                             f"Date: {mail.date_text}" if mail.date else "",
                                             f"Subject: {mail.subject}" if mail.subject else "",
                                             f"Folder: {mail.folder}" if mail.folder else "") if line)
        text = f"{header}\n\n{mail.body}" if mail.body else header
        if mail.attachments:
            text += "\n\nAttachments: " + ", ".join(a.name for a in mail.attachments)
        sections.append(Section(text, f"message {mail.index}" + (f": {mail.subject[:80]}" if mail.subject else "")))
    dates = sorted(m.date for m in archive.messages if m.date)
    return LoadedDocument(sections, Path(path).stem, dates[-1].date().isoformat() if dates else "", [], "",
                          "readpst" if is_pst_file(path) else "mbox")
