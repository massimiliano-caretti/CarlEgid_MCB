"""
AWS Signature Version 4 (header form), written from the AWS reference, no SDK: the S3 and AWS connectors sign
every request with it (https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html,
read 2026-10-29).

    canonical request   METHOD \n canonical URI \n canonical query \n canonical headers \n signed headers \n
                        payload hash
    string to sign      AWS4-HMAC-SHA256 \n amz-date \n date/region/service/aws4_request \n hex(sha256(canonical))
    signing key         HMAC("AWS4" + secret, date) -> region -> service -> "aws4_request"
    signature           hex(HMAC(signing key, string to sign))

The canonical URI is the path as it travels (already percent-encoded once, by the caller); S3 signs it as it is,
the other services encode each segment a second time (`double_encode`). The query is decoded and re-encoded with
the RFC 3986 unreserved set, sorted by name then value. Header names are lower-cased, values trimmed with inner runs
of spaces collapsed. The payload is its SHA-256, or UNSIGNED-PAYLOAD (S3 only, `unsigned`).
Checked against the AWS test vectors (get-vanilla and its query variants) and the S3 GetObject / ListObjects
examples of the S3 reference, in tests/unit/integrations/connectors/test_sigv4.py.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, unquote

ALGORITHM = "AWS4-HMAC-SHA256"
UNSIGNED = "UNSIGNED-PAYLOAD"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_SPACES = re.compile(r" +")


@dataclass(frozen=True)
class AwsKeys:
    """An access key (never shown: `__repr__` keeps only the key id)."""
    access_key_id: str
    secret_access_key: str
    session_token: str = ""

    def __repr__(self) -> str:
        return f"AwsKeys({self.access_key_id[:4]}...)"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def uri_encode(text: str, keep_slash: bool = False) -> str:
    """RFC 3986 encoding of SigV4: everything but A-Z a-z 0-9 - _ . ~ (and "/" in a path) as %XX, upper-case hex."""
    return quote(text, safe="-_.~/" if keep_slash else "-_.~")


def canonical_query(raw_query: str) -> str:
    """The query decoded, re-encoded strictly and sorted by name then value ("" without a query)."""
    pairs = []
    for item in raw_query.split("&") if raw_query else []:
        name, _, value = item.partition("=")
        pairs.append((uri_encode(unquote(name)), uri_encode(unquote(value))))
    return "&".join(f"{name}={value}" for name, value in sorted(pairs))


def canonical_uri(raw_path: str, double_encode: bool) -> str:
    path = raw_path or "/"
    if double_encode:
        return "/".join(uri_encode(segment) for segment in path.split("/")) or "/"
    return path


def canonical_headers(headers: dict[str, str]) -> tuple[str, str]:
    """(the canonical header block, the signed header names) of the headers to sign."""
    folded: dict[str, str] = {}
    for name, value in headers.items():
        folded[name.strip().lower()] = _SPACES.sub(" ", str(value).strip())
    names = sorted(folded)
    return "".join(f"{name}:{folded[name]}\n" for name in names), ";".join(names)


def canonical_request(method: str, raw_path: str, raw_query: str, headers: dict[str, str], payload_hash: str,
                      double_encode: bool = True) -> tuple[str, str]:
    """(canonical request, signed header names)."""
    block, signed = canonical_headers(headers)
    text = "\n".join([method.upper(), canonical_uri(raw_path, double_encode), canonical_query(raw_query), block,
                      signed, payload_hash])
    return text, signed


def scope(amz_date: str, region: str, service: str) -> str:
    return f"{amz_date[:8]}/{region}/{service}/aws4_request"


def string_to_sign(amz_date: str, region: str, service: str, canonical: str) -> str:
    return "\n".join([ALGORITHM, amz_date, scope(amz_date, region, service),
                      sha256_hex(canonical.encode("utf-8"))])


def signing_key(secret: str, date: str, region: str, service: str) -> bytes:
    key = _hmac(("AWS4" + secret).encode("utf-8"), date[:8])
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    return key


def signature(secret: str, amz_date: str, region: str, service: str, canonical: str) -> str:
    key = signing_key(secret, amz_date, region, service)
    return hmac.new(key, string_to_sign(amz_date, region, service, canonical).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def amz_date(moment: datetime | None = None) -> str:
    return (moment or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sign(method: str, raw_path: str, raw_query: str, headers: dict[str, str], body: bytes, keys: AwsKeys,
         region: str, service: str, *, when: str = "", unsigned: bool = False,
         content_header: bool = False) -> dict[str, str]:
    """
    The headers to add to a request: x-amz-date, (x-amz-content-sha256 with `content_header`, as S3 wants),
    x-amz-security-token with a session token, Authorization. `headers` are the ones to sign (host included).
    """
    when = when or amz_date()
    payload = UNSIGNED if unsigned else sha256_hex(body or b"")
    added = {"x-amz-date": when}
    if content_header:
        added["x-amz-content-sha256"] = payload
    if keys.session_token:
        added["x-amz-security-token"] = keys.session_token
    signed_headers = {**{name.lower(): value for name, value in headers.items()}, **added}
    canonical, names = canonical_request(method, raw_path, raw_query, signed_headers, payload,
                                         double_encode=service != "s3")
    proof = signature(keys.secret_access_key, when, region, service, canonical)
    added["Authorization"] = (f"{ALGORITHM} Credential={keys.access_key_id}/{scope(when, region, service)}, "
                              f"SignedHeaders={names}, Signature={proof}")
    return added
