"""
Digital signatures, time-stamps, certified e-mail and telematic court deposits (Italian and EU formats).

  asn1.py        BER / DER reader (positions kept: the signed bytes are sliced, never re-encoded) and DER writer
  crypto.py      digests and signature verification by OID / URI (cryptography)
  certs.py       certificate facts (CN, fiscal code, organisation, QC statements), validity, chain, local trust list
  cms.py         CAdES / PKCS#7 .p7m (attached, nested) and .p7s (detached)
  timestamps.py  RFC 3161 .tsr / .tst, RFC 5544 .tsd, Italian .m7m
  pades.py       signed PDFs: byte ranges, incremental updates after signing, document time-stamps
  xades.py       XMLDSig / XAdES (enveloped, enveloping, detached)
  revocation.py  OCSP / CRL, only when the user asks (network)
  pec.py         PEC certified e-mail (daticert.xml, postacert.eml, smime.p7s, receipts, chains, mbox)
  pct.py         Processo Civile Telematico envelopes and deposit receipts: a technical checklist
  model.py       the report (checks, signers, time-stamps) and its text

What is NEVER claimed: legal validity. The reports state cryptographic integrity, the certificate facts, the
signing time and where it comes from, and what was not checked: revocation (unless asked), the EU trusted lists
(unless a local trust list file is configured: signatures.trust_list_file).

Used by inspect_file / summarize_document (is_signature_file, describe_signed_file), the upload descriptions, the
knowledge index (load_signed_document: the signed content is indexed) and the tools of
engine/tools/formats/signatures.py (digital_signature, pec_mail, pct_check).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

SIGNATURE_SUFFIXES = (".p7m", ".p7s", ".tsd", ".m7m", ".tsr", ".tst")
CONTAINER_SUFFIXES = (".p7m", ".tsd", ".m7m")          # the signed content is inside


def is_signature_file(path: Path) -> bool:
    return Path(path).suffix.lower() in SIGNATURE_SUFFIXES


def sibling_content(path: Path) -> Path | None:
    """The file a detached .p7s / .tsr refers to: the same name without that suffix, in the same folder."""
    path = Path(path)
    if path.suffix.lower() not in (".p7s", ".tsr", ".tst"):
        return None
    candidate = path.with_suffix("")
    return candidate if candidate.is_file() and candidate != path else None


def trust_list(settings) -> object | None:
    from engine.formats.signatures.certs import load_trust_list

    section = getattr(settings, "signatures", None)
    return load_trust_list(str(getattr(section, "trust_list_file", "") or ""))


def read_signed_bytes(data: bytes, name: str, content: bytes | None = None, content_name: str = "", trust=None):
    """The Report of a signed / time-stamped file given as bytes (content: the detached data, when needed)."""
    from engine.formats.signatures import cms, timestamps
    from engine.formats.signatures.pades import read_pdf_signatures
    from engine.formats.signatures.xades import is_xml_signature, read_xml_signatures

    suffix = Path(name).suffix.lower()
    if suffix == ".m7m":
        return timestamps.read_m7m(data, name, trust)
    if data[:1024].lstrip().startswith(b"%PDF") or (suffix == ".pdf" and b"%PDF" in data[:1024]):
        return read_pdf_signatures(data, name, trust)
    stripped = data[:64].lstrip()
    if stripped.startswith(b"<") and is_xml_signature(data):
        external = {Path(content_name).name: content} if content is not None and content_name else {}
        return read_xml_signatures(data, name, trust, external)
    decoded = cms.decode_container(data)
    try:
        kind = cms.content_info(decoded)[0]
    except cms.CmsError:
        if suffix in (".tsr", ".tst") or timestamps.is_timestamp_token(data):
            return timestamps.read_tsr(data, name, content, trust, content_name)
        raise
    if kind == cms.TIMESTAMPED_DATA:
        return timestamps.read_tsd(decoded, name, trust)
    if kind == cms.SIGNED_DATA and timestamps.is_timestamp_token(decoded):
        return timestamps.read_tsr(decoded, name, content, trust, content_name)
    report = cms.read_cms(decoded, name, content, trust, content_name)
    _inner_signatures(report)
    return report


def _inner_signatures(report) -> None:
    """A signed content that carries its own signatures (a PAdES PDF inside a .p7m, a signed XML) is noted."""
    content = report.content or b""
    if content[:1024].lstrip().startswith(b"%PDF"):
        from engine.formats.signatures.pades import count_signatures

        count = count_signatures(content)
        if count:
            report.details.append(f"The signed PDF also carries {count} PDF signature(s) of its own: extract it and "
                                  "verify it to see them")
    elif content[:64].lstrip().startswith(b"<"):
        from engine.formats.signatures.xades import is_xml_signature

        if is_xml_signature(content):
            report.details.append("The signed XML also carries XML signatures of its own: extract it to verify them")


def read_signed_file(path: Path, content_path: Path | None = None, trust=None):
    """The Report of a file; a detached .p7s / .tsr finds its data in content_path or next to it."""
    path = Path(path)
    data = path.read_bytes()
    content_path = Path(content_path) if content_path else sibling_content(path)
    content = content_path.read_bytes() if content_path else None
    report = read_signed_bytes(data, path.name, content, content_path.name if content_path else "", trust)
    if content_path and report.content is None and content is not None:
        report.content_name = content_path.name
    return report


def describe_signed_file(path: Path, settings=None, content_path: Path | None = None,
                         show_identifiers: bool = False) -> str:
    from engine.formats.signatures.model import describe_report

    return describe_report(read_signed_file(path, content_path, trust_list(settings)), show_identifiers)


def short_description(path: Path, settings=None) -> str:
    """One line for an uploaded .p7m / .p7s / .tsd / .m7m / .tsr: content, signers, integrity."""
    report = read_signed_file(path, trust=trust_list(settings))
    signers = [s.cert.display_name for s in report.signatures if s.cert]
    state = {True: "intact", False: "ALTERED / INVALID", None: "not fully verified"}[report.intact]
    parts = [report.kind]
    if report.content_name:
        parts.append(f"content {report.content_name}" + (f" ({report.content_kind})" if report.content_kind else ""))
    if signers:
        parts.append(f"signed by {', '.join(dict.fromkeys(signers))}")
    if report.timestamps:
        stamp = report.timestamps[0]
        parts.append(f"time-stamp {stamp.gen_time:%Y-%m-%d %H:%M} UTC" if stamp.gen_time else "time-stamp")
    return "; ".join(parts) + f"; {state}"


def load_signed_document(path: Path):
    """The knowledge index of a .p7m / .tsd / .m7m: the signed content read by its own loader, plus the signers."""
    from engine.knowledge.loaders.documents import LoadedDocument, Section, extractor_for
    from engine.formats.signatures.model import describe_report

    path = Path(path)
    report = read_signed_file(path)
    summary = Section(describe_report(report), "signatures")
    if report.content is None or not report.content_name:
        return LoadedDocument([summary], path.stem, extractor="signatures")
    with tempfile.TemporaryDirectory(prefix="carlegid-signed-") as tmp:
        inner = Path(tmp) / Path(report.content_name).name
        inner.write_bytes(report.content)
        extractor = extractor_for(inner)
        if extractor is None:
            return LoadedDocument([summary], path.stem, extractor="signatures")
        document = extractor.load(inner)
    document.sections = [summary] + document.sections
    document.extractor = f"signatures+{document.extractor or extractor.name}"
    signers = [s.cert.display_name for s in report.signatures if s.cert]
    document.author = document.author or ", ".join(dict.fromkeys(signers))
    document.title = document.title or Path(report.content_name).stem
    return document
