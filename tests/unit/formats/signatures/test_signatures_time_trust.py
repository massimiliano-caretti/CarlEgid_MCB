"""
The trusted signing time (review 2026-10-29): a time-stamp gives the trusted moment only when its TSA chain is
anchored in the trust list. A token that verifies only against the certificate it carries itself (anyone can make
one) leaves the claimed time in charge, moment_trusted False, so neither an expired certificate nor a revocation is
softened by it; a time-stamp earlier than the claimed signing time is flagged.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

from cryptography.hazmat.primitives.asymmetric import ec

from engine.formats.signatures import asn1, read_signed_bytes
from engine.formats.signatures.certs import TrustList
from engine.formats.signatures.cms import read_cms
from engine.formats.signatures.model import FAILED, WARNING, Check
from tests.support.samples import signature_samples as S

CONTENT = b"contract"


def _forged_stamp_p7m():
    """A signer whose certificate expired 10 days ago, back-dated 400 days by a self-signed 'TSA'."""
    keys = S.pki()
    key = ec.generate_private_key(ec.SECP256R1())
    expired = S.Party(key, S._cert(S._name("EXPIRED SIGNER"), key, keys["ca"], False, days=(-3650, -10)))
    fake_key = ec.generate_private_key(ec.SECP256R1())
    fake = S.Party(fake_key, S._cert(S._name("Totally Real TSA"), fake_key, None, True))
    info = S.signer_info(expired, CONTENT, signing_time=S.NOW)
    tst = asn1.seq(asn1.integer(1), asn1.oid("1.3.6.1.4.1.99999.1"),
                   asn1.seq(asn1.algorithm(S.SHA256),
                            asn1.octet_string(hashlib.sha256(S.signature_value(info)).digest())),
                   asn1.integer(1), asn1.generalized_time(S.NOW - timedelta(days=400)))
    token = S.signed_data(tst, [S.signer_info(fake, tst, S.TST_INFO, signing_time=None)], [fake],
                          content_type=S.TST_INFO)
    info = S._replace_unsigned(info, [S._attribute("1.2.840.113549.1.9.16.2.14", token)])
    return S.signed_data(CONTENT, [info], [expired, keys["ca"], keys["root"]]), keys


def _checks(signature, name):
    return [c for c in signature.checks if c.name == name]


def test_self_signed_tsa_does_not_become_the_trusted_signing_time():
    p7m, keys = _forged_stamp_p7m()
    signature = read_cms(p7m, "x.pdf.p7m", trust=TrustList("test", [(keys["root"].cert, "Test Root")])).signatures[0]
    assert signature.timestamps[0].intact is True                   # the token itself is consistent...
    assert signature.moment_trusted is False and signature.moment == S.NOW      # ...but proves no time
    validity = _checks(signature, "certificate valid at signing time")[0]
    assert validity.status == FAILED and "not a trusted time" in validity.detail
    order = _checks(signature, "time-stamp order")[0]
    assert order.status == WARNING and "earlier than the claimed signing time" in order.detail


def test_revocation_is_not_softened_by_an_untrusted_time_stamp():
    from engine.formats.signatures.revocation import _judge

    signature = read_signed_bytes(S.cades(CONTENT, timestamp=True), "a.p7m").signatures[0]   # no trust list
    assert signature.timestamps[0].intact is True and signature.moment_trusted is False
    check = _judge(S.NOW + timedelta(days=5), signature, "test")
    assert isinstance(check, Check) and check.status == FAILED and "not a trusted time" in check.detail


def test_xades_time_stamp_trusted_only_with_an_anchored_tsa():
    keys = S.pki()
    data = S.xades_enveloped(timestamp=True)
    untrusted = read_signed_bytes(data, "fattura.xml").signatures[0]
    assert untrusted.timestamps and untrusted.moment_trusted is False
    trust = TrustList("test", [(keys["ca"].cert, "Test Qualified CA")])
    trusted = read_signed_bytes(data, "fattura.xml", trust=trust).signatures[0]
    assert trusted.moment_trusted is True
