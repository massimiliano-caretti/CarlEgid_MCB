"""HTTPS signed by CarlEgid's own local certificate authority (engine/core/platform/tls.py; the owner, 2026-11-06)."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.core.platform import tls

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is needed")


def _verify(authority, certificate) -> bool:
    return subprocess.run(["openssl", "verify", "-CAfile", str(authority), str(certificate)],
                          capture_output=True, text=True).returncode == 0


def test_the_server_certificate_is_signed_by_the_local_authority_and_served_as_a_chain(tmp_path):
    certificate, key = tls.ensure_certificate(tmp_path)
    authority, authority_key = tls.authority_files(tmp_path)
    assert _verify(authority, certificate)
    assert certificate.read_text().count("BEGIN CERTIFICATE") == 2              # server, then authority
    assert oct(key.stat().st_mode & 0o777) == "0o600" and oct(authority_key.stat().st_mode & 0o777) == "0o600"
    text = subprocess.run(["openssl", "x509", "-noout", "-text", "-in", str(certificate)], capture_output=True,
                          text=True).stdout
    assert "127.0.0.1" in text and "TLS Web Server Authentication" in text and "CA:FALSE" in text
    assert tls.authority_certificate(tmp_path) == authority.read_bytes()
    assert b"PRIVATE" not in tls.authority_certificate(tmp_path)                # only the public part is handed out


def test_new_addresses_sign_a_new_server_certificate_with_the_same_authority(tmp_path):
    certificate, _ = tls.ensure_certificate(tmp_path)
    authority, _ = tls.authority_files(tmp_path)
    kept, first = authority.read_bytes(), certificate.read_bytes()
    assert tls.ensure_certificate(tmp_path) and certificate.read_bytes() == first          # nothing changed: kept
    (tmp_path / "tls" / "hosts.txt").write_text("old addresses")
    tls.ensure_certificate(tmp_path)
    assert certificate.read_bytes() != first and authority.read_bytes() == kept            # devices keep trusting
    assert _verify(authority, certificate)


def test_a_server_certificate_near_its_end_is_signed_again(tmp_path, monkeypatch):
    certificate, _ = tls.ensure_certificate(tmp_path)
    first = certificate.read_bytes()
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(tls, "_expires", lambda path: datetime.now(timezone.utc) + timedelta(days=tls.RENEW_DAYS - 1))
    tls.ensure_certificate(tmp_path)
    assert certificate.read_bytes() != first


def test_without_the_local_authority_it_is_self_signed_as_before(tmp_path):
    certificate, _ = tls.ensure_certificate(tmp_path, local_authority=False)
    assert certificate.read_text().count("BEGIN CERTIFICATE") == 1
    assert not tls.authority_files(tmp_path)[0].exists() and tls.authority_certificate(tmp_path) is None
    tls.ensure_certificate(tmp_path, local_authority=True)                     # switched on: signed from now on
    assert _verify(tls.authority_files(tmp_path)[0], certificate)


def test_the_fingerprints_a_phone_compares_are_the_certificates_own(tmp_path):
    """UNS-22: the SHA-256 the owner's page shows is the one openssl (and a browser) computes, for the server
    certificate (the first of the chain) and for the authority; none without the files."""
    assert tls.certificate_fingerprints(tmp_path) == {"server": None, "authority": None}
    certificate, _ = tls.ensure_certificate(tmp_path)
    authority, _ = tls.authority_files(tmp_path)

    def openssl(path):
        out = subprocess.run(["openssl", "x509", "-noout", "-fingerprint", "-sha256", "-in", str(path)],
                             capture_output=True, text=True).stdout
        return out.strip().split("=", 1)[1].upper()

    found = tls.certificate_fingerprints(tmp_path)
    assert found == {"server": openssl(certificate), "authority": openssl(authority)}
    assert found["server"] != found["authority"] and len(found["server"]) == 95          # 32 bytes, AB:CD:...
