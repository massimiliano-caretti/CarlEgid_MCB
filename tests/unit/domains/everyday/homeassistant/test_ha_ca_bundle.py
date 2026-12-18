"""
Agent review I181 (Home Assistant, "TLS without a CA bundle"): a Home Assistant with a self-signed or private-CA
certificate can be CHECKED against its authority (homeassistant.ca_bundle, a PEM file) instead of turning the check
off (verify_tls false). A real https server on 127.0.0.1 with a certificate signed by a test authority made here:
refused with the system's authorities, accepted with the bundle (REST and the WebSocket context), still accepted with
the check off; an unreadable bundle is a clear error; the setting reaches the connection.
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

x509 = pytest.importorskip("cryptography.x509")


def _authority_and_server(folder: Path) -> tuple[Path, Path, Path]:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.datetime.now(datetime.timezone.utc)

    def name(text: str):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(name("Test home CA (fake)")).issuer_name(name("Test home CA (fake)"))
          .public_key(ca_key.public_key()).serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
          .not_valid_after(now + datetime.timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    server = (x509.CertificateBuilder().subject_name(name("homeassistant.test")).issuer_name(ca.subject)
              .public_key(key.public_key()).serial_number(2).not_valid_before(now - datetime.timedelta(days=1))
              .not_valid_after(now + datetime.timedelta(days=2))
              .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                             critical=False)
              .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (folder / "ca.pem").write_bytes(ca.public_bytes(pem))
    (folder / "server.pem").write_bytes(server.public_bytes(pem))
    (folder / "server.key").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                          serialization.NoEncryption()))
    return folder / "ca.pem", folder / "server.pem", folder / "server.key"


class _Api(BaseHTTPRequestHandler):
    def do_GET(self):                                  # noqa: N802 (http.server's name)
        body = json.dumps({"message": "API running."}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def https_ha(tmp_path):
    ca, cert, key = _authority_and_server(tmp_path)
    server = HTTPServer(("127.0.0.1", 0), _Api)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"https://127.0.0.1:{server.server_address[1]}", ca
    server.shutdown()
    server.server_close()


def _status(url: str, **options) -> dict:
    from engine.domains.everyday.homeassistant.client import HAClient

    async def go():
        async with HAClient(url, "fake-token-for-tests", timeout=5, local=True, **options) as client:
            return await client.status()

    return asyncio.run(go())


def test_a_private_authority_is_checked_instead_of_switching_the_check_off(https_ha, tmp_path):
    from engine.domains.everyday.homeassistant.client import HAClient, HAError

    url, ca = https_ha
    with pytest.raises(HAError):                                       # the system's authorities do not know it
        _status(url)
    assert _status(url, ca_bundle=str(ca)) == {"message": "API running."}
    assert _status(url, verify_tls=False) == {"message": "API running."}
    context = HAClient(url, "fake-token-for-tests", ca_bundle=str(ca)).tls_context()     # the WebSocket's too
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert any("Test home CA (fake)" in str(item.get("subject")) for item in context.get_ca_certs())
    not_pem = tmp_path / "not.pem"
    not_pem.write_text("hello", encoding="utf-8")
    for wrong in (not_pem, tmp_path / "missing.pem"):
        with pytest.raises(HAError, match="ca_bundle .* is not a readable PEM certificate"):
            _status(url, ca_bundle=str(wrong))


def test_the_setting_reaches_the_connection(tmp_path):
    from types import SimpleNamespace

    from engine.core.settings import HomeAssistantSettings
    from engine.domains.everyday.homeassistant import config

    assert HomeAssistantSettings().ca_bundle == ""
    options = HomeAssistantSettings(url="https://192.168.1.20:8123", ca_bundle=" ~/ha-ca.pem ")
    settings = SimpleNamespace(homeassistant=options, data_dir=tmp_path,
                               paths=SimpleNamespace(data_dir=tmp_path))
    connection = config.load(settings)
    assert connection.ca_bundle == "~/ha-ca.pem" and connection.verify_tls is True
