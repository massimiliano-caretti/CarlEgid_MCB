"""
PEC (Posta Elettronica Certificata, the Italian certified e-mail): the messages of the providers, read and checked.

A PEC message is an S/MIME signed e-mail (multipart/signed + smime.p7s) of the sender's or recipient's provider:
  - the transport envelope ("POSTA CERTIFICATA: ...", X-Trasporto: posta-certificata) carries the original message
    as postacert.eml, the certification data daticert.xml and a text for the reader;
  - receipts and notices (X-Ricevuta: accettazione, avvenuta-consegna, non-accettazione, errore-consegna,
    preavviso-errore-consegna, presa-in-carico, rilevazione-virus) carry daticert.xml (and, for a "complete" delivery
    receipt, postacert.eml again).

read_pec():   one message: the kind, sender / recipients / subject / date / ids from daticert.xml (the provider's
              certified data, preferred to the headers), the original message (pim's reader: sender, subject, body,
              attachments), any other attachment (e.g. the XML outcome of a court deposit), and the provider's S/MIME
              signature verified over the exact signed MIME part (engine/formats/signatures/cms.py: detached CAdES).
chains():     several messages (files, a folder, an mbox) grouped by the original Message-ID (daticert <msgid>):
              sent -> accepted -> delivered / not delivered, in time order, with what is missing.
The messages are never changed; attachments are written only on request, into the chat's outputs folder.
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import mailbox
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from engine.formats.signatures.model import Report, describe_report
from engine.formats.common.budget import check_size

KINDS = {
    "posta-certificata": "certified message (transport envelope)",
    "accettazione": "acceptance receipt (the sender's provider accepted the message)",
    "non-accettazione": "NON-ACCEPTANCE notice (the sender's provider refused the message)",
    "presa-in-carico": "taken-in-charge receipt (between providers)",
    "avvenuta-consegna": "delivery receipt (delivered to the recipient's mailbox)",
    "errore-consegna": "NON-DELIVERY notice",
    "preavviso-errore-consegna": "delivery-error warning (not delivered within 12 hours)",
    "rilevazione-virus": "virus-detected notice",
    "errore": "transport error envelope",
}
# Order of the steps of one sending when the certified times are equal (to the second)
STEP = {"accettazione": 0, "non-accettazione": 0, "posta-certificata": 1, "presa-in-carico": 2,
        "avvenuta-consegna": 3, "errore-consegna": 3, "preavviso-errore-consegna": 3, "rilevazione-virus": 3}
FAILURES = {"non-accettazione", "errore-consegna", "preavviso-errore-consegna", "rilevazione-virus", "errore"}
MAX_MESSAGES = 5000
MAX_MESSAGE_BYTES = 100 * 1024 * 1024


class PecError(ValueError):
    """Not a PEC message that can be read."""


@dataclass
class PecAttachment:
    name: str
    content_type: str
    data: bytes = field(repr=False)


@dataclass
class PecMessage:
    source: str
    kind: str = ""
    subject: str = ""
    header_subject: str = ""                 # the Subject header of the provider message ("CONSEGNA: ...")
    sender: str = ""
    recipients: list[str] = field(default_factory=list)
    date: datetime | None = None
    message_id: str = ""                     # of this provider message
    original_id: str = ""                    # of the original message (daticert <msgid>, X-Riferimento-Message-ID)
    provider: str = ""
    provider_id: str = ""                    # daticert <identificativo>
    delivered_to: str = ""                   # daticert <consegna>
    error: str = ""
    receipt_type: str = ""                   # completa / breve / sintetica
    daticert: dict = field(default_factory=dict)
    original: object | None = None           # engine.formats.pim.mbox.Mail of postacert.eml
    original_attachments: list[PecAttachment] = field(default_factory=list)
    other_attachments: list[PecAttachment] = field(default_factory=list)
    signature: Report | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def kind_text(self) -> str:
        return KINDS.get(self.kind, self.kind or "not a PEC message")


def _header(message, name: str) -> str:
    try:
        return " ".join(str(message.get(name) or "").split())
    except Exception:                         # noqa: BLE001 - a header the policy cannot decode
        return ""


def is_pec_bytes(data: bytes) -> bool:
    head = data[:64 * 1024]
    return bool(re.search(rb"(?im)^x-(trasporto|ricevuta):", head)) or b"daticert.xml" in data[:4 * 1024 * 1024]


def is_pec_file(path: Path) -> bool:
    path = Path(path)
    if path.suffix.lower() != ".eml":
        return False
    try:
        with path.open("rb") as handle:
            return is_pec_bytes(handle.read(4 * 1024 * 1024))
    except OSError:
        return False


def _daticert(data: bytes) -> dict:
    from engine.formats.common.safety import safe_xml

    root = safe_xml(data)
    values: dict = {"tipo": root.get("tipo", ""), "errore": root.get("errore", "")}

    def text(path: str) -> str:
        node = root.find(path)
        return " ".join("".join(node.itertext()).split()) if node is not None else ""

    values["mittente"] = text("intestazione/mittente")
    values["destinatari"] = [(" ".join("".join(n.itertext()).split()), n.get("tipo", ""))
                             for n in root.findall("intestazione/destinatari")]
    values["oggetto"] = text("intestazione/oggetto")
    values["gestore"] = text("dati/gestore-emittente")
    values["identificativo"] = text("dati/identificativo")
    values["msgid"] = text("dati/msgid")
    values["consegna"] = text("dati/consegna")
    values["errore_esteso"] = text("dati/errore-esteso")
    receipt = root.find("dati/ricevuta")
    values["ricevuta"] = receipt.get("tipo", "") if receipt is not None else ""
    day, hour = text("dati/data/giorno"), text("dati/data/ora")
    zone = (root.find("dati/data").get("zona", "") if root.find("dati/data") is not None else "")
    values["data"] = _certified_time(day, hour, zone)
    return values


def _certified_time(day: str, hour: str, zone: str) -> datetime | None:
    try:
        moment = datetime.strptime(f"{day} {hour}", "%d/%m/%Y %H:%M:%S")
    except ValueError:
        return None
    match = re.fullmatch(r"([+-])(\d{2})(\d{2})", zone or "")
    if match:
        offset = timedelta(hours=int(match.group(2)), minutes=int(match.group(3)))
        moment -= offset if match.group(1) == "+" else -offset
    return moment.replace(tzinfo=timezone.utc)


def _signed_part(raw: bytes, boundary: str) -> bytes | None:
    """The exact bytes of the first part of a multipart/signed body (what smime.p7s signs)."""
    delimiter = b"--" + boundary.encode("latin-1")
    first = re.search(rb"(?m)^" + re.escape(delimiter) + rb"[ \t]*\r?\n", raw)
    if not first:
        return None
    start = first.end()
    second = re.search(rb"\r?\n" + re.escape(delimiter) + rb"(--)?[ \t]*\r?\n?", raw[start:])
    return raw[start:start + second.start()] if second else None


def _verify_smime(raw: bytes, message, source: str, trust) -> Report | None:
    from engine.formats.signatures.cms import CmsError, read_cms

    if message.get_content_type() != "multipart/signed":
        return None
    boundary = message.get_param("boundary")
    signature = next((part for part in message.iter_parts()
                      if part.get_content_type() in ("application/pkcs7-signature", "application/x-pkcs7-signature")),
                     None)
    if not boundary or signature is None:
        return None
    blob = signature.get_payload(decode=True) or b""
    signed = _signed_part(raw, str(boundary))
    try:
        report = read_cms(blob, "smime.p7s", signed, trust, "the signed MIME part")
        if report.intact is False and signed is not None and b"\r\n" not in signed:
            # a message saved with bare LF: S/MIME signs the canonical CRLF form
            canonical = re.sub(rb"(?<!\r)\n", b"\r\n", signed)
            again = read_cms(blob, "smime.p7s", canonical, trust, "the signed MIME part (CRLF form)")
            report = again if again.intact else report
    except (CmsError, ValueError) as exc:
        report = Report("smime.p7s", "S/MIME signature")
        report.notes.append(f"signature not readable: {exc}")
    report.name = f"{source}: provider signature (smime.p7s)"
    return report


def read_pec_bytes(data: bytes, source: str, trust=None) -> PecMessage:
    from engine.formats.pim.mbox import parse_message

    message = email.message_from_bytes(data, policy=email.policy.default)
    pec = PecMessage(source)
    receipt, transport = _header(message, "X-Ricevuta").lower(), _header(message, "X-Trasporto").lower()
    pec.kind = receipt or ("posta-certificata" if transport == "posta-certificata" else transport)
    pec.subject, pec.message_id = _header(message, "Subject"), _header(message, "Message-ID")
    pec.header_subject = pec.subject
    pec.original_id = _header(message, "X-Riferimento-Message-ID")
    pec.sender, pec.recipients = _header(message, "From"), [_header(message, "To")] if _header(message, "To") else []
    try:
        pec.date = email.utils.parsedate_to_datetime(_header(message, "Date")).astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        pec.date = None
    for part in _parts(_signed_entity(data, message, pec)):
        name = (part.get_filename() or "").strip()
        lowered = name.lower()
        if lowered == "daticert.xml":
            try:
                pec.daticert = _daticert(part.get_payload(decode=True) or b"")
            except Exception as exc:          # noqa: BLE001 - malformed or hostile XML: noted, the rest is read
                pec.notes.append(f"daticert.xml not readable: {exc}")
        elif lowered == "postacert.eml" or (part.get_content_type() == "message/rfc822" and not pec.original):
            inner = _inner_bytes(part)
            if inner:
                pec.original = parse_message(inner, 1)
                pec.original_attachments = _attachments(inner)
        elif lowered == "smime.p7s" or part.get_content_type() in ("application/pkcs7-signature",
                                                                  "application/x-pkcs7-signature"):
            continue
        elif name and part.get_content_maintype() not in ("multipart", "message"):
            pec.other_attachments.append(PecAttachment(name, part.get_content_type(),
                                                       part.get_payload(decode=True) or b""))
    info = pec.daticert
    if info:
        pec.kind = info.get("tipo") or pec.kind
        pec.sender = info.get("mittente") or pec.sender
        pec.recipients = [address for address, _ in info.get("destinatari", [])] or pec.recipients
        pec.subject = info.get("oggetto") or pec.subject
        pec.date = info.get("data") or pec.date
        pec.original_id = info.get("msgid") or pec.original_id
        pec.provider, pec.provider_id = info.get("gestore", ""), info.get("identificativo", "")
        pec.delivered_to, pec.receipt_type = info.get("consegna", ""), info.get("ricevuta", "")
        error = info.get("errore", "")
        pec.error = info.get("errore_esteso") or (error if error and error != "nessuno" else "")
    elif not pec.kind:
        raise PecError(f"{source} is not a PEC message (no daticert.xml, no X-Ricevuta / X-Trasporto header)")
    if pec.original is not None and not pec.original_id:
        pec.original_id = pec.original.message_id
    pec.signature = _verify_smime(data, message, source, trust)
    if pec.signature is None:
        pec.notes.append("no S/MIME signature of the provider (smime.p7s): the message cannot be proved to be a PEC")
    return pec


def _signed_entity(raw: bytes, message, pec: PecMessage):
    """What daticert.xml / postacert.eml are read from: in a multipart/signed message only the first part, the one
    smime.p7s covers, parsed from its exact signed bytes; any other part is flagged and ignored, so a part appended
    after the signed entity cannot replace the certified data (review 2026-10-29)."""
    if message.get_content_type() != "multipart/signed":
        return message
    parts = list(message.iter_parts())
    boundary = message.get_param("boundary")
    signed = _signed_part(raw, str(boundary)) if boundary else None
    kinds = ("application/pkcs7-signature", "application/x-pkcs7-signature")
    signature = next((i for i, p in enumerate(parts[1:], 1) if p.get_content_type() in kinds), None)
    outside = [p for i, p in enumerate(parts[1:], 1) if i != signature]
    if outside:
        names = ", ".join((p.get_filename() or p.get_content_type()) for p in outside[:5])
        pec.notes.append(f"{len(outside)} MIME part(s) outside the signed entity, NOT covered by the provider's "
                         f"signature, ignored: {names}")
    if signed is not None:
        return email.message_from_bytes(signed, policy=email.policy.default)
    return parts[0] if parts else email.message_from_bytes(b"", policy=email.policy.default)


def _parts(message):
    """The parts of a message, without going inside attached messages (postacert.eml is read on its own)."""
    yield message
    if message.is_multipart() and message.get_content_maintype() == "multipart":
        for part in message.iter_parts():
            yield from _parts(part)


def _inner_bytes(part) -> bytes:
    payload = part.get_payload()
    if isinstance(payload, list) and payload:
        inner = payload[0]
        try:
            return inner.as_bytes(policy=email.policy.default)
        except Exception:                     # noqa: BLE001 - re-serialisation failed: the raw payload
            return bytes(inner)
    data = part.get_payload(decode=True)
    return data or b""


def _attachments(data: bytes) -> list[PecAttachment]:
    message = email.message_from_bytes(data, policy=email.policy.default)
    found = []
    try:
        parts = list(message.iter_attachments())
    except Exception:                         # noqa: BLE001
        return found
    for part in parts:
        found.append(PecAttachment(part.get_filename() or "(unnamed)", part.get_content_type(),
                                   part.get_payload(decode=True) or b""))
    return found


def read_pec(path: Path, trust=None) -> PecMessage:
    path = Path(path)
    check_size(path, MAX_MESSAGE_BYTES, PecError, "{name} is larger than {mb} MB")
    return read_pec_bytes(path.read_bytes(), path.name, trust)


def read_sources(paths: list[Path], trust=None, max_messages: int = MAX_MESSAGES) -> tuple[list[PecMessage], list[str]]:
    """PEC messages of .eml files, folders of them and mbox archives (other messages are counted, not read)."""
    from engine.formats.pim.mbox import is_mbox_file

    found, notes = [], []
    skipped = 0
    for path in paths:
        path = Path(path)
        if path.is_dir():
            files = sorted(p for p in path.rglob("*.eml") if p.is_file())
        else:
            files = [path]
        for file in files:
            if len(found) >= max_messages:
                notes.append(f"only the first {max_messages} messages were read")
                return found, notes
            if is_mbox_file(file) or _starts_like_mbox(file):
                box = mailbox.mbox(str(file), create=False)
                try:
                    for number, key in enumerate(box.iterkeys(), 1):
                        if len(found) >= max_messages:
                            break
                        data = box.get_bytes(key)
                        if len(data) > MAX_MESSAGE_BYTES or not is_pec_bytes(data):
                            skipped += 1
                            continue
                        try:
                            found.append(read_pec_bytes(data, f"{file.name} #{number}", trust))
                        except ValueError:            # PecError, or a damaged message: the rest is read
                            skipped += 1
                finally:
                    box.close()
                if len(found) >= max_messages:
                    notes.append(f"only the first {max_messages} messages were read")
                    return found, notes
                continue
            try:
                found.append(read_pec(file, trust))
            except (PecError, OSError, ValueError) as exc:
                skipped += 1
                notes.append(f"{file.name}: {exc}")
    if skipped:
        notes.append(f"{skipped} message(s) skipped (not PEC, too large or unreadable)")
    return found, notes


def _starts_like_mbox(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"From " and path.suffix.lower() != ".eml"
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Chains and text
# ---------------------------------------------------------------------------

def _signature_state(pec: PecMessage) -> str:
    if pec.signature is None:
        return "provider signature MISSING"
    return {True: "provider signature intact", False: "provider signature DOES NOT MATCH (altered)",
            None: "provider signature not verified"}[pec.signature.intact]


def _when(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC") if moment else "date unknown"


def message_line(pec: PecMessage) -> str:
    target = f" -> {pec.delivered_to}" if pec.delivered_to else ""
    error = f" ERROR: {pec.error}" if pec.error else ""
    return f"{_when(pec.date)}  {pec.kind_text}{target}{error}  [{_signature_state(pec)}; {pec.source}]"


def chains(messages: list[PecMessage]) -> dict[str, list[PecMessage]]:
    grouped: dict[str, list[PecMessage]] = {}
    for pec in messages:
        grouped.setdefault(pec.original_id or pec.message_id or pec.source, []).append(pec)
    for items in grouped.values():
        items.sort(key=lambda p: (p.date or datetime.min.replace(tzinfo=timezone.utc), STEP.get(p.kind, 2)))
    return grouped


def chain_summary(items: list[PecMessage]) -> list[str]:
    kinds = {p.kind for p in items}
    recipients = sorted({r for p in items for r in p.recipients})
    delivered = sorted({p.delivered_to for p in items if p.kind == "avvenuta-consegna" and p.delivered_to})
    failed = [p for p in items if p.kind in FAILURES]
    lines = []
    if "accettazione" not in kinds and "non-accettazione" not in kinds:
        lines.append("acceptance receipt: not among these messages")
    if recipients:
        missing = [r for r in recipients if r not in delivered and not any(p.delivered_to == r for p in failed)]
        lines.append(f"delivered to {len(delivered)} of {len(recipients)} recipient(s)" +
                     (f"; no delivery receipt for: {', '.join(missing)}" if missing else ""))
    for pec in failed:
        lines.append(f"FAILURE: {pec.kind_text}" + (f" for {pec.delivered_to}" if pec.delivered_to else "") +
                     (f": {pec.error}" if pec.error else ""))
    return lines


def describe_message(pec: PecMessage, with_signature: bool = True, show_identifiers: bool = False) -> str:
    lines = [f"PEC {pec.source}: {pec.kind_text}"]
    lines.append("Certified data (daticert.xml): " + ("present" if pec.daticert else "MISSING"))
    lines += [f"From: {pec.sender}", f"To: {', '.join(pec.recipients)}", f"Subject: {pec.subject}",
              f"Date: {_when(pec.date)}" + (" (certified by the provider)" if pec.daticert.get("data") else "")]
    if pec.provider:
        lines.append(f"Provider: {pec.provider}" + (f"; id {pec.provider_id}" if pec.provider_id else ""))
    if pec.original_id:
        lines.append(f"Original Message-ID: {pec.original_id}")
    if pec.delivered_to:
        lines.append(f"Delivered to: {pec.delivered_to}")
    if pec.receipt_type:
        lines.append(f"Receipt type: {pec.receipt_type}")
    if pec.error:
        lines.append(f"Error: {pec.error}")
    if pec.original is not None:
        mail = pec.original
        lines.append(f"Original message (postacert.eml): from {mail.sender}, subject '{mail.subject}', "
                     f"{mail.date_text}")
        if mail.body:
            body = mail.body if len(mail.body) <= 2000 else mail.body[:2000] + " [...]"
            lines.append(f"Text: {body}")
    if pec.original_attachments:
        lines.append("Original attachments: " + "; ".join(f"{a.name} ({a.content_type}, {len(a.data):,} bytes)"
                                                          for a in pec.original_attachments))
    if pec.other_attachments:
        lines.append("Other parts: " + "; ".join(f"{a.name} ({a.content_type})" for a in pec.other_attachments))
    state = _signature_state(pec)
    lines.append(state[:1].upper() + state[1:])
    lines += [f"Note: {note}" for note in pec.notes]
    if with_signature and pec.signature is not None:
        lines.append("")
        lines.append(describe_report(pec.signature, show_identifiers))
    return "\n".join(lines)


def describe_chains(messages: list[PecMessage], notes: list[str] = (), max_listed: int = 50) -> str:
    grouped = chains(messages)
    lines = [f"{len(messages)} PEC message(s) in {len(grouped)} sending(s)."]
    for index, (original, items) in enumerate(grouped.items(), 1):
        if index > max_listed:
            lines.append(f"... and {len(grouped) - max_listed} more sendings")
            break
        subject = next((p.subject for p in items if p.subject), "(no subject)")
        sender = next((p.sender for p in items if p.sender), "")
        lines.append("")
        lines.append(f"Sending {index}: '{subject}' from {sender} (Message-ID {original})")
        lines += [f"  {message_line(p)}" for p in items]
        lines += [f"  -> {line}" for line in chain_summary(items)]
    lines += [f"Note: {note}" for note in notes]
    lines.append("Note: the dates are those certified by the providers (daticert.xml). Technical reading, not legal "
                 "advice.")
    return "\n".join(lines)
