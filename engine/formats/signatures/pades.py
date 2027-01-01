"""
Signed PDFs (PAdES / PDF signatures, ISO 32000 12.8): every signature dictionary of the file, found through its
/ByteRange (the signature value must be stored in the raw file at the offsets the range leaves out, so it can never
hide in a compressed object stream).

For each signature:
  - the byte range: starts at 0, the gap holds exactly the /Contents hex string, and where it ends: the whole file,
    or an earlier revision followed by incremental updates (counted by their %%EOF markers);
  - the CMS inside /Contents verified over the bytes of the range (adbe.pkcs7.detached, ETSI.CAdES.detached; the
    SHA-1 digest of adbe.pkcs7.sha1 compared first); ETSI.RFC3161 document time-stamps verified as time-stamps;
    adbe.x509.rsa_sha1 (old, PKCS#1 in /Contents) is reported as not verified;
  - /M (signing time claimed in the PDF), /Name, /Reason, /Location, /ContactInfo, the field name (/T);
  - changes after the signature: the objects the later updates add (signatures, validation data /DSS and form
    widgets are expected; anything else is flagged) and the page text of the signed revision compared with the
    final file (pypdf), so "the document was modified after signing" says what changed.
"""

from __future__ import annotations

import io
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from engine.formats.signatures.certs import TrustList
from engine.formats.signatures.cms import CmsError, parse_signed_data, verify_signer
from engine.formats.signatures.crypto import digest
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, WARNING, Check, Report, Signature
from engine.formats.signatures.timestamps import verify_token

logger = logging.getLogger(__name__)

BYTE_RANGE = re.compile(rb"/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]")
OBJECT = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
# Objects a later signature or validation data (PAdES-LT / LTA) adds; with a later signature its appearance too
VALIDATION_OBJECTS = {"Sig", "DocTimeStamp", "DSS", "VRI", "XRef", "ObjStm", "OCSP", "CRL", "Cert", "Metadata"}
SIGNATURE_APPEARANCE = {"Catalog", "AcroForm", "Widget", "Annot", "XObject", "Form", "Font", "FontDescriptor", "Page",
                        "content stream", "object"}
MAX_TEXT_PAGES = 200


def _pdf_string_at(text: bytes, start: int) -> bytes:
    """The literal (...) or hex <...> string starting at start."""
    if text[start:start + 1] == b"<":
        end = text.find(b">", start)
        raw = re.sub(rb"\s", b"", text[start + 1:end if end > 0 else len(text)])
        try:
            return bytes.fromhex((raw + b"0" * (len(raw) % 2)).decode("ascii"))
        except ValueError:
            return b""
    depth, out, index = 0, bytearray(), start
    escapes = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f"}
    while index < len(text):
        char = text[index]
        if char == 0x5C:                                       # backslash
            index += 1
            nxt = text[index] if index < len(text) else 0
            if nxt in escapes:
                out += escapes[nxt]
            elif 0x30 <= nxt <= 0x37:
                digits = re.match(rb"[0-7]{1,3}", text[index:index + 3]).group(0)
                out.append(int(digits, 8) & 0xFF)
                index += len(digits) - 1
            elif nxt in (0x0A, 0x0D):
                pass
            else:
                out.append(nxt)
        elif char == 0x28:
            depth += 1
            if depth > 1:
                out.append(char)
        elif char == 0x29:
            depth -= 1
            if depth == 0:
                break
            out.append(char)
        else:
            out.append(char)
        index += 1
    return bytes(out)


def pdf_text(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    return raw.decode("latin-1")


def _string(dictionary: bytes, key: str) -> str:
    match = re.search(rb"/" + key.encode() + rb"\s*([(<])", dictionary)
    if not match or dictionary[match.start(1):match.start(1) + 2] == b"<<":
        return ""
    return pdf_text(_pdf_string_at(dictionary, match.start(1))).strip()


def _name(dictionary: bytes, key: str) -> str:
    match = re.search(rb"/" + key.encode() + rb"\s*/([^\s/<>\[\]()]+)", dictionary)
    return match.group(1).decode("latin-1") if match else ""


def pdf_date(text: str) -> datetime | None:
    match = re.match(r"D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?([Zz+\-])?(\d{2})?'?(\d{2})?", text or "")
    if not match:
        return None
    year, month, day, hour, minute, second, sign, tz_h, tz_m = match.groups()
    try:
        moment = datetime(int(year), int(month or 1), int(day or 1), int(hour or 0), int(minute or 0),
                          int(second or 0))
    except ValueError:
        return None
    offset = timedelta(hours=int(tz_h or 0), minutes=int(tz_m or 0))
    if sign == "-":
        offset = -offset
    return (moment - offset if sign in ("+", "-") else moment).replace(tzinfo=timezone.utc)


def _enclosing_object(data: bytes, position: int) -> tuple[int, int, bytes]:
    """(start, end, "N G") of the indirect object around position (best effort)."""
    starts = list(OBJECT.finditer(data, max(0, position - 200_000), position))
    if not starts:
        return max(0, position - 4000), data.find(b"endobj", position), b""
    last = starts[-1]
    end = data.find(b"endobj", position)
    return last.start(), end if end > 0 else len(data), last.group(1) + b" " + last.group(2)


def _field_name(data: bytes, reference: bytes) -> str:
    if not reference:
        return ""
    number, generation = reference.split()
    for match in re.finditer(rb"/V\s+" + number + rb"\s+" + generation + rb"\s+R\b", data):
        start, end, _ = _enclosing_object(data, match.start())
        name = _string(data[start:end], "T")
        if name:
            return name
    return ""


def _later_objects(tail: bytes) -> Counter:
    kinds: Counter = Counter()
    for match in OBJECT.finditer(tail):
        body = tail[match.end():match.end() + 600]
        end = body.find(b"endobj")
        body = body[:end] if end >= 0 else body
        names = re.findall(rb"/(?:Type|Subtype|FT)\s*/(\w+)", body)
        label = "/".join(dict.fromkeys(n.decode("latin-1") for n in names)) or (
            "content stream" if b"stream" in body else "object")
        kinds[label] += 1
    return kinds


def _page_texts(data: bytes) -> list[str] | None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=False)
        return [" ".join((page.extract_text() or "").split()) for page in reader.pages[:MAX_TEXT_PAGES]]
    except Exception as exc:                             # noqa: BLE001 - a damaged revision: no comparison
        logger.info("PDF text comparison skipped: %s", exc)
        return None


def _changes_after(data: bytes, end: int, final_texts: dict) -> Check:
    """What changed after the revision ending at end (final_texts: a cache of the final file's page texts, shared by
    the signatures of one file so the whole PDF is extracted once)."""
    tail = data[end:]
    updates = tail.count(b"%%EOF")
    kinds = _later_objects(tail)
    added = ", ".join(f"{k} x{v}" for k, v in kinds.most_common(8)) or "no readable objects"
    if "pages" not in final_texts:
        final_texts["pages"] = _page_texts(data)
    signed_pages, final_pages = _page_texts(data[:end]), final_texts["pages"]
    text_note = ""
    changed_text = False
    if signed_pages is not None and final_pages is not None:
        if len(signed_pages) != len(final_pages):
            text_note = f"; pages: {len(signed_pages)} signed, {len(final_pages)} now"
            changed_text = True
        else:
            changed = [str(i) for i, (a, b) in enumerate(zip(signed_pages, final_pages), 1) if a != b]
            changed_text = bool(changed)
            text_note = (f"; page text changed on page(s) {', '.join(changed[:20])}" if changed else
                         "; page text identical to the signed revision")
    parts = set().union(*(set(k.split("/")) for k in kinds)) if kinds else set()
    later_signature = bool(parts & {"Sig", "DocTimeStamp", "DSS"})
    benign = VALIDATION_OBJECTS | (SIGNATURE_APPEARANCE if later_signature else set())
    detail = (f"{updates} incremental update(s) after this signature ({len(tail):,} bytes): {added}{text_note}")
    if changed_text:
        return Check("changes after signing", WARNING, "the document was MODIFIED after this signature: " + detail +
                     ". What this signer signed is the earlier revision")
    if parts and parts <= benign:
        return Check("changes after signing", OK, "only later signatures / validation data: " + detail)
    return Check("changes after signing", WARNING, "objects were added or changed after this signature "
                 "(annotations, form values or attachments may differ): " + detail)


def signature_ranges(data: bytes) -> list[tuple[int, int, int, int, int]]:
    """(position, a, b, c, d) of every /ByteRange (duplicates removed)."""
    seen, found = set(), []
    for match in BYTE_RANGE.finditer(data):
        values = tuple(int(v) for v in match.groups())
        if values not in seen:
            seen.add(values)
            found.append((match.start(), *values))
    return found


def count_signatures(data: bytes) -> int:
    return len(signature_ranges(data))


def read_pdf_signatures(data: bytes, name: str, trust: TrustList | None = None) -> Report:
    report = Report(name, "PDF")
    ranges = signature_ranges(data)
    if not ranges:
        report.kind = "PDF without digital signatures"
        if b"/Type /Sig" in data or b"/FT /Sig" in data or b"/FT/Sig" in data:
            report.notes.append("an empty signature field is present (not signed yet)")
        return report
    final_texts: dict = {}
    for index, (position, a, b, c, d) in enumerate(ranges, 1):
        start, end_obj, reference = _enclosing_object(data, position)
        gap_ok = 0 <= a + b <= c <= len(data) and c + d <= len(data)
        gap = data[a + b:c] if gap_ok else b""
        dictionary = data[start:a + b] + data[c:end_obj] if gap_ok and start <= a + b <= c <= end_obj else \
            data[start:min(end_obj, start + 20000)]
        sub_filter = _name(dictionary, "SubFilter")
        field = _field_name(data, reference)
        label = f"PDF signature {index}" + (f" (field '{field}')" if field else "")
        kind = _name(dictionary, "Type")
        coverage: list[Check] = []
        if a != 0:
            coverage.append(Check("byte range", FAILED, f"does not start at the beginning of the file ({a})",
                                  integrity=True))
        stripped = gap.strip()
        if not gap_ok or not (stripped.startswith(b"<") and stripped.endswith(b">")):
            coverage.append(Check("byte range", FAILED, "the bytes left out are not just the signature value "
                                  "(part of the document is not covered)", integrity=True))
        end = c + d
        whole = gap_ok and not data[end:].strip()
        try:
            contents = bytes.fromhex(re.sub(rb"\s", b"", stripped[1:-1]).decode("ascii")) if stripped else b""
        except ValueError:
            contents = b""
        ranges_bytes = data[a:a + b] + data[c:c + d] if gap_ok else b""
        covered = (f"bytes 0-{a + b} and {c}-{end} of {len(data):,}: " +
                   ("the whole file" if whole else "an earlier revision of the file"))
        if sub_filter == "ETSI.RFC3161" or kind == "DocTimeStamp":
            stamp = verify_token(contents, ranges_bytes, f"the document up to byte {end:,}", trust,
                                 f"document time-stamp {index}")
            stamp.checks = coverage + stamp.checks
            if gap_ok and not whole:
                stamp.checks.append(_changes_after(data, end, final_texts))
            report.timestamps.append(stamp)
            continue
        claimed = pdf_date(_string(dictionary, "M"))
        signature = _verify_pdf_cms(contents, ranges_bytes, sub_filter, label, trust, claimed)
        signature.checks = coverage + signature.checks
        signature.extra["Coverage"] = covered
        if gap_ok and not whole:
            signature.checks.append(_changes_after(data, end, final_texts))
        for key, title in (("Name", "Name in the PDF"), ("Reason", "Reason"), ("Location", "Location"),
                           ("ContactInfo", "Contact")):
            value = _string(dictionary, key)
            if value:
                signature.extra[title] = value
        if claimed and signature.signing_time and signature.signing_time != claimed:
            signature.extra["/M in the PDF"] = claimed.strftime("%Y-%m-%d %H:%M:%S UTC")
        report.signatures.append(signature)
    count = len(report.signatures)
    report.kind = f"PDF with {count} signature(s)" + (f" and {len(report.timestamps)} document time-stamp(s)"
                                                      if report.timestamps else "")
    updates = data.count(b"%%EOF")
    report.details.append(f"Revisions: {updates} (%%EOF markers); file {len(data):,} bytes")
    return report


def _verify_pdf_cms(contents: bytes, ranges_bytes: bytes, sub_filter: str, label: str,
                    trust: TrustList | None, claimed: datetime | None = None) -> Signature:
    if sub_filter in ("adbe.x509.rsa_sha1",):
        return Signature(label, "adbe.x509.rsa_sha1 (old PKCS#1 PDF signature)",
                         checks=[Check("signature value", NOT_CHECKED, "old adbe.x509.rsa_sha1 format: not verified "
                                       "by CarlEgid", integrity=True)])
    try:
        signed = parse_signed_data(contents)
    except CmsError as exc:
        return Signature(label, sub_filter or "PDF signature",
                         checks=[Check("signature value", FAILED, f"/Contents is not a readable CMS ({exc})",
                                       integrity=True)])
    if not signed.signers:
        return Signature(label, sub_filter, checks=[Check("signature value", FAILED, "no signer", integrity=True)])
    content = ranges_bytes
    pre: list[Check] = []
    if sub_filter == "adbe.pkcs7.sha1":
        computed = digest("sha1", ranges_bytes)
        pre.append(Check("SHA-1 of the byte ranges", OK if signed.content == computed else FAILED,
                         "the signed digest" + ("" if signed.content == computed else " does NOT match the document"),
                         integrity=True))
        content = signed.content
    signature = verify_signer(signed, signed.signers[0], content, label, trust, claimed_time=claimed,
                              claimed_source="/M of the PDF, claimed by the signer's computer, not a trusted time")
    signature.checks = pre + signature.checks
    forms = {"ETSI.CAdES.detached": "PAdES (ETSI.CAdES.detached)", "adbe.pkcs7.detached": "PDF / PKCS#7 detached",
             "adbe.pkcs7.sha1": "PDF / PKCS#7 SHA-1"}
    base = forms.get(sub_filter, sub_filter or "PDF signature")
    if sub_filter == "ETSI.CAdES.detached":
        base = "PAdES-B-T (ETSI.CAdES.detached)" if signature.timestamps else "PAdES-B-B (ETSI.CAdES.detached)"
    signature.form = base
    if len(signed.signers) > 1:
        signature.notes.append(f"{len(signed.signers)} signers in one CMS: only the first is a PDF signer")
    return signature
