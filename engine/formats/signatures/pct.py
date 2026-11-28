"""
Processo Civile Telematico (the Italian civil e-filing): the contents of a deposit envelope and the receipts of a
deposit, checked against the basic technical requirements. A checklist: technical, NOT legal advice; the rules
change (the size limit and the formats are settings / constants to keep current).

The envelope ("busta") as the lawyer's software prepares it, before it is encrypted for the court office: a folder,
a .zip or a MIME message with
  - the main act ("atto principale"): a NATIVE PDF (made from a text document, not a scan), without active content,
    signed (CAdES .pdf.p7m or PAdES);
  - the attachments ("allegati"): formats allowed by the technical specifications (PDF, RTF, TXT, JPG, GIF, TIFF,
    XML, EML / MSG, ZIP / RAR / ARJ holding allowed files; any of them may be signed .p7m);
  - DatiAtto.xml: the structured data of the deposit (its fields are listed as they are).
The encrypted envelope (.enc) can be opened only with the court office's key: it is reported, not read.

Checks (check_envelope): main act present and found (named in `main`, else by its name or as the signed PDF),
native PDF (a text layer on every page; JavaScript, launch actions, embedded files and encryption flagged),
signatures present and valid (engine/formats/signatures: integrity, signer, certificate valid at signing time), the formats
of the attachments, DatiAtto.xml present and well formed, file names (letters, digits, "_", "-", "." only), the total
size against the envelope limit (signatures.pct_max_envelope_mb) also after the base64 growth of the PEC.

Deposit receipts (describe_receipts): the PEC messages of a deposit (engine/formats/signatures/pec.py) in order: acceptance
(RdAC), delivery (RdAC = deposit made, per the rules on e-filing), the automatic checks outcome and the court office
outcome, recognised by their subject; the XML outcome attached to them is listed field by field.
"""

from __future__ import annotations

import email
import email.policy
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.signatures.model import FAILED, NOT_ADVICE, NOT_CHECKED, OK, WARNING, Check
from engine.formats.common.budget import check_size

ALLOWED_ATTACHMENTS = {".pdf", ".rtf", ".txt", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".xml", ".eml", ".msg",
                       ".zip", ".rar", ".arj"}
SAFE_NAME = re.compile(r"[A-Za-z0-9_.\-]+")
MAIN_ACT_WORDS = re.compile(r"atto|principale|ricorso|comparsa|memoria|istanza|citazione|precetto|nota|atto_?princ",
                            re.IGNORECASE)
DATI_ATTO = "datiatto.xml"
MAX_FILES = 500
MAX_FILE_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_ENVELOPE_MB = 30
BASE64_GROWTH = 4 / 3
RECEIPT_STEPS = (   # subject pattern -> step of the deposit
    (re.compile(r"esito\s+controlli\s+automatici", re.IGNORECASE), "outcome of the automatic checks (3rd PEC)"),
    (re.compile(r"esito\s+intervento\s+(della\s+)?cancelleria|accettazione\s+deposito", re.IGNORECASE),
     "outcome of the court office (4th PEC)"),
)


class PctError(ValueError):
    """The envelope cannot be read."""


@dataclass
class EnvelopeFile:
    name: str
    data: bytes = field(repr=False)

    @property
    def base_suffix(self) -> str:
        """The format under the signature: atto.pdf.p7m -> .pdf"""
        from engine.formats.signatures.cms import strip_signature_suffixes

        return Path(strip_signature_suffixes(self.name)).suffix.lower()


def envelope_files(path: Path) -> tuple[list[EnvelopeFile], str]:
    path = Path(path)
    if path.is_dir():
        files = sorted(p for p in path.rglob("*") if p.is_file())[:MAX_FILES + 1]
        if len(files) > MAX_FILES:
            raise PctError(f"more than {MAX_FILES} files in {path}")
        return [EnvelopeFile(str(p.relative_to(path)), _read(p)) for p in files], "folder"
    suffix = path.suffix.lower()
    if suffix == ".enc":
        raise PctError(f"{path.name} is the envelope ENCRYPTED for the court office: only the office's key opens it. "
                       "Check the envelope before encryption (the folder or .zip your e-filing software prepared)")
    if suffix == ".zip":
        from engine.formats.common.safety import SafeZip

        with SafeZip(path, MAX_FILE_BYTES) as archive:
            names = [info.filename for info in archive.infolist() if not info.is_dir()]
            if len(names) > MAX_FILES:
                raise PctError(f"more than {MAX_FILES} files in {path.name}")
            return [EnvelopeFile(name, archive.read(name)) for name in names], "zip"
    if suffix in (".eml", ".mime", ".msg") or suffix == "":
        message = email.message_from_bytes(_read(path), policy=email.policy.default)
        found = [EnvelopeFile(part.get_filename(), part.get_payload(decode=True) or b"")
                 for part in message.walk() if part.get_filename()]
        if found:
            return found, "MIME message"
    raise PctError(f"{path.name}: give the envelope as a folder, a .zip or a MIME message (.eml)")


def _read(path: Path) -> bytes:
    check_size(path, MAX_FILE_BYTES, PctError, "{name} is larger than {mb} MB")
    return path.read_bytes()


# ---------------------------------------------------------------------------
# PDF checks
# ---------------------------------------------------------------------------

ACTIVE = ((rb"/JavaScript\b|/JS\s*[(<]", "JavaScript"), (rb"/Launch\b", "launch actions"),
          (rb"/EmbeddedFile\b", "embedded files"), (rb"/RichMedia\b", "multimedia content"),
          (rb"/SubmitForm\b", "form submission actions"))


def native_pdf_checks(data: bytes, label: str) -> list[Check]:
    """A text layer on every page (not a scan), no active content, not encrypted."""
    checks = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            return [Check(f"{label}: not encrypted", FAILED, "the PDF is encrypted / password-protected")]
        pages = reader.pages
        empty = []
        for number, page in enumerate(pages[:500], 1):
            text = page.extract_text() or ""
            if len(text.strip()) < 20:
                empty.append(number)
        if not pages:
            checks.append(Check(f"{label}: native PDF", FAILED, "no pages"))
        elif not empty:
            checks.append(Check(f"{label}: native PDF", OK, f"text layer on all {len(pages)} page(s)"))
        elif len(empty) == len(pages):
            checks.append(Check(f"{label}: native PDF", FAILED, "no text on any page: it looks like a SCAN (the main "
                                "act must be a PDF made from the text document, not scanned)"))
        else:
            checks.append(Check(f"{label}: native PDF", WARNING, f"page(s) without text: "
                                f"{', '.join(map(str, empty[:30]))} of {len(pages)} (scanned pages?)"))
    except Exception as exc:                          # noqa: BLE001 - a PDF pypdf cannot read
        checks.append(Check(f"{label}: native PDF", FAILED, f"the PDF cannot be read ({exc})"))
    found = [what for pattern, what in ACTIVE if re.search(pattern, data)]
    checks.append(Check(f"{label}: no active content", WARNING if found else OK,
                        ("contains " + ", ".join(found)) if found else "no JavaScript, actions or embedded files"))
    return checks


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------

@dataclass
class EnvelopeResult:
    source: str
    files: list[EnvelopeFile]
    main: EnvelopeFile | None
    checks: list[Check] = field(default_factory=list)
    signers: dict[str, list[str]] = field(default_factory=dict)
    dati_atto: list[str] = field(default_factory=list)


def _find_main(files: list[EnvelopeFile], main: str) -> EnvelopeFile | None:
    if main:
        wanted = main.lower()
        return next((f for f in files if f.name.lower() == wanted or Path(f.name).name.lower() == wanted), None)
    candidates = [f for f in files if f.base_suffix == ".pdf" and Path(f.name).name.lower() != DATI_ATTO]
    named = [f for f in candidates if MAIN_ACT_WORDS.search(Path(f.name).name) and
             not re.search(r"allegat|doc(umento)?_?\d", Path(f.name).name, re.IGNORECASE)]
    signed = [f for f in candidates if f.name.lower().endswith(".p7m")]
    return (named or signed or candidates or [None])[0]


def _signature_checks(item: EnvelopeFile, label: str, trust) -> tuple[list[Check], bytes | None, list[str]]:
    """The signature checks of one file and the PDF under the signature."""
    from engine.formats.signatures import read_signed_bytes
    from engine.formats.signatures.pades import count_signatures

    checks: list[Check] = []
    signers: list[str] = []
    pdf: bytes | None = None
    try:
        if item.name.lower().endswith(".p7m"):
            report = read_signed_bytes(item.data, Path(item.name).name, trust=trust)
            pdf = report.content
        elif item.data[:1024].lstrip().startswith(b"%PDF") and count_signatures(item.data):
            report = read_signed_bytes(item.data, Path(item.name).name, trust=trust)
            pdf = item.data
        else:
            if item.data[:1024].lstrip().startswith(b"%PDF"):
                pdf = item.data
            return [Check(f"{label}: signed", FAILED if label == "main act" else NOT_CHECKED,
                          "no digital signature (neither .p7m nor PAdES)")], pdf, signers
    except Exception as exc:                          # noqa: BLE001 - a damaged signature file
        return [Check(f"{label}: signature readable", FAILED, str(exc))], None, signers
    if not report.signatures:
        return [Check(f"{label}: signed", FAILED, "no signature found")], pdf, signers
    state = report.intact
    for signature in report.signatures:
        who = signature.cert.display_name if signature.cert else "unknown signer"
        signers.append(who + (" (qualified certificate)" if signature.cert and signature.cert.qualified else ""))
    verdict = {True: OK, False: FAILED, None: NOT_CHECKED}[state]
    checks.append(Check(f"{label}: signature valid", verdict, f"{len(report.signatures)} signature(s): "
                        + "; ".join(f"{s.cert.display_name if s.cert else '?'} - {s.verdict}"
                                    for s in report.signatures)))
    for signature in report.signatures:
        for check in signature.checks:
            if check.name == "certificate valid at signing time" and check.status == FAILED:
                checks.append(Check(f"{label}: certificate valid at signing time", FAILED, check.detail))
            if check.name == "changes after signing" and check.status == WARNING:
                checks.append(Check(f"{label}: unchanged after signing", WARNING, check.detail))
    return checks, pdf, signers


def check_envelope(path: Path, main: str = "", trust=None, max_envelope_mb: float = DEFAULT_MAX_ENVELOPE_MB) \
        -> EnvelopeResult:
    files, kind = envelope_files(path)
    result = EnvelopeResult(f"{Path(path).name} ({kind}, {len(files)} files)", files, _find_main(files, main))
    checks = result.checks
    if result.main is None:
        checks.append(Check("main act present", FAILED, f"'{main}' not found" if main else
                            "no PDF / signed PDF found that looks like the main act (name it with main)"))
    else:
        checks.append(Check("main act present", OK, result.main.name + ("" if main else " (recognised by its name / "
                                                                        "signature: name it with main if wrong)")))
        if result.main.base_suffix != ".pdf":
            checks.append(Check("main act is a PDF", FAILED, f"{result.main.name} is not a PDF"))
        signature_checks, pdf, signers = _signature_checks(result.main, "main act", trust)
        checks += signature_checks
        result.signers[result.main.name] = signers
        if pdf is not None:
            checks += native_pdf_checks(pdf, "main act")
        else:
            checks.append(Check("main act: native PDF", NOT_CHECKED, "the PDF under the signature could not be read"))
    # attachments
    for item in files:
        if item is result.main:
            continue
        name = Path(item.name).name
        if name.lower() == DATI_ATTO:
            continue
        if item.base_suffix not in ALLOWED_ATTACHMENTS:
            checks.append(Check(f"attachment {name}: format allowed", FAILED, f"{item.base_suffix or 'no extension'} "
                                "is not among the formats of the technical specifications"))
        if item.name.lower().endswith(".p7m") or (item.base_suffix == ".pdf" and b"/ByteRange" in item.data):
            signature_checks, _pdf, signers = _signature_checks(item, f"attachment {name}", trust)
            checks += [c for c in signature_checks if c.status != OK]
            result.signers[item.name] = signers
    attachments = [f for f in files if f is not result.main and Path(f.name).name.lower() != DATI_ATTO]
    if attachments and not any(c.name.startswith("attachment") and c.status == FAILED for c in checks):
        checks.append(Check("attachments: formats allowed", OK, f"{len(attachments)} attachment(s)"))
    # DatiAtto.xml
    dati = next((f for f in files if Path(f.name).name.lower() == DATI_ATTO), None)
    if dati is None:
        checks.append(Check("DatiAtto.xml present", WARNING, "not in the envelope (the e-filing software normally "
                            "adds it: check it is created at deposit time)"))
    else:
        try:
            result.dati_atto = dati_atto_fields(dati.data)
            checks.append(Check("DatiAtto.xml well formed", OK, f"{len(result.dati_atto)} fields"))
        except Exception as exc:                      # noqa: BLE001 - malformed or hostile XML
            checks.append(Check("DatiAtto.xml well formed", FAILED, str(exc)))
    # names and size
    bad_names = [Path(f.name).name for f in files if not SAFE_NAME.fullmatch(Path(f.name).name)]
    checks.append(Check("file names", WARNING if bad_names else OK,
                        ("spaces, accents or special characters in: " + ", ".join(bad_names[:20]) +
                         " (use only letters, digits, '_', '-', '.')") if bad_names else
                        "only letters, digits, '_', '-', '.'"))
    total = sum(len(f.data) for f in files)
    limit = max_envelope_mb * 1024 * 1024
    encoded = total * BASE64_GROWTH
    status = OK if encoded <= limit else (WARNING if total <= limit else FAILED)
    checks.append(Check("envelope size", status, f"{total / 1024 / 1024:.1f} MB of files, about "
                        f"{encoded / 1024 / 1024:.1f} MB once encoded in the PEC; limit {max_envelope_mb:g} MB "
                        "(signatures.pct_max_envelope_mb: check the limit currently in force)"))
    return result


def dati_atto_fields(data: bytes, limit: int = 60) -> list[str]:
    """The leaf elements of DatiAtto.xml as 'path: value' (its schema depends on the kind of act)."""
    from engine.formats.common.safety import safe_xml

    root = safe_xml(data)
    lines = [f"root: {root.tag.split('}')[-1]}"]

    def walk(node, prefix: str) -> None:
        for child in node:
            if len(lines) >= limit:
                return
            tag = child.tag.split("}")[-1] if isinstance(child.tag, str) else ""
            if not tag:
                continue
            path = f"{prefix}/{tag}" if prefix else tag
            text = " ".join((child.text or "").split())
            attributes = ", ".join(f"{k.split('}')[-1]}={v}" for k, v in child.attrib.items())
            if len(child):
                if attributes:
                    lines.append(f"{path} [{attributes}]")
                walk(child, path)
            else:
                lines.append(f"{path}: {text}" + (f" [{attributes}]" if attributes else ""))
    walk(root, "")
    return lines


def describe_envelope(result: EnvelopeResult) -> str:
    lines = [f"PCT envelope {result.source}", "Checklist of the basic technical requirements:"]
    lines += [f"  {check.line()}" for check in result.checks]
    if result.signers:
        lines.append("Signers:")
        lines += [f"  {name}: {', '.join(who) or '-'}" for name, who in result.signers.items()]
    lines.append("Files: " + "; ".join(f"{f.name} ({len(f.data) / 1024:.0f} KB)" for f in result.files[:60]))
    if result.dati_atto:
        lines.append("DatiAtto.xml:")
        lines += [f"  {line}" for line in result.dati_atto]
    failed = [c for c in result.checks if c.status == FAILED]
    lines.append(f"Outcome: {len(failed)} requirement(s) not met" if failed else
                 "Outcome: no technical problem found among the checks above")
    lines.append("Note: revocation and the EU trusted lists are not checked here (see digital_signature).")
    lines.append(f"Note: a checklist of technical requirements, not legal advice; the e-filing rules change, check "
                 f"the current technical specifications. {NOT_ADVICE}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Deposit receipts
# ---------------------------------------------------------------------------

def receipt_step(pec) -> str:
    for pattern, step in RECEIPT_STEPS:
        subjects = (pec.header_subject, pec.subject, pec.original.subject if pec.original else "")
        if any(pattern.search(subject or "") for subject in subjects):
            return step
    return {"accettazione": "acceptance of the deposit PEC (1st PEC, RdAC)",
            "avvenuta-consegna": "delivery to the court (2nd PEC, RdAC: the deposit is made)",
            "posta-certificata": "certified message", "errore-consegna": "NOT DELIVERED to the court",
            "non-accettazione": "NOT ACCEPTED by the sender's provider"}.get(pec.kind, pec.kind_text)


def describe_receipts(messages: list, notes: list[str] = ()) -> str:
    from engine.formats.signatures.pec import message_line

    lines = [f"PCT deposit receipts: {len(messages)} PEC message(s)"]
    ordered = sorted(messages, key=lambda p: (p.date.timestamp() if p.date else 0))
    for pec in ordered:
        lines.append(f"- {receipt_step(pec)}: {message_line(pec)}")
        for attachment in pec.other_attachments + [a for a in pec.original_attachments if a.name.lower().endswith(".xml")]:
            if attachment.name.lower().endswith(".xml") and attachment.name.lower() != "daticert.xml":
                try:
                    fields = dati_atto_fields(attachment.data, 25)
                except Exception as exc:              # noqa: BLE001 - malformed XML
                    fields = [f"not readable: {exc}"]
                lines.append(f"    {attachment.name}: " + "; ".join(fields))
    steps = [receipt_step(p) for p in ordered]
    if not any("2nd PEC" in s for s in steps):
        lines.append("Missing: the delivery receipt (2nd PEC): without it the deposit is not proved made")
    if not any("3rd PEC" in s for s in steps):
        lines.append("Not among these messages: the outcome of the automatic checks (3rd PEC)")
    if not any("4th PEC" in s for s in steps):
        lines.append("Not among these messages: the outcome of the court office (4th PEC)")
    lines += [f"Note: {note}" for note in notes]
    lines.append("Note: steps recognised by the PEC kind and the subject. Technical reading, not legal advice.")
    return "\n".join(lines)
