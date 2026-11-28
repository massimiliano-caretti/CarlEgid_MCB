"""
Italian tax files: electronic invoices and Agenzia delle Entrate telematic files.

  fatturapa.py        FatturaPA FPA12 / FPR12 (1.2.x) and simplified FSM10: parse, checks, readable view, summary rows
  fatturapa_write.py  a FatturaPA invoice written from a JSON description and checked before it is saved
  cms.py              the content of a signed .p7m (minimal BER parse; the signature is verified by engine/formats/signatures)
  ade.py              LIPE XML, daily receipts XML, fixed-width supplies (CU, 770, F24 files), F24 rows check
  ids.py              check characters of Partita IVA and Codice Fiscale
  codes.py            code lists of the FatturaPA specifications (version cited there)

Entry points: is_fiscal_file / describe_path (inspect_file, the fiscal_files tool), collect_invoices (summary of
many invoices: files, .p7m, .zip, folders). Every result ends with NOTICE: a technical check, not tax advice.
The readable views mask the codes that identify a person (a person's codice fiscale, every IBAN: ids.mask_personal_ids)
unless mask=False (setting fiscal.mask_personal_ids); the summary spreadsheet keeps them (a file of the user).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

NOTICE = "Technical check of the file, not tax advice."
MAX_FILE_BYTES = 64 * 1024 * 1024
HEAD_BYTES = 4096
XML_MARKS = (b"FatturaElettronica", b"specificheTecniche:sco:ivp", b"DatiCorrispettivi",
             b"docs/xsd/fatture/messaggi")
ZIP_MEMBER = re.compile(r".+\.(xml|p7m)$", re.IGNORECASE)


@dataclass
class FiscalRead:
    """What one path holds: invoices, SdI notifications, AdE reports, and the members that could not be read."""
    invoices: list = field(default_factory=list)
    texts: list[str] = field(default_factory=list)          # SdI notifications, AdE reports (already readable)
    problems: list[str] = field(default_factory=list)
    skipped: int = 0                                         # members over the limit


def _head(path: Path) -> bytes:
    try:
        with Path(path).open("rb") as handle:
            return handle.read(HEAD_BYTES)
    except OSError:
        return b""


def _p7m_holds_fiscal_xml(path: Path) -> bool:
    from engine.formats.fiscal.cms import CmsError, extract_signed_content, looks_like_cms

    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return False
        data = path.read_bytes()
        if not looks_like_cms(data):
            return False
        content = extract_signed_content(data).content
    except (CmsError, OSError):
        return False
    return any(mark in content[:HEAD_BYTES] for mark in XML_MARKS)


def _zip_of_invoices(path: Path) -> bool:
    import zipfile

    from engine.formats.fiscal.fatturapa import SDI_FILE_NAME

    try:
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if not n.endswith("/") and not n.startswith("__MACOSX/")]
    except (zipfile.BadZipFile, OSError):
        return False
    leaves = [n.rsplit("/", 1)[-1] for n in names]
    return bool(leaves) and all(ZIP_MEMBER.match(n) for n in leaves) and any(SDI_FILE_NAME.match(n) for n in leaves)


def is_fiscal_file(path: Path) -> bool:
    """A FatturaPA invoice (.xml, .xml.p7m, a .zip of them), an SdI notification, a LIPE / receipts XML, or a
    fixed-width AdE supply (recognised by its content)."""
    from engine.formats.fiscal.ade import looks_like_records

    path = Path(path)
    if not path.is_file():
        return False
    name = path.name.lower()
    head = _head(path)
    if name.endswith(".xml"):
        return any(mark in head for mark in XML_MARKS)
    if name.endswith(".p7m"):
        return _p7m_holds_fiscal_xml(path)
    if name.endswith(".zip"):
        return _zip_of_invoices(path)
    return looks_like_records(head)


def _signature_note(layers: int, signers: int) -> str:
    return (f"Signed file (.p7m): {layers} signature envelope{'s' if layers > 1 else ''}, {signers} signer"
            f"{'s' if signers != 1 else ''} declared; the content was extracted, the signature itself was not "
            "verified here")


def read_bytes(data: bytes, name: str, result: FiscalRead) -> None:
    """Adds what one file's bytes hold to result (invoices parsed; other AdE / SdI files described)."""
    from engine.formats.fiscal import ade
    from engine.formats.fiscal.cms import CmsError, extract_signed_content, looks_like_cms
    from engine.formats.fiscal.fatturapa import (InvoiceError, describe_notification, is_invoice_root, notification_kind,
                                         parse_invoice, root_of)
    from engine.formats.common.safety import UnsafeDocument

    signature = ""
    if name.lower().endswith(".p7m") or looks_like_cms(data):
        try:
            signed = extract_signed_content(data)
        except CmsError as exc:
            result.problems.append(f"{name}: signed envelope not opened ({exc})")
            return
        data, signature = signed.content, _signature_note(signed.layers, signed.signers)
    if ade.looks_like_records(data[:HEAD_BYTES]):
        result.texts.append(ade.records_report(data, name).text())
        return
    try:
        root = root_of(data)
    except (InvoiceError, UnsafeDocument) as exc:
        result.problems.append(f"{name}: {exc}")
        return
    if is_invoice_root(root):
        invoice = parse_invoice(data, name)
        invoice.signature = signature
        result.invoices.append(invoice)
    elif notification_kind(root):
        result.texts.append(describe_notification(root, name))
    elif ade.xml_kind(root):
        result.texts.append(ade.describe_file(data, name, root))
    else:
        result.problems.append(f"{name}: not an invoice or Agenzia delle Entrate file (root element "
                               f"{root.tag.rsplit('}', 1)[-1]})")


def read_path(path: Path, max_invoices: int = 2000, result: FiscalRead | None = None) -> FiscalRead:
    """One file, a .zip of invoices or a folder (searched recursively for .xml / .p7m / .zip)."""
    import zipfile

    from engine.formats.common.safety import SafeZip, UnsafeDocument

    result = result or FiscalRead()
    path = Path(path)
    if path.is_dir():
        candidates = sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in (".xml", ".p7m", ".zip"))
        for candidate in candidates:
            if len(result.invoices) >= max_invoices:
                result.skipped += 1
                continue
            if candidate.suffix.lower() == ".zip" and not _zip_of_invoices(candidate):
                continue
            if candidate.suffix.lower() == ".xml" and not any(mark in _head(candidate) for mark in XML_MARKS):
                continue
            read_path(candidate, max_invoices, result)
        return result
    if path.stat().st_size > MAX_FILE_BYTES:
        result.problems.append(f"{path.name}: larger than {MAX_FILE_BYTES // 1048576} MB, not read")
        return result
    if path.suffix.lower() == ".zip":
        try:
            with SafeZip(path) as archive:
                for member in archive.namelist():
                    if member.endswith("/") or member.startswith("__MACOSX/") or not ZIP_MEMBER.match(member):
                        continue
                    if len(result.invoices) >= max_invoices:
                        result.skipped += 1
                        continue
                    try:
                        data = archive.read(member, MAX_FILE_BYTES)
                    except (UnsafeDocument, ValueError, KeyError) as exc:
                        result.problems.append(f"{path.name}/{member}: {exc}")
                        continue
                    read_bytes(data, f"{path.name}/{member}", result)
        except (UnsafeDocument, zipfile.BadZipFile) as exc:
            result.problems.append(f"{path.name}: {exc}")
        return result
    read_bytes(path.read_bytes(), path.name, result)
    return result


def describe_read(result: FiscalRead, max_full: int = 5, max_lines: int = 200, mask: bool = True) -> str:
    """The readable view: invoices in full up to max_full (then one line each), other files, problems, notice."""
    from engine.formats.fiscal.fatturapa import counts, describe_invoice
    from engine.formats.fiscal.ids import mask_personal_ids

    parts = []
    for index, invoice in enumerate(result.invoices):
        if index < max_full:
            parts.append(describe_invoice(invoice, max_lines))
        else:
            errors, warnings = counts(invoice.issues)
            body = invoice.bodies[0] if invoice.bodies else None
            parts.append(f"{invoice.source}: {body.doc_type if body else '?'} no. {body.number if body else '?'} of "
                         f"{body.date if body else '?'}, {invoice.supplier.name} -> {invoice.customer.name}, total "
                         f"{body.total if body and body.total is not None else '?'}; {errors} errors, {warnings} warnings")
    if len(result.invoices) > max_full:
        parts.insert(max_full, f"... {len(result.invoices) - max_full} more invoices, one line each (use the summary "
                               "action for a CSV / XLSX table of all of them):")
    parts.extend(result.texts)
    if result.skipped:
        parts.append(f"{result.skipped} more files not read (limit reached)")
    if result.problems:
        parts.append("Not read:\n" + "\n".join(f"  {p}" for p in result.problems[:50]))
    if not parts:
        parts.append("No invoice or Agenzia delle Entrate file found.")
    parts.append(NOTICE)
    text = "\n\n".join(parts)
    return mask_personal_ids(text) if mask else text


def describe_path(path: Path, max_full: int = 5, max_lines: int = 200, max_invoices: int = 2000,
                  mask: bool = True) -> str:
    return describe_read(read_path(Path(path), max_invoices), max_full, max_lines, mask)


def short_description(path: Path, mask: bool = True) -> str:
    """One line for an uploaded fiscal file."""
    from engine.formats.fiscal.ids import mask_personal_ids

    text = _short_description(path)
    return mask_personal_ids(text) if mask else text


def _short_description(path: Path) -> str:
    result = read_path(Path(path), 500)
    if result.invoices:
        from engine.formats.fiscal.fatturapa import counts

        first = result.invoices[0]
        body = first.bodies[0] if first.bodies else None
        errors = sum(counts(i.issues)[0] for i in result.invoices)
        if len(result.invoices) == 1 and body is not None:
            return (f"FatturaPA {first.version} {body.doc_type} no. {body.number} of {body.date}: {first.supplier.name} -> "
                    f"{first.customer.name}, total {body.total if body.total is not None else body.computed_total} "
                    f"{body.currency}; {errors} check errors" + (" (signed .p7m)" if first.signature else ""))
        return f"{len(result.invoices)} FatturaPA invoices; {errors} check errors in total"
    if result.texts:
        return result.texts[0].splitlines()[0]
    return "Italian tax file (not readable: " + "; ".join(result.problems[:2]) + ")"
