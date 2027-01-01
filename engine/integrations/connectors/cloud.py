"""
The runners of the cloud connectors (catalog_cloud.py): S3 here, AWS / Azure / Google Cloud in cloud_providers.py.

Each operation of the catalogue is one method (`op_<name>`) that builds ONE request: a fixed host of the provider (or
the owner's S3 endpoint), a path from checked values, a query encoded strictly (RFC 3986, so that the signed query is
the query sent), and the sign-in added by a request hook of the client at the very end (SigV4, Shared Key) or a
bearer token obtained beforehand (Entra ID, the Google service account). What every connector shares stays the
RestRunner's (rest.py): the client (pinned public addresses for the providers, the SSRF guard for a custom endpoint,
no redirects), the 2 MB answer cap, the error text without secrets.

Address rules: a request may go only to the origins of its connector (`origins`) and, for S3 in virtual-hosted style,
to <bucket>.<endpoint host> for a bucket name that is one DNS label; the provider hosts over https only.
Answers: S3 / EC2 / CloudWatch / Blob Storage XML is read with the safe XML reader (no entity declarations) into
plain dictionaries, then cut to the fields a reader needs; an object read returns text, or base64 when it is binary.
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from engine.core.platform.http_client import make_client, retry_safe
from engine.formats.common.safety import safe_xml
from engine.integrations.connectors import sigv4
from engine.integrations.connectors.catalog_cloud import options_of, s3_endpoint
from engine.integrations.connectors.cloud_auth import aws_keys
from engine.integrations.connectors.rest import MAX_BYTES, RestRunner
from engine.integrations.connectors.spec import ConnectorError, Operation
from engine.security.guards.url_guard import UrlRefused, same_origin, static_problem, url_problem

BINARY_PREVIEW = 6000                     # bytes of a binary object shown (base64)
TOKEN_MARGIN_S = 60
DNS_BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")          # one DNS label: virtual-hosted style
S3_BUCKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,254}$")


@dataclass
class Call:
    """One request: the full URL (query already encoded), headers, body, and the hook that signs the final request."""
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    sign: Callable[[httpx.Request], Any] | None = None


def query_string(pairs: dict[str, Any] | list[tuple[str, Any]]) -> str:
    """name=value&... with the RFC 3986 encoding of SigV4; empty values left out, booleans as true / false."""
    items = pairs.items() if isinstance(pairs, dict) else pairs
    out = []
    for name, value in items:
        if value is None or value == "":
            continue
        value = ("true" if value else "false") if isinstance(value, bool) else value
        out.append(f"{sigv4.uri_encode(str(name))}={sigv4.uri_encode(str(value))}")
    return "&".join(out)


def with_query(url: str, pairs: dict[str, Any] | list[tuple[str, Any]]) -> str:
    query = query_string(pairs)
    return f"{url}?{query}" if query else url


def object_path(name: str, value: Any, limit: int = 1024) -> str:
    """An object key / blob name as a path (its "/" kept, every other byte encoded); never "." or ".." segments."""
    text = str(value if value is not None else "")
    if not text or len(text.encode("utf-8")) > limit or any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ConnectorError(f"{name}: not a usable name ({text[:60]!r})", kind="invalid_input")
    if text.startswith("/") or any(part in (".", "..") for part in text.split("/")):
        raise ConnectorError(f"{name}: no leading '/' and no '.' or '..' part", kind="invalid_input")
    return sigv4.uri_encode(text, keep_slash=True)


def byte_range(arguments: dict[str, Any]) -> tuple[int, int]:
    """(first, last) byte of a read, the length cut to the answer cap."""
    try:
        first = max(int(arguments.get("offset") or 0), 0)
        length = min(max(int(arguments.get("length") or 100_000), 1), MAX_BYTES - 1)
    except (TypeError, ValueError):
        raise ConnectorError("offset and length must be numbers", kind="invalid_input") from None
    return first, first + length - 1


def content_of(raw: bytes, headers: httpx.Headers, first: int) -> dict[str, Any]:
    """An object's bytes for the model: the text, or the first BINARY_PREVIEW bytes in base64."""
    total = (headers.get("content-range") or "").rpartition("/")[2]
    out: dict[str, Any] = {"offset": first, "bytes": len(raw), "type": headers.get("content-type", ""),
                           "total": int(total) if total.isdigit() else None}
    try:
        out["text"] = raw.decode("utf-8")
    except UnicodeDecodeError:
        out.update(binary=True, base64=base64.b64encode(raw[:BINARY_PREVIEW]).decode(),
                   shown=min(len(raw), BINARY_PREVIEW))
    return out


# --------------------------------------------------------------------------- XML answers


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _element(element) -> Any:
    children = list(element)
    if not children:
        return (element.text or "").strip()
    out: dict[str, Any] = {}
    for child in children:
        name, value = _local(child.tag), _element(child)
        if name in out:
            out[name] = (out[name] if isinstance(out[name], list) else [out[name]]) + [value]
        else:
            out[name] = value
    return out


def xml_data(raw: bytes) -> dict[str, Any]:
    """The XML answer as dictionaries (namespaces dropped; a repeated tag becomes a list)."""
    try:
        root = safe_xml(raw)
    except Exception as exc:
        raise ConnectorError(f"unreadable XML answer ({type(exc).__name__})") from None
    value = _element(root)
    return value if isinstance(value, dict) else {"text": value}


def as_list(value: Any) -> list:
    if value in (None, ""):
        return []
    return value if isinstance(value, list) else [value]


def dig(data: Any, *keys: str) -> Any:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


# --------------------------------------------------------------------------- the shared runner


class CloudRunner(RestRunner):
    """The address check, the signed send and the token cache shared by the cloud connectors."""

    def __init__(self, spec, config, credential, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(spec, config, credential, transport=transport)
        self._tokens: dict[str, tuple[str, float]] = {}
        self._token_lock = asyncio.Lock()
        self._hidden: list[str] = []                       # secrets met on the way (keys, assertions), for redaction

    # ------------------------------------------------------------------ addresses

    def options(self) -> dict[str, Any]:
        return options_of(self.spec, self.config)

    def origins(self) -> list[str]:
        raise NotImplementedError

    def accepts(self, url: str) -> bool:
        return any(same_origin(url, origin) for origin in self.origins())

    def is_cloud(self, url: str) -> bool:
        return True

    async def _check(self, url: str) -> str | None:
        problem = static_problem(url)
        if problem:
            return problem
        if not self.accepts(url):
            return "the address is not the connector's service"
        if self.is_cloud(url):
            return None if urlsplit(url).scheme == "https" else "a cloud service is reached over https only"
        if self._transport is not None:
            return None
        return await url_problem(url, allow_private=True)

    # ------------------------------------------------------------------ credentials

    def secret(self) -> str:
        raw = self.credential.raw()
        if not raw:
            raise ConnectorError(f"{self.spec.label}: no credential (environment variable {self.config.env_var} or "
                                 f"data/secrets/connector_{self.config.name})", kind="refused")
        return raw

    def hide(self, *values: str) -> None:
        self._hidden.extend(value for value in values if value)

    def _secrets(self) -> list[str]:
        return [self.credential.raw(), *self._hidden, *(token for token, _ in self._tokens.values())]

    def aws_signer(self, region: str, service: str, unsigned: bool = False) -> Callable[[httpx.Request], Any]:
        keys = aws_keys(self.secret(), self.config.account, self.spec.label)
        self.hide(keys.secret_access_key, keys.session_token)

        async def sign(request: httpx.Request) -> None:
            path, _, query = request.url.raw_path.decode("ascii").partition("?")
            signed = {"host": request.headers["host"]}
            for name, value in request.headers.items():
                if name.lower().startswith("x-amz-") or name.lower() in ("content-type", "range"):
                    signed[name.lower()] = value
            request.headers.update(sigv4.sign(request.method, path, query, signed, request.content, keys, region,
                                              service, unsigned=unsigned, content_header=service == "s3"))
        return sign

    async def token(self, key: str, endpoint: str, form: dict[str, str]) -> str:
        """An OAuth access token of the provider (client credentials, JWT bearer), kept in memory until it expires."""
        async with self._token_lock:
            held = self._tokens.get(key)
            if held and held[1] - time.time() > TOKEN_MARGIN_S:
                return held[0]
            options: dict[str, Any] = {"follow_redirects": False, "timeout": self.config.timeout_s}
            client = (make_client("local", transport=self._transport, **options) if self._transport is not None
                      else make_client("online", pinned=True, **options))
            async with client:
                try:
                    response = await client.post(endpoint, data=form, headers={"Accept": "application/json"})
                except (httpx.HTTPError, PermissionError) as exc:
                    raise ConnectorError(f"{self.spec.label}: the sign-in failed ({type(exc).__name__})") from None
            try:
                data = response.json()
            except ValueError:
                data = {}
            value = data.get("access_token") if isinstance(data, dict) else None
            if response.status_code != 200 or not isinstance(value, str) or not value:
                reason = str(data.get("error") or "") if isinstance(data, dict) else ""
                raise ConnectorError(f"{self.spec.label}: the sign-in was refused (HTTP {response.status_code}"
                                     f"{', ' + reason[:80] if reason else ''})", kind="refused",
                                     status=response.status_code)
            lifetime = data.get("expires_in")
            try:
                seconds = float(lifetime)
            except (TypeError, ValueError):
                seconds = 3000.0
            self._tokens[key] = (value, time.time() + seconds)
            return value

    # ------------------------------------------------------------------ one call

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        handler = getattr(self, f"op_{operation.name}", None)
        if handler is None:
            raise ConnectorError(f"{self.spec.label}: unknown operation {operation.name}", kind="invalid_input")
        try:
            return await handler(operation, dict(arguments))
        except (ValueError, TypeError, AttributeError) as exc:   # a value the model sent, or an answer of another shape
            raise ConnectorError(f"{self.spec.label} {operation.name}: unusable value or answer "
                                 f"({type(exc).__name__})", kind="invalid_input") from None

    async def send(self, operation: Operation, call: Call) -> tuple[int, httpx.Headers, bytes]:
        cloud = self.is_cloud(call.url)
        headers = {"Accept": "application/json", "User-Agent": "CarlEgid", **call.headers}
        try:
            async with self._client(cloud) as client:
                if call.sign is not None:
                    client.event_hooks["request"].append(call.sign)     # after the address check: signs what leaves

                async def attempt() -> httpx.Response:
                    request = client.build_request(call.method, call.url, content=call.body, headers=headers)
                    return await client.send(request, stream=True)

                response = await retry_safe(attempt, method=call.method, idempotent=True)
                try:
                    raw = b""
                    async for chunk in response.aiter_bytes():
                        raw += chunk
                        if len(raw) > MAX_BYTES:
                            raise ConnectorError(f"{self.spec.label}: the answer is larger than {MAX_BYTES:,} bytes: "
                                                 "ask for less (a prefix, a smaller length)")
                finally:
                    await response.aclose()
                return response.status_code, response.headers, raw
        except (UrlRefused, PermissionError) as exc:
            raise ConnectorError(f"{self.spec.label}: address refused ({exc})", kind="refused") from None
        except httpx.HTTPError as exc:
            where = urlsplit(call.url)
            raise ConnectorError(f"{self.spec.label}: {type(exc).__name__} reaching {where.scheme}://{where.netloc}"
                                 ) from None

    async def fetch(self, operation: Operation, call: Call) -> tuple[httpx.Headers, bytes]:
        """The answer of a call that must succeed (2xx); ConnectorError naming the status otherwise."""
        status, headers, raw = await self.send(operation, call)
        if 300 <= status < 400:
            raise ConnectorError(f"{self.spec.label} {operation.name}: HTTP {status}, a redirect, not followed: check "
                                 "the region / endpoint", status=status)
        if status >= 400:
            raise self.failure(operation, status, raw)
        return headers, raw


# --------------------------------------------------------------------------- S3


class S3Runner(CloudRunner):
    """ListBuckets, ListObjectsV2, HeadObject, GetObject (with a range) on the owner's S3 or S3-compatible store."""

    def endpoint(self) -> str:
        endpoint = s3_endpoint(self.options(), self.config.url)
        if not endpoint:
            raise ConnectorError("S3: no endpoint (options.provider and region / account_id, or options.endpoint "
                                 "for a custom store)", kind="invalid_input")
        return endpoint

    def provider(self) -> str:
        return str(self.options().get("provider") or "aws")

    def region(self) -> str:
        return "auto" if self.provider() == "r2" else str(self.options().get("region") or "us-east-1")

    def virtual(self, bucket: str) -> bool:
        style = str(self.options().get("style") or ("path" if self.provider() == "custom" else "virtual"))
        return style == "virtual" and bool(DNS_BUCKET.match(bucket))

    def origins(self) -> list[str]:
        return [self.endpoint()]

    def accepts(self, url: str) -> bool:
        endpoint = urlsplit(self.endpoint())
        target = urlsplit(url)
        if same_origin(url, self.endpoint()):
            return True
        label, _, rest = (target.hostname or "").partition(".")
        return (rest == endpoint.hostname and bool(DNS_BUCKET.match(label)) and target.scheme == endpoint.scheme
                and target.port == endpoint.port)

    def is_cloud(self, url: str) -> bool:
        return self.provider() != "custom"

    def url(self, bucket: str, key: str = "") -> str:
        name = str(bucket or "").strip()
        if not S3_BUCKET.match(name) or ".." in name:
            raise ConnectorError(f"bucket: not a bucket name ({name[:60]!r})", kind="invalid_input")
        path = object_path("key", key) if key else ""
        endpoint = urlsplit(self.endpoint())
        if self.virtual(name):
            return f"{endpoint.scheme}://{name}.{endpoint.netloc}/{path}"
        return f"{endpoint.scheme}://{endpoint.netloc}/{name}" + (f"/{path}" if path else "")

    def signed(self, method: str, url: str, headers: dict[str, str] | None = None) -> Call:
        unsigned = self.options().get("unsigned_payload") is True
        return Call(method, url, headers=dict(headers or {}), sign=self.aws_signer(self.region(), "s3", unsigned))

    async def op_buckets(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        _, raw = await self.fetch(operation, self.signed("GET", self.endpoint() + "/"))
        data = xml_data(raw)
        return {"buckets": [{"name": item.get("Name"), "created": item.get("CreationDate")}
                            for item in as_list(dig(data, "Buckets", "Bucket")) if isinstance(item, dict)],
                "owner": dig(data, "Owner", "DisplayName") or dig(data, "Owner", "ID")}

    async def op_objects(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        try:
            limit = min(max(int(arguments.get("limit") or 100), 1), 1000)
        except (TypeError, ValueError):
            limit = 100
        url = with_query(self.url(arguments.get("bucket")), [
            ("list-type", 2), ("prefix", arguments.get("prefix")), ("delimiter", arguments.get("delimiter")),
            ("continuation-token", arguments.get("continuation")), ("start-after", arguments.get("start_after")),
            ("max-keys", limit)])
        _, raw = await self.fetch(operation, self.signed("GET", url))
        data = xml_data(raw)
        return {"objects": [{"key": item.get("Key"), "size": int(item["Size"]) if str(item.get("Size", "")).isdigit()
                             else item.get("Size"), "modified": item.get("LastModified"),
                             "storage_class": item.get("StorageClass")}
                            for item in as_list(data.get("Contents")) if isinstance(item, dict)],
                "prefixes": [item.get("Prefix") for item in as_list(data.get("CommonPrefixes"))
                             if isinstance(item, dict)],
                "truncated": data.get("IsTruncated") == "true", "continuation": data.get("NextContinuationToken")}

    async def op_head(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        url = self.url(arguments.get("bucket"), arguments.get("key"))
        headers, _ = await self.fetch(operation, self.signed("HEAD", url))
        return {"key": arguments.get("key"), "size": int(headers.get("content-length") or 0),
                "type": headers.get("content-type", ""), "modified": headers.get("last-modified", ""),
                "etag": headers.get("etag", ""), "storage_class": headers.get("x-amz-storage-class", "STANDARD"),
                "metadata": {name[len("x-amz-meta-"):]: value for name, value in headers.items()
                             if name.lower().startswith("x-amz-meta-")}}

    async def op_get(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        first, last = byte_range(arguments)
        url = self.url(arguments.get("bucket"), arguments.get("key"))
        headers, raw = await self.fetch(operation, self.signed("GET", url, {"Range": f"bytes={first}-{last}"}))
        return {"key": arguments.get("key"), **content_of(raw[:last - first + 1], headers, first)}


def runner_for(tool, profile: str = "") -> CloudRunner:
    """
    The cloud runner of a connector tool, or of one of its named profiles (profiles.py): made at its first call,
    then kept with the tool, one per profile (each with its own configuration, credential and token cache).
    """
    runners = tool.__dict__.setdefault("_cloud_runners", {})
    runner = runners.get(profile)
    if runner is None:
        from engine.integrations.connectors import cloud_providers

        kinds = {"s3": S3Runner, "aws": cloud_providers.AwsRunner, "azure": cloud_providers.AzureRunner,
                 "gcp": cloud_providers.GcpRunner}
        kind = kinds.get(tool.spec.name)
        if kind is None:
            raise ConnectorError(f"{tool.spec.label}: no cloud runner", kind="invalid_input")
        profiles = getattr(tool, "profiles", {}) or {}
        if profile and profile not in profiles:
            raise ConnectorError(f"{tool.spec.label}: unknown profile {profile!r}", kind="invalid_input")
        config, credential = ((profiles[profile], tool._profile_credentials[profile]) if profile
                              else (tool.config, tool.credential))
        runner = kind(tool.spec, config, credential, transport=tool.rest._transport)
        runners[profile] = runner
    return runner
