"""
XML signatures: XMLDSig and XAdES (ETSI EN 319 132), enveloped (FatturaPA and most Italian XML), enveloping
(the data inside ds:Object) and detached (the data in another file).

Verified (lxml canonicalization, no network, no entity expansion):
  - every ds:Reference: same-document URIs ("" and "#id", xpointer(/) and xpointer(id('x'))), the transforms
    enveloped-signature, Canonical XML 1.0 inclusive / exclusive (with the InclusiveNamespaces PrefixList), with or
    without comments, base64, and the two XPath forms that only remove the signature
    (not(ancestor-or-self::ds:Signature), XPath Filter 2.0 subtract of the signatures). Canonical XML 1.1 is
    computed as 1.0, which gives the same bytes unless the data carries xml:id / xml:base attributes (then the
    reference is reported as not verified). External URIs are verified only when that file is given;
  - the digest of each reference, then the SignatureValue over the canonical SignedInfo (RSA PKCS#1 v1.5, RSA-PSS,
    ECDSA, DSA) with the certificate of ds:KeyInfo;
  - XAdES: SignedProperties covered by a reference, SigningTime (claimed), SigningCertificate / V2 digest compared
    with the certificate, SignaturePolicyIdentifier (EPES), SignatureTimeStamp (imprint over the canonical
    ds:SignatureValue element, TSA signature).
Not verified, and said so: other XPath / XSLT transforms, decrypt transforms, references to other files not given,
manifests (ds:Manifest references are listed, not checked), archive time-stamps.
"""

from __future__ import annotations

import base64
import copy
import re
from datetime import datetime, timezone
from pathlib import PurePosixPath

from cryptography.hazmat.primitives.serialization import Encoding

from engine.formats.signatures.certs import TrustList, build_chain, cert_facts, load_certificate, validity_check
from engine.formats.signatures.crypto import XML_DIGESTS, UnsupportedAlgorithm, digest, verify_xml_signature
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, WARNING, Check, Report, Signature

DS = "http://www.w3.org/2000/09/xmldsig#"
XADES_NAMESPACES = ("http://uri.etsi.org/01903/v1.3.2#", "http://uri.etsi.org/01903/v1.4.1#",
                    "http://uri.etsi.org/01903/v1.1.1#")
EXC_NS = "http://www.w3.org/2001/10/xml-exc-c14n#"
C14N = {   # algorithm -> (exclusive, with comments, 1.1)
    "http://www.w3.org/TR/2001/REC-xml-c14n-20010315": (False, False, False),
    "http://www.w3.org/TR/2001/REC-xml-c14n-20010315#WithComments": (False, True, False),
    EXC_NS: (True, False, False),
    EXC_NS + "WithComments": (True, True, False),
    "http://www.w3.org/2006/12/xml-c14n11": (False, False, True),
    "http://www.w3.org/2006/12/xml-c14n11#WithComments": (False, True, True),
}
DEFAULT_C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
ENVELOPED = DS + "enveloped-signature"
BASE64 = DS + "base64"
XPATH = "http://www.w3.org/TR/1999/REC-xpath-19991116"
XPATH_FILTER2 = "http://www.w3.org/2002/06/xmldsig-filter2"
SIGNED_PROPERTIES_TYPE = "#SignedProperties"
XML_NS = "http://www.w3.org/XML/1998/namespace"


class NotVerifiable(Exception):
    """A reference or transform this verifier does not implement: reported as not verified."""


def is_xml_signature(data: bytes) -> bool:
    head = data[:200_000]
    return b"http://www.w3.org/2000/09/xmldsig#" in head and re.search(rb"<([\w.-]+:)?Signature[\s>]", head) is not None


def _parse(data: bytes):
    from lxml import etree

    from engine.formats.common.safety import check_xml

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, remove_comments=False,
                             load_dtd=False)
    try:
        return etree.fromstring(check_xml(data), parser).getroottree()
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"malformed XML ({exc})") from exc


def _ds(element, name: str):
    return element.find(f"{{{DS}}}{name}")


def _xades(element, path: str):
    for namespace in XADES_NAMESPACES:
        found = element.find(".//" + path.replace("X:", f"{{{namespace}}}"))
        if found is not None:
            return found
    return None


def _xades_all(element, path: str) -> list:
    found = []
    for namespace in XADES_NAMESPACES:
        found += element.findall(".//" + path.replace("X:", f"{{{namespace}}}"))
    return found


def _text(element) -> str:
    return "".join(element.itertext()).strip() if element is not None else ""


def _b64(text: str) -> bytes:
    return base64.b64decode("".join(text.split()))


def _remove_keep_tail(element) -> None:
    """Removes element but not the text that follows it (lxml keeps the tail with the element)."""
    parent = element.getparent()
    if parent is None:
        return
    if element.tail:
        previous = element.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + element.tail
        else:
            parent.text = (parent.text or "") + element.tail
    parent.remove(element)


def canonicalize(node, algorithm: str, prefixes: list[str] | None = None) -> bytes:
    """The canonical bytes of an element or a whole document (ElementTree) with the given algorithm."""
    from lxml import etree

    if algorithm not in C14N:
        raise NotVerifiable(f"canonicalization {algorithm}")
    exclusive, comments, version_11 = C14N[algorithm]
    element = node.getroot() if hasattr(node, "getroot") else node
    if version_11 and any(key in (f"{{{XML_NS}}}id", f"{{{XML_NS}}}base")
                          for item in element.iter() if isinstance(item.tag, str) for key in item.attrib):
        raise NotVerifiable("Canonical XML 1.1 with xml:id / xml:base attributes")
    if not exclusive and not hasattr(node, "getroot") and node.getparent() is not None:
        inherited = {}
        for ancestor in node.iterancestors():
            for key, value in ancestor.attrib.items():
                if key.startswith(f"{{{XML_NS}}}") and key not in inherited and key not in node.attrib:
                    inherited[key] = value
        if inherited and not version_11:
            node = copy.deepcopy(node)                 # inclusive C14N 1.0 carries the inherited xml:* attributes
            for key, value in inherited.items():
                node.set(key, value)
    return etree.tostring(node, method="c14n", exclusive=exclusive, with_comments=comments,
                          inclusive_ns_prefixes=prefixes or None)


def _prefixes(transform) -> list[str] | None:
    inclusive = transform.find(f"{{{EXC_NS}}}InclusiveNamespaces") if transform is not None else None
    if inclusive is None:
        return None
    return [p if p != "#default" else None for p in (inclusive.get("PrefixList") or "").split()] or None


def _strip_signatures(tree) -> None:
    for element in list(tree.getroot().iter(f"{{{DS}}}Signature")):
        _remove_keep_tail(element)


def _is_signature_xpath(transform) -> bool:
    expression = " ".join(_text(transform.find(f"{{{DS}}}XPath")).split())
    return bool(re.fullmatch(r"not\(\s*ancestor-or-self::[\w.-]+:Signature\s*\)", expression))


def _is_signature_filter2(transform) -> bool:
    filters = transform.findall(f"{{{XPATH_FILTER2}}}XPath")
    return bool(filters) and all(
        f.get("Filter") == "subtract" and re.fullmatch(r"(/descendant::|//)[\w.-]+:Signature", " ".join(_text(f).split()))
        for f in filters)


def _signature_in(tree, index: int):
    return list(tree.getroot().iter(f"{{{DS}}}Signature"))[index]


def _dereference(uri: str, tree, signature_index: int, external: dict[str, bytes]):
    """(the referenced data: a copied ElementTree, an element of it, or bytes; the signature in the copy; comments)"""
    if uri is None:
        raise NotVerifiable("reference without URI (the application must supply the data)")
    if uri == "" or uri == "#xpointer(/)":
        copy_tree = copy.deepcopy(tree)
        return copy_tree, _signature_in(copy_tree, signature_index), uri == "#xpointer(/)"
    match = re.fullmatch(r"#xpointer\(id\(['\"]([^'\"]+)['\"]\)\)", uri)
    if uri.startswith("#") and not uri.startswith("#xpointer(") or match:
        identifier = match.group(1) if match else uri[1:]
        copy_tree = copy.deepcopy(tree)
        found = copy_tree.xpath("//*[@Id=$v or @ID=$v or @id=$v or @xml:id=$v]", v=identifier)
        if not found:
            raise NotVerifiable(f"element with Id '{identifier}' not found")
        if len(found) > 1:
            raise NotVerifiable(f"Id '{identifier}' is used {len(found)} times (ambiguous: a wrapping attack?)")
        return found[0], _signature_in(copy_tree, signature_index), False
    name = PurePosixPath(uri.split("?")[0].split("#")[0]).name
    if name in external:
        return external[name], None, False
    raise NotVerifiable(f"external file '{uri}' not given")


def _reference_bytes(reference, tree, signature_index: int, external: dict[str, bytes]) -> tuple[bytes, list[str]]:
    data, signature_copy, comments = _dereference(reference.get("URI"), tree, signature_index, external)
    steps = []
    transforms = reference.find(f"{{{DS}}}Transforms")
    for transform in (transforms if transforms is not None else []):
        if not isinstance(transform.tag, str):
            continue
        algorithm = transform.get("Algorithm")
        if algorithm == ENVELOPED:
            if isinstance(data, bytes):
                raise NotVerifiable("enveloped-signature transform on an external file")
            if signature_copy is not None and signature_copy.getparent() is not None:
                _remove_keep_tail(signature_copy)
            steps.append("enveloped")
        elif algorithm in C14N:
            if isinstance(data, bytes):
                data = _parse(data)
            data = canonicalize(data, algorithm, _prefixes(transform))
            steps.append(("exclusive " if C14N[algorithm][0] else "") + "C14N")
        elif algorithm == BASE64:
            text = data.decode("utf-8") if isinstance(data, bytes) else _text(data.getroot() if hasattr(data, "getroot")
                                                                               else data)
            data = _b64(text)
            steps.append("base64")
        elif not isinstance(data, bytes) and ((algorithm == XPATH and _is_signature_xpath(transform)) or
                                              (algorithm == XPATH_FILTER2 and _is_signature_filter2(transform))):
            _strip_signatures(data if hasattr(data, "getroot") else data.getroottree())
            steps.append("XPath (signatures removed)")
        else:
            raise NotVerifiable(f"transform {algorithm}")
    if not isinstance(data, bytes):
        algorithm = DEFAULT_C14N + ("#WithComments" if comments else "")
        data = canonicalize(data, algorithm)
    return data, steps


def _references(signed_info) -> list:
    return signed_info.findall(f"{{{DS}}}Reference")


def _signing_cert_check(signature_element, cert) -> Check | None:
    certs = _xades_all(signature_element, "X:SigningCertificateV2/X:Cert") or \
        _xades_all(signature_element, "X:SigningCertificate/X:Cert")
    if not certs:
        return None
    der = cert.public_bytes(Encoding.DER)
    for item in certs:
        method = item.find(f".//{{{DS}}}DigestMethod")
        value = item.find(f".//{{{DS}}}DigestValue")
        name = XML_DIGESTS.get(method.get("Algorithm") if method is not None else "")
        if not name or value is None:
            continue
        try:
            expected = _b64(_text(value))
        except ValueError:                             # damaged base64: this reference cannot match
            continue
        if digest(name, der) == expected:
            return Check("signing-certificate property", OK, "the signed reference matches the certificate in KeyInfo")
    return Check("signing-certificate property", FAILED, "the certificate in KeyInfo is NOT the one the signer "
                 "referenced (certificate substituted?)")


def _xml_time(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc) if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _verify_one(tree, element, index: int, trust: TrustList | None, external: dict[str, bytes],
                report: Report) -> Signature:
    from engine.formats.signatures.timestamps import verify_token

    result = Signature(f"XML signature {index}" + (f" (Id '{element.get('Id')}')" if element.get("Id") else ""),
                       "XMLDSig")
    position = list(tree.getroot().iter(f"{{{DS}}}Signature")).index(element)
    signed_info = _ds(element, "SignedInfo")
    if signed_info is None:
        result.checks.append(Check("SignedInfo", FAILED, "missing", integrity=True))
        return result
    properties = _xades(element, "X:SignedProperties")
    properties_id = properties.get("Id") if properties is not None else None
    covered_properties = False
    references = _references(signed_info)
    if not references:
        result.checks.append(Check("references", FAILED, "SignedInfo has no ds:Reference: the signature covers no data",
                                   integrity=True))
    for number, reference in enumerate(references, 1):
        uri = reference.get("URI")
        role = "signed properties" if (reference.get("Type", "").endswith(SIGNED_PROPERTIES_TYPE) or
                                       (properties_id and uri == f"#{properties_id}")) else "data"
        method = reference.find(f"{{{DS}}}DigestMethod")
        value = reference.find(f"{{{DS}}}DigestValue")
        label = f"reference {number} ({role}, URI '{uri}')" if uri is not None else f"reference {number} ({role})"
        try:
            name = XML_DIGESTS.get(method.get("Algorithm") if method is not None else "")
            if not name:
                raise NotVerifiable(f"digest method {method.get('Algorithm') if method is not None else '(none)'}")
            data, steps = _reference_bytes(reference, tree, position, external)
            good = digest(name, data) == _b64(_text(value))
            result.checks.append(Check(label, OK if good else FAILED, f"{name.upper()}"
                                       + (f" after {', '.join(steps)}" if steps else "")
                                       + ("" if good else ": the referenced data was CHANGED"), integrity=True))
            if role == "signed properties":
                covered_properties = good
            elif report.content is None:
                report.content = data                  # the bytes the first data reference signs
                if uri in ("", "#xpointer(/)"):
                    report.content_name = "the XML document itself (signature removed, canonical form)"
                elif uri.startswith("#"):
                    report.content_name = f"the element '{uri[1:]}'" + (" (decoded from base64)"
                                                                        if steps and steps[-1] == "base64" else "")
                else:
                    report.content_name = uri
        except NotVerifiable as exc:
            result.checks.append(Check(label, NOT_CHECKED, str(exc), integrity=True))
        except (ValueError, UnsupportedAlgorithm) as exc:
            result.checks.append(Check(label, FAILED, f"not computable ({exc})", integrity=True))
    # the certificate
    pool = []
    for node in element.iter(f"{{{DS}}}X509Certificate"):
        try:
            cert = load_certificate(_b64(_text(node)))
        except ValueError:
            cert = None
        if cert is not None:
            pool.append(cert)
    cert = pool[0] if pool else None
    if properties is not None:
        for candidate in pool:
            check = _signing_cert_check(element, candidate)
            if check is not None and check.status == OK:
                cert = candidate
                break
    method = _ds(signed_info, "SignatureMethod")
    canonical = _ds(signed_info, "CanonicalizationMethod")
    algorithm = method.get("Algorithm") if method is not None else ""
    result.signature_algorithm = algorithm.rsplit("#", 1)[-1]
    if cert is None:
        result.checks.append(Check("signer certificate", NOT_CHECKED, "no X509Certificate in KeyInfo"))
        # the reference digests alone prove nothing: whoever changed the data could recompute them
        result.checks.append(Check("signature value", NOT_CHECKED, "no certificate to verify it with", integrity=True))
    else:
        result.cert = cert_facts(cert)
        try:
            c14n = canonical.get("Algorithm") if canonical is not None else DEFAULT_C14N
            signed_bytes = canonicalize(signed_info, c14n, _prefixes(canonical))
            good = verify_xml_signature(cert.public_key(), algorithm, _b64(_text(_ds(element, "SignatureValue"))),
                                        signed_bytes)
            result.checks.append(Check("signature value", OK if good else FAILED,
                                       "verified over the canonical SignedInfo" if good else
                                       "does not verify with the certificate's key", integrity=True))
        except (NotVerifiable, UnsupportedAlgorithm) as exc:
            result.checks.append(Check("signature value", NOT_CHECKED, str(exc), integrity=True))
        except (ValueError, TypeError) as exc:
            result.checks.append(Check("signature value", FAILED, f"not readable ({exc})", integrity=True))
    # XAdES
    if properties is not None:
        result.form = "XAdES-BES"
        if not covered_properties:
            result.checks.append(Check("signed properties", FAILED if properties_id else WARNING,
                                       "the XAdES SignedProperties are not covered by a verified reference"))
        signing_time = _xades(element, "X:SigningTime")
        if signing_time is not None:
            result.signing_time = _xml_time(_text(signing_time))
            result.signing_time_source = "time claimed by the signer's computer, not a trusted time"
        if cert is not None:
            check = _signing_cert_check(element, cert)
            if check is not None:
                result.checks.append(check)
        if _xades(element, "X:SignaturePolicyIdentifier") is not None:
            result.form = "XAdES-EPES"
    for stamp_element in _xades_all(element, "X:SignatureTimeStamp"):
        encapsulated = next((e for e in stamp_element.iter()
                             if isinstance(e.tag, str) and e.tag.endswith("}EncapsulatedTimeStamp")), None)
        if encapsulated is None:
            continue
        stamp_c14n = stamp_element.find(f"{{{DS}}}CanonicalizationMethod")
        signature_value = _ds(element, "SignatureValue")
        try:
            stamped = canonicalize(signature_value, stamp_c14n.get("Algorithm") if stamp_c14n is not None
                                   else DEFAULT_C14N) if signature_value is not None else None
        except NotVerifiable:
            stamped = None
        try:
            token = _b64(_text(encapsulated))
        except ValueError as exc:
            result.notes.append(f"signature time-stamp not readable (damaged base64: {exc})")
            continue
        result.timestamps.append(verify_token(token, stamped, "the ds:SignatureValue element (XAdES-T)", trust,
                                              "signature time-stamp"))
        result.form = "XAdES-T"
    if element.find(f".//{{{DS}}}Manifest") is not None:
        result.notes.append("ds:Manifest references are present: listed in the signature, not verified")
    if cert is not None:
        from engine.formats.signatures.cms import stamp_order_check, trusted_stamps

        stamps = trusted_stamps(result)         # only a TSA anchored in the trust list gives a trusted time (review 2026-10-29)
        order = stamp_order_check(result)
        if order is not None:
            result.checks.append(order)
        moment, source = ((min(t.gen_time for t in stamps), "trusted time-stamp") if stamps else
                          (result.signing_time, result.signing_time_source) if result.signing_time else
                          (None, "now: the file has no signing time"))
        result.checks.append(validity_check(cert, moment, source))
        chain, chain_checks = build_chain(cert, pool, trust, moment)
        result.chain = [cert_facts(c) for c in chain]
        result.certificates, result.moment, result.moment_trusted = chain, moment, source == "trusted time-stamp"
        result.checks += chain_checks
    return result


def read_xml_signatures(data: bytes, name: str, trust: TrustList | None = None,
                        external: dict[str, bytes] | None = None) -> Report:
    tree = _parse(data)
    report = Report(name, "XML with digital signature (XMLDSig / XAdES)")
    signatures = list(tree.getroot().iter(f"{{{DS}}}Signature"))
    if not signatures:
        report.kind = "XML without digital signatures"
        return report
    root = tree.getroot()
    if root.tag == f"{{{DS}}}Signature":
        report.details.append("Enveloping signature: the data is inside the signature (ds:Object)")
    for index, element in enumerate(signatures, 1):
        report.signatures.append(_verify_one(tree, element, index, trust, external or {}, report))
    root_name = root.tag.split("}")[-1]
    report.details.append(f"Root element: {root_name}")
    if report.content is not None:
        from engine.formats.signatures.cms import sniff

        report.content_kind = sniff(report.content)
    return report
