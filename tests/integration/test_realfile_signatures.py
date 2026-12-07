"""
T45 (the part that needs no real practice file): signed and time-stamped files made by an independent program, the
openssl CLI, read by CarlEgid (engine/formats/signatures, digital_signature, inspect_file), and CarlEgid's own
signed samples read by independent verifiers (poppler's pdfsig, openssl cms / ts -verify):

  - a small PKI made only with the openssl CLI: root, qualified CA (QC statements and policy written by openssl's
    own ASN.1 generator), an RSA signer with an Italian fiscal code, an EC second signer, a time-stamp authority;
  - CAdES-BES .p7m (DER and streamed BER), RSA-PSS, a nested .p7m.p7m, two signers on one level (cms -resign),
    a detached .p7s: signer, claimed signing time, ESS signing-certificate v2, the chain anchored in a local trust
    list, the content extracted byte-exact, and tampered copies flagged;
  - RFC 3161 responses and bare tokens from `openssl ts -reply` (ESS v1 and v2, nonce, TSA name), and a .tsd whose
    RFC 5544 envelope is written here around an openssl token (openssl cannot write a .tsd): genTime, TSA,
    imprint, and a changed file flagged;
  - the other way: the PAdES PDF of tests/support/samples/signature_samples.py is seen as validly signed by pdfsig
    (and its tampered copy as not valid), the sample .p7m / .p7s / .tsr pass openssl's own verification.

Still blocked (T45): real practice files (SDI invoices, smart-card / remote signatures from a qualified provider,
PEC receipts from a provider, PCT deposits, CBI / camt.053 statements, XBRL) belong to the owner or need accounts.

Skipped with the reason when the openssl program (or, for its tests, pdfsig) is not installed.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.formats.signatures import asn1, read_signed_bytes, read_signed_file
from engine.formats.signatures.certs import load_trust_list
from engine.formats.signatures.model import FAILED, OK, describe_report
from tests.support.samples.signature_samples import CF, fiscal_code

OPENSSL = shutil.which("openssl")
PDFSIG = shutil.which("pdfsig")
pytestmark = pytest.mark.skipif(OPENSSL is None, reason="the openssl program is not installed")
needs_pdfsig = pytest.mark.skipif(PDFSIG is None, reason="poppler's pdfsig is not installed (poppler-utils)")

SECOND_CF = fiscal_code("BNCNNA85M41F205")
TSA_POLICY = "1.3.6.1.4.1.99999.7.1"
# binary content with CR LF, NUL and high bytes: -binary must keep it byte-exact through signing and extraction
CONTENT = (b"%PDF-1.4\r\n% contratto di prestazione d'opera\r\n" + bytes(range(256)) + b"\r\n%%EOF\r\n") * 4

EXTENSIONS = """
[ca]
basicConstraints = critical, CA:TRUE
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
[signer]
basicConstraints = critical, CA:FALSE
keyUsage = critical, nonRepudiation
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
certificatePolicies = 0.4.0.194112.1.2
1.3.6.1.5.5.7.1.3 = ASN1:SEQUENCE:qc_statements
[qc_statements]
compliance = SEQUENCE:qc_compliance
sscd = SEQUENCE:qc_sscd
type = SEQUENCE:qc_type
[qc_compliance]
id = OID:0.4.0.1862.1.1
[qc_sscd]
id = OID:0.4.0.1862.1.4
[qc_type]
id = OID:0.4.0.1862.1.6
types = SEQUENCE:qc_type_list
[qc_type_list]
esign = OID:0.4.0.1862.1.6.1
[tsa]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, timeStamping
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
"""


def tsa_config(folder: Path) -> str:
    common = f"""
dir = {folder}
serial = {folder}/tsaserial
crypto_device = builtin
signer_cert = {folder}/tsa.pem
certs = {folder}/chain.pem
signer_key = {folder}/tsa.key
default_policy = {TSA_POLICY}
digests = sha256, sha384, sha512
accuracy = secs:1, millisecs:500, microsecs:100
ordering = yes
tsa_name = yes
ess_cert_id_chain = no
"""
    return (f"[tsa]\ndefault_tsa = tsa_v2\n[tsa_v2]\n{common}signer_digest = sha256\ness_cert_id_alg = sha256\n"
            f"[tsa_v1]\n{common}signer_digest = sha256\ness_cert_id_alg = sha1\n")


def ssl(*args: str, cwd: Path) -> str:
    done = subprocess.run([OPENSSL, *args], cwd=cwd, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, f"openssl {' '.join(args)}: {done.stderr}"
    return done.stdout + done.stderr


def key_and_cert(folder: Path, name: str, subject: str, issuer: str, extensions: str, serial: int, kind: str) -> None:
    key = ["-newkey", "rsa:2048"] if kind == "rsa" else ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256"]
    ssl("req", *key, "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", subject, cwd=folder)
    ssl("x509", "-req", "-in", f"{name}.csr", "-CA", f"{issuer}.pem", "-CAkey", f"{issuer}.key", "-out", f"{name}.pem",
        "-days", "700", "-extfile", "ext.cnf", "-extensions", extensions, "-set_serial", str(serial), "-sha256",
        cwd=folder)


@pytest.fixture(scope="module")
def pki(tmp_path_factory) -> Path:
    """The PKI, every key and certificate made by the openssl CLI."""
    folder = tmp_path_factory.mktemp("openssl_pki")
    (folder / "ext.cnf").write_text(EXTENSIONS)
    (folder / "tsa.cnf").write_text(tsa_config(folder))
    (folder / "tsaserial").write_text("1001\n")
    ssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-384", "-nodes", "-keyout", "root.key",
        "-out", "root.pem", "-days", "3650", "-subj", "/C=IT/O=Realfile Trust Services/CN=Realfile Root CA",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        cwd=folder)
    key_and_cert(folder, "ca", "/C=IT/O=Realfile Trust Services/CN=Realfile Qualified CA", "root", "ca", 2, "ec")
    key_and_cert(folder, "signer", f"/C=IT/O=Studio Legale Realfile/organizationIdentifier=VATIT-01234567890"
                 f"/serialNumber=TINIT-{CF}/SN=ROSSI/GN=MARIO/CN=ROSSI MARIO", "ca", "signer", 3, "rsa")
    key_and_cert(folder, "second", f"/C=IT/serialNumber=TINIT-{SECOND_CF}/CN=BIANCHI ANNA", "ca", "signer", 4, "ec")
    key_and_cert(folder, "tsa", "/C=IT/O=Realfile Trust Services/CN=Realfile TSA", "ca", "tsa", 5, "ec")
    (folder / "chain.pem").write_bytes((folder / "ca.pem").read_bytes() + (folder / "root.pem").read_bytes())
    (folder / "contratto.pdf").write_bytes(CONTENT)
    return folder


def sign(pki: Path, out: str, source: str = "contratto.pdf", *extra: str, who: str = "signer",
         detached: bool = False) -> Path:
    ssl("cms", "-sign", "-cades", "-binary", *([] if detached else ["-nodetach"]), "-md", "sha256",
        "-in", source, "-signer", f"{who}.pem", "-inkey", f"{who}.key", "-certfile", "chain.pem",
        "-outform", "DER", "-out", out, *extra, cwd=pki)
    return pki / out


def stamp(pki: Path, data: str, out: str, section: str = "tsa_v2", token: bool = False) -> Path:
    ssl("ts", "-query", "-data", data, "-sha256", "-cert", "-out", f"{out}.tsq", cwd=pki)
    ssl("ts", "-reply", "-config", "tsa.cnf", "-section", section, "-queryfile", f"{out}.tsq", "-out", out,
        *(["-token_out"] if token else []), cwd=pki)
    return pki / out


def trust(pki: Path):
    return load_trust_list(str(pki / "root.pem"))


def check(item, name: str):
    found = [c for c in item.checks if c.name == name]
    assert found, f"no check {name}: {[c.line() for c in item.checks]}"
    return found[0]


def flipped(data: bytes, inside: bytes) -> bytes:
    """data with one bit changed in the middle of the first occurrence of inside."""
    at = data.index(inside) + len(inside) // 2
    return data[:at] + bytes([data[at] ^ 0x01]) + data[at + 1:]


def assert_recent(moment: datetime | None) -> None:
    assert moment is not None and abs(datetime.now(timezone.utc) - moment) < timedelta(minutes=15)


def assert_rossi(signature) -> None:
    cert = signature.cert
    assert cert.common_name == "ROSSI MARIO" and cert.given_name == "MARIO" and cert.surname == "ROSSI"
    assert cert.fiscal_code == CF and cert.fiscal_code_valid
    assert cert.organisation == "Studio Legale Realfile" and cert.organisation_id == "VATIT-01234567890"
    assert cert.issuer_cn == "Realfile Qualified CA" and cert.qualified and cert.qscd
    assert "non-repudiation" in cert.key_usage and cert.policies == ["QCP-n-qscd (qualified, natural person, QSCD)"]
    assert cert.key == "RSA 2048"


# --------------------------------------------------------------------------- #
# CAdES made by openssl
# --------------------------------------------------------------------------- #

def test_openssl_cades_p7m_signer_time_chain_and_content(pki):
    report = read_signed_file(sign(pki, "contratto.pdf.p7m"), trust=trust(pki))
    assert report.intact is True and report.layers == 1
    assert report.content == CONTENT and report.content_name == "contratto.pdf" and report.content_kind == "PDF"
    signature = report.signatures[0]
    assert signature.form == "CAdES-BES"
    assert check(signature, "content digest").status == OK and check(signature, "signature value").status == OK
    assert check(signature, "signing-certificate attribute").status == OK
    assert "ESS v2" in check(signature, "signing-certificate attribute").detail
    assert check(signature, "certificate valid at signing time").status == OK
    assert check(signature, "trust").status == OK
    assert [c.common_name for c in signature.chain] == ["ROSSI MARIO", "Realfile Qualified CA", "Realfile Root CA"]
    assert_rossi(signature)
    assert_recent(signature.signing_time)
    assert "not a trusted time" in signature.signing_time_source
    assert signature.digest_algorithm == "SHA256" and signature.signature_algorithm == "RSA"
    text = describe_report(report)
    assert "every signature and time-stamp matches" in text and CF not in text


def test_openssl_streamed_ber_and_rsa_pss_and_ec_signers(pki):
    streamed = sign(pki, "streamed.pdf.p7m", "contratto.pdf", "-stream")
    raw = streamed.read_bytes()
    assert raw[1] == 0x80                                   # indefinite length: BER, as openssl streams it
    report = read_signed_file(streamed)
    assert report.intact is True and report.content == CONTENT
    pss = read_signed_file(sign(pki, "pss.pdf.p7m", "contratto.pdf", "-keyopt", "rsa_padding_mode:pss"))
    assert pss.intact is True and "PSS" in pss.signatures[0].signature_algorithm.upper()
    ec = read_signed_file(sign(pki, "ec.pdf.p7m", who="second"))
    assert ec.intact is True and ec.signatures[0].cert.fiscal_code == SECOND_CF
    assert "EC" in ec.signatures[0].cert.key


@pytest.mark.parametrize("form, options", [
    ("pem", ["-outform", "PEM"]),                       # -----BEGIN CMS-----
    ("smime", ["-outform", "SMIME"]),                   # MIME headers + base64, as mail clients save a .p7m
    ("keyid", ["-keyid"]),                              # signer named by subject key identifier (CMS version 3)
    ("sha512", ["-md", "sha512"]),
    ("nosmimecap", ["-nosmimecap"]),
])
def test_openssl_output_forms_and_options(pki, form, options):
    report = read_signed_file(sign(pki, f"{form}.pdf.p7m", "contratto.pdf", *options), trust=trust(pki))
    signature = report.signatures[0]
    assert report.intact is True and report.content == CONTENT and signature.form == "CAdES-BES"
    assert check(signature, "trust").status == OK
    if form == "sha512":
        assert signature.digest_algorithm == "SHA512"
    if form == "smime":
        assert (pki / f"{form}.pdf.p7m").read_bytes().startswith(b"MIME-Version")


def test_openssl_nested_p7m_and_two_signers_on_one_level(pki):
    sign(pki, "nested.pdf.p7m")
    nested = read_signed_file(sign(pki, "nested.pdf.p7m.p7m", "nested.pdf.p7m", who="second"), trust=trust(pki))
    assert nested.layers == 2 and nested.intact is True and nested.content == CONTENT
    assert nested.content_name == "nested.pdf"
    assert [s.cert.common_name for s in nested.signatures] == ["BIANCHI ANNA", "ROSSI MARIO"]
    assert all("level" in s.label for s in nested.signatures)
    sign(pki, "both.pdf.p7m")
    ssl("cms", "-resign", "-binary", "-nodetach", "-inform", "DER", "-in", "both.pdf.p7m", "-signer", "second.pem",
        "-inkey", "second.key", "-md", "sha256", "-outform", "DER", "-out", "both2.pdf.p7m", cwd=pki)
    both = read_signed_file(pki / "both2.pdf.p7m")
    assert both.intact is True and both.layers == 1 and both.content == CONTENT
    assert sorted(s.cert.common_name for s in both.signatures) == ["BIANCHI ANNA", "ROSSI MARIO"]


def test_openssl_p7m_tampered_copies_are_flagged(pki):
    original = sign(pki, "tamper.pdf.p7m").read_bytes()
    changed = read_signed_bytes(flipped(original, CONTENT[:200]), "tamper.pdf.p7m")
    assert changed.intact is False and check(changed.signatures[0], "content digest").status == FAILED
    assert "ALTERED" in describe_report(changed)
    assert read_signed_bytes(original, "tamper.pdf.p7m").intact is True
    rsa_value = original[original.rindex(b"\x04\x82\x01\x00") + 4:][:256]      # the RSA-2048 signature value
    broken = read_signed_bytes(flipped(original, rsa_value), "tamper.pdf.p7m")
    assert check(broken.signatures[0], "signature value").status == FAILED and broken.intact is False
    assert check(broken.signatures[0], "content digest").status == OK


def test_openssl_detached_p7s_found_next_to_its_file_and_a_changed_file(pki, tmp_path):
    p7s = sign(pki, "contratto.pdf.p7s", detached=True)
    report = read_signed_file(p7s)                          # the content is contratto.pdf, next to it
    assert "detached" in report.kind and report.intact is True
    assert check(report.signatures[0], "content digest").status == OK
    assert_rossi(report.signatures[0])
    alone = tmp_path / "contratto.pdf.p7s"
    alone.write_bytes(p7s.read_bytes())
    assert read_signed_file(alone).intact is None           # no file next to it: not verified, never "intact"
    other = tmp_path / "other.pdf"
    other.write_bytes(CONTENT[:-1] + b"X")
    changed = read_signed_file(alone, other)
    assert changed.intact is False and check(changed.signatures[0], "content digest").status == FAILED


# --------------------------------------------------------------------------- #
# RFC 3161 and RFC 5544 with openssl's time-stamp authority
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("section, ess", [("tsa_v2", "ESS v2"), ("tsa_v1", "ESS v1")])
def test_openssl_tsr_and_token(pki, tmp_path, section, ess):
    response = stamp(pki, "contratto.pdf", f"contratto.pdf.{section}.tsr", section)
    ssl("ts", "-verify", "-data", "contratto.pdf", "-in", response.name, "-CAfile", "root.pem", "-untrusted",
        "chain.pem", cwd=pki)                               # openssl agrees the response is good
    report = read_signed_bytes(response.read_bytes(), "contratto.pdf.tsr", CONTENT, trust=trust(pki))
    assert report.intact is True and "Response status: granted" in report.details
    item = report.timestamps[0]
    assert_recent(item.gen_time)
    assert item.policy == TSA_POLICY and "Realfile TSA" in item.tsa and item.serial
    assert check(item, "time-stamp imprint").status == OK and check(item, "TSA signature value").status == OK
    assert check(item, "TSA certificate valid").status == OK and check(item, "TSA trust").status == OK
    assert ess in check(item, "TSA signing-certificate attribute").detail
    assert not [c for c in item.checks if c.name == "TSA certificate purpose"]      # timeStamping EKU seen
    token = stamp(pki, "contratto.pdf", f"contratto.pdf.{section}.tst", section, token=True)
    bare = read_signed_bytes(token.read_bytes(), "contratto.pdf.tst", CONTENT)
    assert bare.intact is True and bare.kind == "RFC 3161 time-stamp token"
    (tmp_path / "contratto.pdf").write_bytes(CONTENT)
    (tmp_path / "contratto.pdf.tsr").write_bytes(response.read_bytes())
    assert read_signed_file(tmp_path / "contratto.pdf.tsr").intact is True          # the stamped file next to it
    wrong = read_signed_bytes(response.read_bytes(), "contratto.pdf.tsr", CONTENT + b" ")
    assert wrong.intact is False and check(wrong.timestamps[0], "time-stamp imprint").status == FAILED


def test_openssl_token_without_the_tsa_certificate(pki, tmp_path):
    """`openssl ts -query` without -cert (certReq false, the default): the token carries no TSA certificate. Never
    intact on its own; verified when the local trust list names the TSA."""
    ssl("ts", "-query", "-data", "contratto.pdf", "-sha256", "-out", "nocert.tsq", cwd=pki)
    ssl("ts", "-reply", "-config", "tsa.cnf", "-queryfile", "nocert.tsq", "-out", "nocert.tsr", cwd=pki)
    response = (pki / "nocert.tsr").read_bytes()
    alone = read_signed_bytes(response, "contratto.pdf.tsr", CONTENT, trust=trust(pki))
    assert alone.intact is None
    assert check(alone.timestamps[0], "TSA signature value").status == "not checked"
    listed = tmp_path / "trusted.pem"
    listed.write_bytes((pki / "root.pem").read_bytes() + (pki / "tsa.pem").read_bytes())
    report = read_signed_bytes(response, "contratto.pdf.tsr", CONTENT, trust=load_trust_list(str(listed)))
    item = report.timestamps[0]
    assert report.intact is True and check(item, "TSA signature value").status == OK
    assert "local trust list" in check(item, "TSA certificate source").detail
    assert check(item, "TSA certificate valid").status == OK and check(item, "TSA trust").status == OK
    assert read_signed_bytes(response, "contratto.pdf.tsr", CONTENT + b"!", trust=load_trust_list(str(listed))
                             ).intact is False


def tsd_around(content: bytes, token: bytes, file_name: str) -> bytes:
    """RFC 5544 TimeStampedData around an openssl token (openssl writes no .tsd; the token inside is its own)."""
    meta = asn1.seq(asn1.boolean(False), asn1.utf8(file_name))
    body = asn1.seq(asn1.integer(1), meta, asn1.octet_string(content), asn1.encode(0xA0, asn1.seq(token)))
    return asn1.seq(asn1.oid("1.2.840.113549.1.9.16.1.31"), asn1.explicit(0, body))


def test_tsd_with_an_openssl_token_over_an_openssl_p7m(pki):
    p7m = sign(pki, "atto.pdf.p7m", "contratto.pdf")
    token = stamp(pki, "atto.pdf.p7m", "atto.pdf.p7m.tst", token=True).read_bytes()
    data = tsd_around(p7m.read_bytes(), token, "atto.pdf.p7m")
    report = read_signed_bytes(data, "atto.pdf.tsd", trust=trust(pki))
    assert "holding a signed file" in report.kind and report.intact is True
    assert report.content == CONTENT and report.content_name == "atto.pdf"
    assert_recent(report.timestamps[0].gen_time)
    assert check(report.timestamps[0], "time-stamp imprint").status == OK
    assert_rossi(report.signatures[0])
    changed = read_signed_bytes(tsd_around(flipped(p7m.read_bytes(), CONTENT[:200]), token, "atto.pdf.p7m"),
                                "atto.pdf.tsd")
    assert changed.intact is False
    assert check(changed.timestamps[0], "time-stamp imprint").status == FAILED


# --------------------------------------------------------------------------- #
# The tools: digital_signature extract, inspect_file
# --------------------------------------------------------------------------- #

def make_context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id="realfile-signatures", model_name="m", services=services, emit=emit)


def test_tools_verify_extract_byte_exact_and_inspect(pki, services, tmp_path, monkeypatch):
    import engine.security.privacy.sensitive as sensitive
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.formats.signatures import DigitalSignatureTool

    monkeypatch.setattr(sensitive, "mark_sensitive", lambda *args, **kwargs: None)
    context = make_context(services)
    path = tmp_path / "contratto.pdf.p7m.p7m"
    sign(pki, "tool.pdf.p7m")
    path.write_bytes(sign(pki, "tool.pdf.p7m.p7m", "tool.pdf.p7m", who="second").read_bytes())
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    verified = asyncio.run(DigitalSignatureTool().run({"path": str(path)}, context))
    assert verified.ok and "ROSSI MARIO" in verified.output and "BIANCHI ANNA" in verified.output
    assert "2 nested signature levels" in verified.output and CF not in verified.output
    extracted = asyncio.run(DigitalSignatureTool().run({"path": str(path), "action": "extract"}, context))
    assert extracted.files[0].name == "contratto.pdf" and extracted.files[0].read_bytes() == CONTENT
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    inspected = asyncio.run(InspectFileTool().run({"path": str(path)}, context))
    assert "CAdES / PKCS#7 signed file" in inspected.output and "ROSSI MARIO" in inspected.output
    tsr = tmp_path / "contratto.pdf.tsr"
    tsr.write_bytes(stamp(pki, "contratto.pdf", "tool.tsr").read_bytes())
    (tmp_path / "contratto.pdf").write_bytes(CONTENT)
    stamped = asyncio.run(InspectFileTool().run({"path": str(tsr)}, context))
    assert "Realfile TSA" in stamped.output and "every signature and time-stamp matches" in stamped.output


# --------------------------------------------------------------------------- #
# The other way: CarlEgid's own samples read by pdfsig and openssl
# --------------------------------------------------------------------------- #

def pem_of(party) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return party.cert.public_bytes(serialization.Encoding.PEM)


def pdfsig(path: Path) -> str:
    done = subprocess.run([PDFSIG, "-nocert", str(path)], capture_output=True, text=True, timeout=60)
    return done.stdout + done.stderr


@needs_pdfsig
def test_sample_pades_pdf_is_signed_for_pdfsig(tmp_path):
    from tests.support.samples.signature_samples import changed_text_update, signed_pdf

    pdf = tmp_path / "firmato.pdf"
    pdf.write_bytes(signed_pdf())
    text = pdfsig(pdf)
    assert "Signature #1" in text and "ROSSI MARIO" in text, text
    assert "Signature is Valid" in text, text
    assert "Total document signed" in text, text
    assert "ETSI.CAdES.detached" in text or "PAdES" in text, text
    changed = tmp_path / "modificato.pdf"
    changed.write_bytes(changed_text_update(signed_pdf()))
    assert "not total document signed" in pdfsig(changed).lower()
    broken = tmp_path / "rotto.pdf"
    data = signed_pdf()
    broken.write_bytes(data.replace(b"Contratto di prestazione", b"Contratto DI prestazione"))
    assert "Signature is Valid" not in pdfsig(broken)


def test_sample_p7m_p7s_and_tsr_pass_openssl_verification(tmp_path):
    from tests.support.samples.signature_samples import NOW, cades, pki as sample_pki, timestamp_response, timestamp_token

    keys = sample_pki()
    (tmp_path / "root.pem").write_bytes(pem_of(keys["root"]))
    (tmp_path / "chain.pem").write_bytes(pem_of(keys["ca"]))
    (tmp_path / "doc.pdf").write_bytes(CONTENT)
    (tmp_path / "doc.pdf.p7m").write_bytes(cades(CONTENT))
    (tmp_path / "doc.pdf.p7s").write_bytes(cades(CONTENT, detached=True))
    (tmp_path / "doc.pdf.tsr").write_bytes(timestamp_response(timestamp_token(CONTENT)))
    at = str(int(NOW.timestamp()))                      # the samples' certificates are checked at their own NOW
    ssl("cms", "-verify", "-binary", "-inform", "DER", "-in", "doc.pdf.p7m", "-CAfile", "root.pem", "-attime", at,
        "-purpose", "any", "-out", "out.pdf", cwd=tmp_path)
    assert (tmp_path / "out.pdf").read_bytes() == CONTENT
    ssl("cms", "-verify", "-binary", "-inform", "DER", "-in", "doc.pdf.p7s", "-content", "doc.pdf", "-CAfile",
        "root.pem", "-attime", at, "-purpose", "any", "-out", "/dev/null", cwd=tmp_path)
    ssl("ts", "-verify", "-data", "doc.pdf", "-in", "doc.pdf.tsr", "-CAfile", "root.pem", "-untrusted", "chain.pem",
        "-attime", at, cwd=tmp_path)
