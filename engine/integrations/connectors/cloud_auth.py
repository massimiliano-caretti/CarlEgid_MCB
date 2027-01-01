"""
The sign-ins of the cloud connectors (CN-3), written from the providers' references (read 2026-10-29), no SDK:

    AWS / S3     an access key: `account` = the access key id and the secret = the secret access key, or the secret
                 as JSON {"access_key_id", "secret_access_key", "session_token"?}; requests signed with SigV4
                 (sigv4.py).
    Azure        JSON {"tenant_id", "client_id", "client_secret"} of an app registration (Entra ID): an OAuth2
                 client-credentials token from login.microsoftonline.com for Resource Manager (scope
                 https://management.azure.com/.default) and for Blob Storage (https://storage.azure.com/.default);
                 Blob Storage can also use "storage_key" (Shared Key) or "sas" (a SAS token) in the same record.
                 https://learn.microsoft.com/entra/identity-platform/v2-oauth2-client-creds-grant-flow,
                 https://learn.microsoft.com/rest/api/storageservices/authorize-with-shared-key
    GCP          the service-account key file (JSON, "type": "service_account"): a JWT signed RS256 with its private
                 key (the `cryptography` package, imported only here, only when called) exchanged at
                 https://oauth2.googleapis.com/token for an access token (scope cloud-platform.read-only).
                 https://developers.google.com/identity/protocols/oauth2/service-account#httprest

Nothing here sends a request: the runners (cloud.py) do, through the connector's client.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import time
from typing import Any
from urllib.parse import parse_qsl

from engine.integrations.connectors.sigv4 import AwsKeys
from engine.integrations.connectors.spec import ConnectorError

AZURE_LOGIN = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
AZURE_ARM_SCOPE = "https://management.azure.com/.default"
AZURE_STORAGE_SCOPE = "https://storage.azure.com/.default"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
JWT_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
JWT_LIFETIME_S = 3600


def record(raw: str) -> dict[str, Any]:
    """The secret as a JSON object ({} when it is not one)."""
    if not raw.startswith("{"):
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def aws_keys(raw: str, account: str, label: str) -> AwsKeys:
    data = record(raw)
    if data:
        key_id, secret = str(data.get("access_key_id") or ""), str(data.get("secret_access_key") or "")
        token = str(data.get("session_token") or "")
    else:
        key_id, secret, token = account, raw, ""
    if not key_id or not secret:
        raise ConnectorError(f"{label}: the access key is incomplete (account = the access key id and the secret = "
                             "the secret access key, or the secret as JSON with access_key_id and "
                             "secret_access_key)", kind="refused")
    return AwsKeys(key_id, secret, token)


# --------------------------------------------------------------------------- Azure


def azure_client(data: dict[str, Any], label: str) -> tuple[str, str, str]:
    tenant, client, secret = (str(data.get(key) or "") for key in ("tenant_id", "client_id", "client_secret"))
    if not (tenant and client and secret):
        raise ConnectorError(f"{label}: the secret needs tenant_id, client_id and client_secret (an app registration "
                             "with the Reader role)", kind="refused")
    if not all(char.isalnum() or char in "-." for char in tenant):
        raise ConnectorError(f"{label}: tenant_id must be the tenant's id or domain", kind="invalid_input")
    return tenant, client, secret


def azure_token_request(data: dict[str, Any], scope: str, label: str) -> tuple[str, dict[str, str]]:
    """(token endpoint, form) of the client-credentials grant."""
    tenant, client, secret = azure_client(data, label)
    return AZURE_LOGIN.format(tenant=tenant), {"grant_type": "client_credentials", "client_id": client,
                                               "client_secret": secret, "scope": scope}


def shared_key_string(method: str, headers: dict[str, str], account: str, path: str, query: str) -> str:
    """
    The Shared Key string to sign of Blob Storage (version 2015-02-21 and later): the verb, eleven standard headers
    (Content-Length empty when 0), the x-ms-* headers lower-cased and sorted, then /account/encoded-path and the
    query parameters (decoded) lower-cased, sorted, one per line as name:value (several values joined by ",").
    """
    lower = {name.lower(): str(value).strip() for name, value in headers.items()}
    length = lower.get("content-length", "")
    standard = [lower.get(name, "") for name in ("content-encoding", "content-language")]
    standard += ["" if length == "0" else length]
    standard += [lower.get(name, "") for name in ("content-md5", "content-type", "date", "if-modified-since",
                                                  "if-match", "if-none-match", "if-unmodified-since", "range")]
    ms = "".join(f"{name}:{lower[name]}\n" for name in sorted(lower) if name.startswith("x-ms-"))
    resource = f"/{account}{path or '/'}"                     # the encoded URI path, as it travels
    grouped: dict[str, list[str]] = {}
    for name, value in parse_qsl(query, keep_blank_values=True):
        grouped.setdefault(name.lower(), []).append(value)
    for name in sorted(grouped):
        resource += f"\n{name}:{','.join(sorted(grouped[name]))}"
    return "\n".join([method.upper(), *standard, ms + resource])


def shared_key_header(account: str, key_b64: str, string: str) -> str:
    try:
        key = base64.b64decode(key_b64, validate=True)
    except (ValueError, TypeError):
        raise ConnectorError("Azure: storage_key is not a base64 account key", kind="refused") from None
    proof = base64.b64encode(hmac.new(key, string.encode("utf-8"), hashlib.sha256).digest()).decode()
    return f"SharedKey {account}:{proof}"


def sas_pairs(sas: str) -> list[tuple[str, str]]:
    """The SAS token's parameters (with or without its leading "?"); it must carry a signature `sig`."""
    pairs = parse_qsl(sas.lstrip("?"), keep_blank_values=True)
    if not any(name == "sig" for name, _ in pairs) or any(name in ("comp", "restype") for name, _ in pairs):
        raise ConnectorError("Azure: sas is not a SAS token (sv=...&sig=...)", kind="refused")
    return pairs


# --------------------------------------------------------------------------- Google Cloud


def cryptography_installed() -> bool:
    return importlib.util.find_spec("cryptography") is not None


def service_account(raw: str) -> dict[str, str]:
    data = record(raw)
    if data.get("type") != "service_account" or not data.get("client_email") or not data.get("private_key"):
        raise ConnectorError("Google Cloud: the secret must be the service account's JSON key file (type "
                             "service_account, client_email, private_key)", kind="refused")
    return {key: str(data.get(key) or "") for key in ("client_email", "private_key", "private_key_id", "project_id")}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def google_assertion(account: dict[str, str], now: float | None = None, scope: str = GOOGLE_SCOPE) -> str:
    """The signed JWT (RS256) a service account exchanges for an access token."""
    if not cryptography_installed():
        raise ConnectorError("Google Cloud needs the Python library cryptography (pip install cryptography): ask "
                             "the owner", kind="missing")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    issued = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    if account.get("private_key_id"):
        header["kid"] = account["private_key_id"]
    claims = {"iss": account["client_email"], "scope": scope, "aud": GOOGLE_TOKEN, "iat": issued,
              "exp": issued + JWT_LIFETIME_S}
    signing_input = ".".join(_b64url(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims))
    try:
        key = serialization.load_pem_private_key(account["private_key"].encode(), password=None)
    except (ValueError, TypeError):
        raise ConnectorError("Google Cloud: the private key of the service account cannot be read",
                             kind="refused") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ConnectorError("Google Cloud: the service account key is not an RSA key", kind="refused")
    proof = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return signing_input + "." + _b64url(proof)
