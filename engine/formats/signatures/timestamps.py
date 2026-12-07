"""
Time-stamps: RFC 3161 tokens and responses (.tsr / .tst), RFC 5544 TimeStampedData (.tsd) and the Italian .m7m
(a MIME message holding a .p7m and its .tsr).

verify_token():  a TimeStampToken (CMS SignedData of a TSTInfo): genTime, TSA, policy, serial, the message imprint
                 compared with the hash of the stamped bytes, the TSA's signature over the TSTInfo verified like any
                 CMS signature (engine/formats/signatures/cms.py), the TSA certificate valid at genTime. A token
                 without the TSA certificate (requested without certReq) takes it from the local trust list when
                 the list names that TSA (matched by issuer + serial or key identifier).
read_tsr():      a .tsr (TimeStampResp: PKIStatusInfo + token, or the token alone); the stamped file is the given
                 content or the file next to it with the same name minus .tsr.
read_tsd():      a .tsd: content (often a .p7m, then read as such) + one or more time-stamps; each later time-stamp
                 (a renewal) covers the DER of the previous TimeStampAndCRL (RFC 5544 section 4).
read_m7m():      a .m7m: the parts are classified by their content (signed data or time-stamp), the time-stamp
                 imprint compared with the .p7m bytes.
"""

from __future__ import annotations

import email
import email.policy

from engine.formats.signatures import asn1
from engine.formats.signatures.certs import TrustList
from engine.formats.signatures.cms import (SIGNED_DATA, TIMESTAMPED_DATA, TST_INFO, CmsError, content_info, decode_container,
                                   find_certificate, find_trusted_certificate, parse_signed_data, read_cms, sniff,
                                   strip_signature_suffixes, verify_signer)
from engine.formats.signatures.crypto import UnsupportedAlgorithm, algorithm_name, digest, digest_name
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, Check, Report, Timestamp

PKI_STATUS = {0: "granted", 1: "granted with modifications", 2: "rejection", 3: "waiting", 4: "revocation warning",
              5: "revocation notification"}


class TimestampError(ValueError):
    """Not a time-stamp that can be read."""


def _general_name(node: asn1.Node) -> str:
    """A GeneralName as text (directoryName: the attribute values; DNS / URI / e-mail: the string)."""
    try:
        if node.is_context(4):                         # directoryName [4] EXPLICIT Name
            values = []
            for rdn in node[0].children:
                for attribute in rdn.children:
                    values.append(attribute[1].text())
            return ", ".join(values)
        if node.cls == asn1.CONTEXT and node.tag in (1, 2, 6):
            return node.content.decode("ascii", errors="replace")
    except (asn1.Asn1Error, IndexError):
        pass
    return ""


def parse_tst_info(data: bytes) -> dict:
    try:
        node = asn1.parse(data)
        children = node.children
        info = {"policy": children[1].oid(), "hash_oid": children[2][0][0].oid(),
                "hashed": children[2][1].octets(), "serial": format(children[3].integer(), "X"),
                "gen_time": children[4].time(), "tsa": "", "nonce": None, "accuracy": ""}
        for child in children[5:]:
            if child.is_(asn1.UNIVERSAL, asn1.SEQUENCE):
                parts = []
                for part, unit in zip(child.children, ("s", "ms", "us")):
                    if part.is_(asn1.UNIVERSAL, asn1.INTEGER):
                        parts.append(f"{part.integer()} s")
                    elif part.cls == asn1.CONTEXT:
                        parts.append(f"{int.from_bytes(part.content, 'big')} {'ms' if part.tag == 0 else 'us'}")
                info["accuracy"] = " ".join(parts)
            elif child.is_(asn1.UNIVERSAL, asn1.INTEGER):
                info["nonce"] = child.integer()
            elif child.is_context(0):
                info["tsa"] = _general_name(child[0]) if child.constructed else ""
        return info
    except (asn1.Asn1Error, IndexError) as exc:
        raise TimestampError(f"damaged TSTInfo ({exc})") from exc


def verify_token(token: bytes, stamped: bytes | None, covers: str, trust: TrustList | None = None,
                 label: str = "time-stamp") -> Timestamp:
    """A TimeStampToken checked against the stamped bytes (None: the imprint is shown, not compared)."""
    stamp = Timestamp(label=label, covers=covers)
    try:
        signed = parse_signed_data(token)
        if signed.content_type != TST_INFO or signed.content is None:
            raise TimestampError("the token does not hold a TSTInfo")
        info = parse_tst_info(signed.content)
    except (CmsError, TimestampError) as exc:
        stamp.checks.append(Check("time-stamp token", FAILED, str(exc), integrity=True))
        return stamp
    stamp.gen_time, stamp.policy, stamp.serial = info["gen_time"], info["policy"], info["serial"]
    stamp.hashed_message = info["hashed"]
    try:
        name = digest_name(info["hash_oid"])
        stamp.hash_algorithm = algorithm_name(info["hash_oid"])
    except UnsupportedAlgorithm as exc:
        name = ""
        stamp.checks.append(Check("time-stamp imprint", NOT_CHECKED, str(exc), integrity=True))
    if name and stamped is not None:
        computed = digest(name, stamped)
        stamp.checks.append(Check("time-stamp imprint", OK if computed == info["hashed"] else FAILED,
                                  f"{name.upper()} of {covers}" + ("" if computed == info["hashed"] else
                                                                   ": the stamped data was changed (or is another file)"),
                                  integrity=True))
    elif name:
        stamp.checks.append(Check("time-stamp imprint", NOT_CHECKED, "the stamped file was not given", integrity=True))
    if not signed.signers:
        stamp.checks.append(Check("TSA signature value", FAILED, "the token carries no TSA signature: anyone could "
                                  "have written it", integrity=True))
    for signer in signed.signers[:1]:
        if find_certificate(signer, signed.certificates) is None:
            listed = find_trusted_certificate(signer, trust)
            if listed is not None:
                signed.certificates = [*signed.certificates, listed]
                stamp.checks.append(Check("TSA certificate source", OK, "not in the token: taken from the local "
                                          "trust list"))
        tsa = verify_signer(signed, signer, signed.content, "TSA", trust, tsa=True)
        for check in tsa.checks:
            if check.name == "certificate valid at signing time":
                check.name = "TSA certificate valid"
                check.status, check.detail = _tsa_validity(signed, signer, stamp)
            stamp.checks.append(Check(check.name if check.name.startswith("TSA") else f"TSA {check.name}",
                                      check.status, check.detail, check.integrity))
        stamp.tsa_cert = tsa.cert
    names = [stamp.tsa_cert.display_name] if stamp.tsa_cert else []
    if stamp.tsa_cert and stamp.tsa_cert.organisation and stamp.tsa_cert.organisation not in names[0]:
        names.append(stamp.tsa_cert.organisation)
    stamp.tsa = info["tsa"] or ", ".join(names)
    return stamp


def _tsa_validity(signed, signer, stamp: Timestamp) -> tuple[str, str]:
    cert = find_certificate(signer, signed.certificates)
    if cert is None or stamp.gen_time is None:
        return NOT_CHECKED, "no TSA certificate"
    if cert.not_valid_before_utc <= stamp.gen_time <= cert.not_valid_after_utc:
        return OK, "at the time-stamp's own time"
    return FAILED, "the time-stamp's time is outside the TSA certificate's validity"


def token_of_response(data: bytes) -> tuple[bytes, str]:
    """(token DER, status text) of a TimeStampResp, or of a bare token."""
    data = decode_container(data)
    try:
        root = asn1.parse(data)
        first = root[0]
    except (asn1.Asn1Error, IndexError) as exc:
        raise TimestampError(f"not a time-stamp ({exc})") from exc
    if first.is_(asn1.UNIVERSAL, asn1.OID):
        return root.raw, ""                                  # a bare ContentInfo (.tst)
    status = PKI_STATUS.get(first[0].integer(), str(first[0].integer()))
    if len(root.children) < 2:
        raise TimestampError(f"time-stamp response without a token (status: {status})")
    return root[1].raw, status


def is_timestamp_token(data: bytes) -> bool:
    try:
        token, _ = token_of_response(data)
        return parse_signed_data(token).content_type == TST_INFO
    except (TimestampError, CmsError, ValueError):
        return False


def read_tsr(data: bytes, name: str, stamped: bytes | None = None, trust: TrustList | None = None,
             stamped_name: str = "") -> Report:
    token, status = token_of_response(data)
    report = Report(name, "RFC 3161 time-stamp response (.tsr)" if status else "RFC 3161 time-stamp token")
    if status:
        report.details.append(f"Response status: {status}")
    covered = stamped_name or strip_signature_suffixes(name)
    report.timestamps.append(verify_token(token, stamped, covered, trust))
    if stamped is None:
        report.notes.append(f"the stamped file ({covered}) was not given: the imprint is shown but not compared")
    else:
        report.content, report.content_name, report.content_kind = stamped, covered, sniff(stamped)
    return report


def read_tsd(data: bytes, name: str, trust: TrustList | None = None) -> Report:
    """RFC 5544 TimeStampedData: the content and its chain of time-stamps; a .p7m content is verified too."""
    try:
        content_type, node = content_info(decode_container(data))
        if content_type != TIMESTAMPED_DATA:
            raise TimestampError("not a TimeStampedData (.tsd)")
        children = node.children
        data_uri = meta = content = None
        evidence = None
        for child in children[1:]:
            if child.is_(asn1.UNIVERSAL, asn1.IA5_STRING):
                data_uri = child.text()
            elif child.is_(asn1.UNIVERSAL, asn1.SEQUENCE):
                meta = child
            elif child.is_(asn1.UNIVERSAL, asn1.OCTET_STRING):
                content = child.octets()
            elif child.is_context(0):
                evidence = child
            elif child.cls == asn1.CONTEXT:
                raise TimestampError("evidence records (ERS) are not supported, only time-stamp tokens")
    except (CmsError, asn1.Asn1Error, IndexError) as exc:
        raise TimestampError(f"damaged .tsd ({exc})") from exc
    file_name, hash_protected = "", False
    if meta is not None:
        for item in meta.children:
            if item.is_(asn1.UNIVERSAL, asn1.BOOLEAN):
                hash_protected = item.boolean()
            elif item.is_(asn1.UNIVERSAL, asn1.UTF8_STRING):
                file_name = item.text()
    inner_name = file_name or strip_signature_suffixes(name)
    report = Report(name, "RFC 5544 time-stamped data (.tsd)")
    if data_uri:
        report.details.append(f"Data URI: {data_uri}")
    items = evidence.children if evidence is not None else []
    if not items:
        report.notes.append("no time-stamp token in the .tsd")
    previous: bytes | None = None
    for index, item in enumerate(items, 1):
        token = item[0].raw if item.is_(asn1.UNIVERSAL, asn1.SEQUENCE) and item[0].is_(asn1.UNIVERSAL, asn1.SEQUENCE) \
            else item.raw
        if index == 1:
            stamped = content
            if stamped is not None and hash_protected and meta is not None:
                stamped = meta.raw + content            # metaData protected by the hash with the content
            stamp = verify_token(token, stamped, f"the content {inner_name}" if content is not None else "the content "
                                 "(not inside the .tsd: detached)", trust)
        else:
            stamp = verify_token(token, previous, f"the previous time-stamp {index - 1} (renewal)", trust,
                                 f"renewal time-stamp {index - 1}")
        report.timestamps.append(stamp)
        previous = item.raw
    if content is None:
        return report
    report.content, report.content_name = content, inner_name
    report.content_kind = sniff(content)
    if report.content_kind.startswith("signed data") or inner_name.lower().endswith(".p7m"):
        try:
            inner = read_cms(content, inner_name, trust=trust)
        except (CmsError, ValueError) as exc:
            report.notes.append(f"the content looks signed but was not read ({exc})")
            return report
        report.signatures, report.layers = inner.signatures, inner.layers
        report.content, report.content_kind = inner.content, inner.content_kind
        report.content_name = inner.content_name
        report.details += inner.details
        report.kind = "RFC 5544 time-stamped data (.tsd) holding a signed file (.p7m)"
    return report


def read_m7m(data: bytes, name: str, trust: TrustList | None = None) -> Report:
    """The Italian .m7m: a MIME message with the .p7m and its time-stamp."""
    message = email.message_from_bytes(data, policy=email.policy.compat32)
    signed_part = stamp_part = signed_raw = None
    signed_name = ""
    for part in message.walk():
        if part.is_multipart():
            continue
        payload = part.get_payload(decode=True) or b""
        if not payload:
            continue
        try:
            kind = content_info(decode_container(payload))[0]
        except CmsError:
            if is_timestamp_token(payload):
                stamp_part = payload
            continue
        if kind == SIGNED_DATA:
            if is_timestamp_token(payload):
                stamp_part = payload
            else:
                signed_raw, signed_name = payload, part.get_filename() or ""
                signed_part = decode_container(payload)
    if signed_part is None:
        raise TimestampError("no signed file (.p7m) found in the .m7m")
    inner_name = signed_name or strip_signature_suffixes(name) + ".p7m"
    report = read_cms(signed_part, inner_name, trust=trust)
    report.name, report.kind = name, "M7M (signed file + time-stamp in one MIME message)"
    if stamp_part is None:
        report.notes.append("no time-stamp found in the .m7m")
    else:
        token, _ = token_of_response(stamp_part)
        stamp = verify_token(token, signed_raw, f"the signed file {inner_name}", trust)
        if stamp.intact is False and signed_raw != signed_part:     # stamped after decoding a base64 .p7m
            stamp = verify_token(token, signed_part, f"the signed file {inner_name}", trust)
        report.timestamps.append(stamp)
    return report
