"""
What a verification found: Check (one verified fact), CertFacts (who signed, issued by whom, qualified or not),
Timestamp, Signature (one signer at one place of the file) and Report (one file), plus the text given to the model
and the user (describe_report).

Statuses of a Check: OK, FAILED, NOT_CHECKED (the verifier cannot or was not asked to check it: never read as a
failure), WARNING. An integrity check (integrity=True) is about the bytes: the content digest, the signature value,
the time-stamp imprint. A Signature is "intact" when all its integrity checks are OK, "ALTERED / INVALID" when one
failed, "not verified" when none could run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

OK, FAILED, NOT_CHECKED, WARNING = "ok", "FAILED", "not checked", "warning"
REVOCATION_NOT_CHECKED = ("Revocation (CRL / OCSP) not checked: it needs the internet and is done only when you ask "
                          "for it.")
NOT_ADVICE = "Technical verification, not legal advice."


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""
    integrity: bool = False

    def line(self) -> str:
        return f"[{self.status}] {self.name}" + (f": {self.detail}" if self.detail else "")


@dataclass
class CertFacts:
    subject: str = ""
    common_name: str = ""
    given_name: str = ""
    surname: str = ""
    fiscal_code: str = ""              # Italian codice fiscale (from serialNumber TINIT-..., IT:..., or the CN)
    fiscal_code_valid: bool | None = None
    organisation: str = ""
    organisation_id: str = ""          # organizationIdentifier (VATIT-...)
    title: str = ""
    email: str = ""
    country: str = ""
    issuer: str = ""
    issuer_cn: str = ""
    issuer_organisation: str = ""
    serial: str = ""
    not_before: datetime | None = None
    not_after: datetime | None = None
    key_usage: list[str] = field(default_factory=list)
    extended_key_usage: list[str] = field(default_factory=list)
    qc_statements: list[str] = field(default_factory=list)
    qualified: bool = False             # QcCompliance: EU qualified certificate (as the certificate says)
    qscd: bool = False                  # QcSSCD: the private key is in a qualified signature creation device
    policies: list[str] = field(default_factory=list)
    key: str = ""                       # "RSA 2048", "EC secp256r1"
    sha256: str = ""
    self_signed: bool = False

    @property
    def display_name(self) -> str:
        person = " ".join(part for part in (self.given_name, self.surname) if part)
        return self.common_name or person or self.subject or "(unknown)"


@dataclass
class Timestamp:
    gen_time: datetime | None = None
    tsa: str = ""
    policy: str = ""
    serial: str = ""
    hash_algorithm: str = ""
    hashed_message: bytes = b""
    covers: str = ""                    # what the imprint covers
    checks: list[Check] = field(default_factory=list)
    tsa_cert: CertFacts | None = None
    label: str = "time-stamp"

    @property
    def intact(self) -> bool | None:
        relevant = [c for c in self.checks if c.integrity]
        if any(c.status == FAILED for c in relevant):
            return False
        return True if relevant and all(c.status == OK for c in relevant) else None


@dataclass
class Signature:
    label: str
    form: str = ""                      # CAdES-BES, PKCS#7 / CMS, PAdES, XAdES-BES, XMLDSig...
    cert: CertFacts | None = None
    signing_time: datetime | None = None
    signing_time_source: str = ""
    digest_algorithm: str = ""
    signature_algorithm: str = ""
    checks: list[Check] = field(default_factory=list)
    timestamps: list[Timestamp] = field(default_factory=list)
    chain: list[CertFacts] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)          # format details (PDF reason / location, XML references...)
    certificates: list = field(default_factory=list, repr=False)   # cryptography certificates: signer, issuer...
    moment: datetime | None = None                     # the moment the certificate was checked at
    moment_trusted: bool = False                       # that moment comes from a trusted time-stamp

    @property
    def intact(self) -> bool | None:
        relevant = [c for c in self.checks if c.integrity]
        if any(c.status == FAILED for c in relevant):
            return False
        return True if relevant and all(c.status == OK for c in relevant) else None

    @property
    def verdict(self) -> str:
        state = self.intact
        if state is False:
            return "ALTERED / INVALID: the signature does not match the signed data"
        if state is None:
            return "integrity not verified"
        problems = [c for c in self.checks if not c.integrity and c.status == FAILED]
        return "intact" + (f", but {len(problems)} problem(s) with the certificate (see below)" if problems else "")


@dataclass
class Report:
    name: str
    kind: str
    signatures: list[Signature] = field(default_factory=list)
    timestamps: list[Timestamp] = field(default_factory=list)
    content: bytes | None = None
    content_name: str = ""
    content_kind: str = ""
    layers: int = 0
    notes: list[str] = field(default_factory=list)
    revocation_checked: bool = False
    details: list[str] = field(default_factory=list)   # format-specific lines (PDF coverage, XML references...)

    @property
    def intact(self) -> bool | None:
        states = [s.intact for s in self.signatures] + [t.intact for t in self.timestamps]
        if any(state is False for state in states):
            return False
        return True if states and all(state is True for state in states) else None


def when(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC") if moment else "unknown"


def mask_identifier(code: str) -> str:
    """A personal identifier shown only in part (the fiscal code: its first 6 letters come from the name)."""
    return code[:6] + "*" * max(0, len(code) - 6) if len(code) > 6 else "*" * len(code)


def cert_lines(cert: CertFacts, indent: str = "  ", show_identifiers: bool = False) -> list[str]:
    lines = [f"{indent}Signer: {cert.display_name}"]
    if cert.fiscal_code:
        valid = "" if cert.fiscal_code_valid is None else (" (check character ok)" if cert.fiscal_code_valid
                                                            else " (check character WRONG)")
        shown = cert.fiscal_code if show_identifiers else f"{mask_identifier(cert.fiscal_code)} (masked: ask to see it)"
        lines.append(f"{indent}Fiscal code: {shown}{valid}")
    if cert.organisation:
        lines.append(f"{indent}Organisation: {cert.organisation}" +
                     (f" ({cert.organisation_id})" if cert.organisation_id else ""))
    if cert.title:
        lines.append(f"{indent}Title / role: {cert.title}")
    if cert.email:
        lines.append(f"{indent}E-mail: {cert.email}")
    lines.append(f"{indent}Issued by: {cert.issuer_cn or cert.issuer}" +
                 (f" ({cert.issuer_organisation})" if cert.issuer_organisation and cert.issuer_organisation not in
                  (cert.issuer_cn or "") else ""))
    lines.append(f"{indent}Certificate valid: {when(cert.not_before)} to {when(cert.not_after)}; serial {cert.serial}")
    qualified = ("qualified certificate (QcCompliance)" if cert.qualified else
                 "not declared qualified (no QcCompliance statement)")
    if cert.qscd:
        qualified += ", key in a qualified signature device (QcSSCD)"
    lines.append(f"{indent}Qualification: {qualified}")
    if cert.qc_statements:
        lines.append(f"{indent}QC statements: {'; '.join(cert.qc_statements)}")
    if cert.key_usage:
        lines.append(f"{indent}Key usage: {', '.join(cert.key_usage)}")
    if cert.policies:
        lines.append(f"{indent}Policies: {', '.join(cert.policies[:6])}")
    if cert.key:
        lines.append(f"{indent}Key: {cert.key}")
    return lines


def timestamp_lines(stamp: Timestamp, indent: str = "  ") -> list[str]:
    state = {True: "intact", False: "DOES NOT MATCH", None: "not verified"}[stamp.intact]
    lines = [f"{indent}{stamp.label.capitalize()}: {when(stamp.gen_time)} by {stamp.tsa or '(TSA not named)'} "
             f"[{state}]"]
    if stamp.covers:
        lines.append(f"{indent}  covers: {stamp.covers}")
    if stamp.hash_algorithm:
        lines.append(f"{indent}  imprint: {stamp.hash_algorithm} {stamp.hashed_message.hex()[:64]}"
                     + (f"; serial {stamp.serial}" if stamp.serial else "")
                     + (f"; policy {stamp.policy}" if stamp.policy else ""))
    lines += [f"{indent}  {check.line()}" for check in stamp.checks]
    return lines


def signature_lines(signature: Signature, show_identifiers: bool = False) -> list[str]:
    lines = [f"{signature.label} ({signature.form}): {signature.verdict}"]
    if signature.cert:
        lines += cert_lines(signature.cert, show_identifiers=show_identifiers)
    else:
        lines.append("  Signer certificate: not found in the file")
    if signature.signing_time:
        lines.append(f"  Signing time: {when(signature.signing_time)} ({signature.signing_time_source})")
    algorithms = " / ".join(a for a in (signature.digest_algorithm, signature.signature_algorithm) if a)
    if algorithms:
        lines.append(f"  Algorithms: {algorithms}")
    for key, value in signature.extra.items():
        lines.append(f"  {key}: {value}")
    lines += [f"  {check.line()}" for check in signature.checks]
    for stamp in signature.timestamps:
        lines += timestamp_lines(stamp)
    if len(signature.chain) > 1:
        lines.append("  Chain: " + " -> ".join(c.display_name for c in signature.chain))
    lines += [f"  Note: {note}" for note in signature.notes]
    return lines


def describe_report(report: Report, show_identifiers: bool = False) -> str:
    """The report as text; personal identifiers (fiscal codes) masked unless show_identifiers."""
    total = len(report.signatures)
    state = report.intact
    if state is False:
        verdict = "ATTENTION: at least one signature or time-stamp does NOT match the data (altered or invalid)"
    elif state is True:
        verdict = "every signature and time-stamp matches the signed data (cryptographic integrity)"
    else:
        verdict = "integrity could not be fully verified (see the lines marked 'not checked')"
    head = f"{report.name}: {report.kind}"
    if report.layers > 1:
        head += f", {report.layers} nested signature levels"
    lines = [head, f"{total} signature(s), {len(report.timestamps)} separate time-stamp(s). Result: {verdict}."]
    changed = [s.label for s in report.signatures + report.timestamps
               if any(c.name == "changes after signing" and c.status == WARNING for c in s.checks)]
    if changed:
        lines.append(f"ATTENTION: the file was changed after {', '.join(changed)} (each signature covers only the "
                     "revision it signed: see 'changes after signing')")
    if report.content_name or report.content is not None:
        size = f", {len(report.content):,} bytes" if report.content is not None else ""
        kind = f", {report.content_kind}" if report.content_kind else ""
        lines.append(f"Signed content: {report.content_name or '(unnamed)'}{kind}{size}")
    lines += report.details
    for signature in report.signatures:
        lines.append("")
        lines += signature_lines(signature, show_identifiers)
    for stamp in report.timestamps:
        lines.append("")
        lines += timestamp_lines(stamp, "")
        if stamp.tsa_cert:
            lines.append(f"  TSA certificate: {stamp.tsa_cert.display_name}, issued by "
                         f"{stamp.tsa_cert.issuer_cn or stamp.tsa_cert.issuer}")
    notes = list(dict.fromkeys(report.notes))
    if not report.revocation_checked and (report.signatures or report.timestamps):
        notes.append(REVOCATION_NOT_CHECKED)
    notes.append(NOT_ADVICE)
    lines.append("")
    lines += [f"Note: {note}" for note in notes]
    return "\n".join(lines)
