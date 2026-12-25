"""
Minimal Web Push sender built only on the `cryptography` package, used when pywebpush / py_vapid are not installed.

  - VAPID (RFC 8292): an ES256 JSON Web Token signed with the P-256 key of data/push/vapid_private.pem
    (the same PEM file py_vapid writes, so switching between the two keeps the browser subscriptions valid);
  - message encryption "aes128gcm" (RFC 8188 + RFC 8291): ephemeral ECDH with the browser key, HKDF with the
    browser's auth secret, one AES-128-GCM record.
The push service of the browser (Google, Mozilla, Apple) receives an opaque encrypted body; only the browser can
read the title and text of the notification.
"""

from __future__ import annotations

import base64
import json
import os
import struct
import time
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from engine.core.platform.os_support import is_windows, protect_secret_file

RECORD_SIZE = 4096
JWT_LIFETIME_S = 12 * 3600
TTL_S = 24 * 3600                  # how long the push service keeps a notice for a device that is offline (0 = drops it)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    text = (text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load_or_create_key(path: Path) -> ec.EllipticCurvePrivateKey:
    """The VAPID private key (P-256, PEM, mode 600), created on first use."""
    if path.exists():
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise ValueError("the VAPID key is not an EC key")
        return key
    key = ec.generate_private_key(ec.SECP256R1())
    path.parent.mkdir(parents=True, exist_ok=True)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(pem)
    if is_windows():
        protect_secret_file(path)               # the 0o600 mode means nothing on Windows: an owner-only ACL
    return key


def public_key_b64(key: ec.EllipticCurvePrivateKey) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64url(raw)


def vapid_authorization(key: ec.EllipticCurvePrivateKey, endpoint: str, subject: str, now: float | None = None) -> str:
    """The Authorization header for the push service of `endpoint` (vapid t=<JWT>, k=<public key>)."""
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int((now or time.time()) + JWT_LIFETIME_S), "sub": subject}
    signing_input = (b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode()) + "." +
                     b64url(json.dumps(claims, separators=(",", ":")).encode()))
    r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    token = signing_input + "." + b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={public_key_b64(key)}"


def _hkdf(salt: bytes, info: bytes, length: int, material: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(material)


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None,
            server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """The aes128gcm body for one subscription (RFC 8291)."""
    browser_public_raw = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    if len(browser_public_raw) != 65 or len(auth_secret) < 16:
        raise ValueError("invalid subscription keys")
    browser_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), browser_public_raw)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    server_public_raw = server_key.public_key().public_bytes(serialization.Encoding.X962,
                                                             serialization.PublicFormat.UncompressedPoint)
    shared = server_key.exchange(ec.ECDH(), browser_public)
    ikm = _hkdf(auth_secret, b"WebPush: info\x00" + browser_public_raw + server_public_raw, 32, shared)
    salt = salt or os.urandom(16)
    content_key = _hkdf(salt, b"Content-Encoding: aes128gcm\x00", 16, ikm)
    nonce = _hkdf(salt, b"Content-Encoding: nonce\x00", 12, ikm)
    if len(payload) + 1 + 16 > RECORD_SIZE:
        raise ValueError("push payload too large")
    ciphertext = AESGCM(content_key).encrypt(nonce, payload + b"\x02", None)     # \x02: last record, no padding
    header = salt + struct.pack(">I", RECORD_SIZE) + bytes([len(server_public_raw)]) + server_public_raw
    return header + ciphertext


def send(endpoint: str, p256dh: str, auth: str, payload: str, key: ec.EllipticCurvePrivateKey, subject: str,
         timeout_s: float = 15, client=None, address: str | None = None) -> int:
    """
    POSTs the encrypted notification; returns the HTTP status of the push service. With `address` (an address of
    the endpoint's name that was already checked) the request connects to it instead of resolving the name again,
    the name kept in the Host header and the TLS check (DNS rebinding). Redirects are never followed.
    """
    import httpx

    from engine.core.platform.pinned_http import pin_target

    body = encrypt(payload.encode("utf-8"), p256dh, auth)
    headers = {"Authorization": vapid_authorization(key, endpoint, subject), "Content-Encoding": "aes128gcm",
               "Content-Type": "application/octet-stream", "TTL": str(TTL_S), "Urgency": "normal"}
    target, headers, extensions = pin_target(endpoint, address, headers)
    if client is not None:
        return client.post(target, content=body, headers=headers, extensions=extensions).status_code
    with httpx.Client(timeout=timeout_s, follow_redirects=False) as session:
        return session.post(target, content=body, headers=headers, extensions=extensions).status_code
