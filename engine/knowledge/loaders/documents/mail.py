"""E-mail messages (.eml, .msg)."""

from __future__ import annotations

import email
import email.policy
import email.utils
from pathlib import Path


from engine.knowledge.loaders.documents.model import LoadedDocument, Section, _iso_date
from engine.knowledge.loaders.documents.text import html_text


def _mail_document(subject: str, sender: str, recipients: str, when: str, body: str, attachments: list[str],
                   extractor: str) -> LoadedDocument:
    header = "\n".join(line for line in (f"From: {sender}" if sender else "", f"To: {recipients}" if recipients else "",
                                         f"Date: {when}" if when else "", f"Subject: {subject}" if subject else "") if line)
    text = f"{header}\n\n{body.strip()}" if body.strip() else header
    if attachments:
        text += "\n\nAttachments: " + ", ".join(attachments)
    sections = [Section(text, "message")] if text.strip() else []
    try:
        date = _iso_date(email.utils.parsedate_to_datetime(when)) if when else ""
    except (TypeError, ValueError):
        date = _iso_date(when)
    return LoadedDocument(sections, subject, date, [], sender, extractor)


def _decoded_payload(part) -> str:
    """The body of a message part from its bytes, in its declared charset when Python knows it, else UTF-8."""
    payload = part.get_payload(decode=True) or b""
    if isinstance(payload, str):
        return payload
    try:
        return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def load_eml_document(path: Path) -> LoadedDocument:
    """An RFC 822 message: the main headers, the text body (HTML stripped) and the names of the attachments."""
    message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    body = ""
    part = message.get_body(preferencelist=("plain", "html"))
    if part is not None:
        try:
            content = part.get_content()
        except Exception:                       # an unknown charset or a broken transfer encoding: the raw bytes
            content = _decoded_payload(part)
        body = html_text(content) if part.get_content_type() == "text/html" else str(content)
    attachments = [name for name in (attachment.get_filename() for attachment in message.iter_attachments()) if name]
    return _mail_document(str(message.get("Subject") or ""), str(message.get("From") or ""), str(message.get("To") or ""),
                          str(message.get("Date") or ""), body, attachments, "email")


def load_msg_document(path: Path) -> LoadedDocument:
    """An Outlook message (requires the extract_msg package)."""
    import extract_msg

    with extract_msg.openMsg(str(path)) as message:
        attachments = [getattr(attachment, "longFilename", None) or getattr(attachment, "shortFilename", "") or ""
                       for attachment in message.attachments]
        return _mail_document(message.subject or "", message.sender or "", message.to or "", str(message.date or ""),
                              message.body or "", [name for name in attachments if name], "extract_msg")
