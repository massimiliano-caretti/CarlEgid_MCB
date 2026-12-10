"""
The HTTP side of the native connectors: one Operation (spec.py) turned into one request, its answer into a bounded
result for the model.

Safety of addresses and secrets:
  - a cloud service (a fixed base URL in the catalogue) is reached over https only, on the hosts of its catalogue
    entry, through a pinned client (engine/core/platform/http_client.make_client pinned=True: every address the name
    resolves to must be public, the connection goes to the checked address: DNS-rebinding safe);
  - a self-hosted service is reached at the address the owner typed (a private address is a legitimate choice);
    every request is checked by the SSRF guard (engine/security/guards/url_guard.url_problem: no link-local / cloud
    metadata address, never CarlEgid's own ports, no user:password@ inside the address) and must stay on that
    origin;
  - the base address is the catalogue's or the owner's, filled with the owner's options (each a plain name,
    spec.option_value: a shop never brings its own host), never with the model's arguments; the path values are
    checked identifiers unless the catalogue says otherwise (spec.py, "Path values");
  - redirects are never followed (a credential never travels to another host; a 3xx answer is an error), the answer
    is read up to MAX_BYTES, and the secret is cut out of every text that leaves this module (an error body that
    echoes it).
Credentials: the token from the connector's Credential (config.py), or an OAuth refresh record exchanged at the
catalogue's token endpoint for an access token kept in memory (refreshed shortly before it expires, and once after
a 401).
Tests pass `transport` (httpx.MockTransport): the same requests, no network, the address checks reduced to the
static ones (scheme, host of the catalogue, origin).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import ssl
import time
from typing import Any, Callable
from urllib.parse import quote, urljoin, urlsplit

import httpx

from engine.core.platform.http_client import make_client, retry_safe
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.spec import (FREE_TEXT_PATH, ConnectorError, ConnectorSpec, Operation,
                                                 free_segment, identifier, option_value)
from engine.security.guards.url_guard import UrlRefused, guard_hooks, same_origin, static_problem, url_problem

logger = logging.getLogger(__name__)

MAX_BYTES = 2_000_000            # an answer is read up to this size, then refused
MAX_OUTPUT_CHARS = 12_000        # the JSON the model reads (the structured result keeps the whole page)
REFRESH_MARGIN_S = 60
UNIX_PREFIX = "unix://"


def quoted(value: Any, keep_slashes: bool = False) -> str:
    return quote(str(value), safe="/" if keep_slashes else "")


def wire_names(names: tuple[str, ...]) -> list[tuple[str, str]]:
    """("limit=page_size", "q") -> [("limit", "page_size"), ("q", "q")]: the argument and its name on the wire."""
    pairs = []
    for item in names:
        argument, _, wire = item.partition("=")
        pairs.append((argument, wire or argument))
    return pairs


def redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "***")
    return text


def compact(data: Any, limit: int = MAX_OUTPUT_CHARS) -> str:
    """The answer as JSON text for the model, cut at `limit` characters and saying so."""
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1, default=str)
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... (cut: {len(text):,} characters in all; ask for fewer results or one item)"


def pick(data: Any, dotted: str) -> Any:
    for key in [part for part in dotted.split(".") if part]:
        if not isinstance(data, dict) or key not in data:
            return data
        data = data[key]
    return data


class RestRunner:
    """The HTTP calls of one configured connector (one runner per tool; no connection is held between calls)."""

    def __init__(self, spec: ConnectorSpec, config: ServiceConfig, credential: Credential,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.spec = spec
        self.config = config
        self.credential = credential
        self._transport = transport
        self._access: tuple[str, float] | None = None            # (OAuth access token, expiry) in memory only
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ addresses

    def options(self) -> dict[str, Any]:
        """The owner's options over the catalogue's defaults (empty values do not count)."""
        return {**self.spec.defaults, **{k: v for k, v in self.config.options.items() if v not in (None, "")}}

    def fill(self, base: str) -> str:
        """A base address with {url} and the owner's options; ConnectorError when one is missing or not a plain name."""
        values = {"url": self.config.url.rstrip("/")}
        for key, value in self.options().items():
            if "{" + str(key) + "}" in base:
                values[key] = option_value(key, value)
        try:
            return base.format(**values).rstrip("/")
        except (KeyError, IndexError) as exc:
            raise ConnectorError(f"{self.spec.label}: the option {exc} is missing (options in its settings)",
                                 kind="invalid_input") from None

    def base_for(self, operation: Operation) -> str:
        if self._socket():
            return "http://localhost"                      # a local socket (Docker, Podman): the host is a placeholder
        base = operation.base or self.spec.base_url or self.config.url
        if not base:
            raise ConnectorError(f"{self.spec.label}: no address configured (integrations.connectors.services."
                                 f"{self.spec.name}.url)", kind="invalid_input")
        return self.fill(base)

    def _socket(self) -> str:
        url = self.config.url
        return url[len(UNIX_PREFIX):] if url.startswith(UNIX_PREFIX) else ""

    def allowed_origins(self) -> list[str]:
        bases = {item.base for item in self.spec.operations if item.base} | {self.spec.base_url}
        origins = []
        for base in bases - {""}:
            try:
                origins.append(self.fill(base))
            except ConnectorError:
                continue
        if self.spec.self_hosted and self.config.url and not self._socket():
            origins.append(self.config.url)
        return origins

    def cloud_bases(self) -> list[str]:
        """The fixed public API addresses of the catalogue entry (never an owner-typed one)."""
        bases = {item.base for item in self.spec.operations if item.base} | {self.spec.base_url}
        filled = set()
        for base in bases - {""}:
            if "{url}" in base:
                continue
            try:
                filled.add(self.fill(base))            # a fixed host with the owner's library / shop in it
            except ConnectorError:
                continue
        return sorted(filled)

    async def _check(self, url: str) -> str | None:
        """None when a request to `url` may leave (see the module docstring), else the reason."""
        if self._socket():
            return None if urlsplit(url).hostname == "localhost" else "a socket connector talks to its socket only"
        problem = static_problem(url)
        if problem:
            return problem
        if not any(same_origin(url, origin) for origin in self.allowed_origins()):
            return "the address is not the connector's service"
        cloud = any(same_origin(url, base) for base in self.cloud_bases())
        if cloud and urlsplit(url).scheme != "https":
            return "a cloud service is reached over https only"
        if self._transport is not None or cloud:
            return None                            # cloud: the pinned transport checks the public addresses
        return await url_problem(url, allow_private=True)

    def _client(self, cloud: bool) -> httpx.AsyncClient:
        options: dict[str, Any] = {"follow_redirects": False, "event_hooks": guard_hooks(self._check),
                                   "timeout": self.config.timeout_s}
        if self.config.ca_file:
            options["verify"] = ssl.create_default_context(cafile=self.config.ca_file)
        elif not self.config.verify_tls:
            options["verify"] = False              # the owner's explicit choice (a self-signed Proxmox); the doctor says it
        if self._transport is not None:
            return make_client("local", transport=self._transport, **options)
        if self._socket():
            return make_client("local", transport=httpx.AsyncHTTPTransport(uds=self._socket()), **options)
        return make_client("online", pinned=True, **options) if cloud else make_client("local", **options)

    # ------------------------------------------------------------------ credentials

    def _secrets(self) -> list[str]:
        found = [self.credential.raw()]
        if self._access:
            found.append(self._access[0])
        record = self.credential.refresh_record() or {}
        return found + [record.get("refresh_token", ""), record.get("client_secret", "")]

    async def _oauth_token(self, force: bool = False) -> str:
        record = self.credential.refresh_record()
        if record is None:
            return self.credential.raw()
        async with self._lock:
            if self._access and not force and self._access[1] - time.time() > REFRESH_MARGIN_S:
                return self._access[0]
            endpoint = self.config.oauth_endpoint(self.spec.auth.oauth_token_url)
            form = {"grant_type": "refresh_token", "refresh_token": record["refresh_token"],
                    "client_id": record["client_id"]}
            if record["client_secret"]:
                form["client_secret"] = record["client_secret"]
            options: dict[str, Any] = {"follow_redirects": False, "timeout": self.config.timeout_s}
            client = (make_client("local", transport=self._transport, **options) if self._transport is not None
                      else make_client("online", pinned=True, **options))
            async with client:
                try:
                    response = await client.post(endpoint, data=form, headers={"Accept": "application/json"})
                except httpx.HTTPError as exc:
                    raise ConnectorError(f"{self.spec.label}: the token refresh failed ({type(exc).__name__})") from None
            try:
                data = response.json()
            except ValueError:
                data = {}
            token = data.get("access_token") if isinstance(data, dict) else None
            if response.status_code != 200 or not isinstance(token, str) or not token:
                reason = str(data.get("error") or f"HTTP {response.status_code}") if isinstance(data, dict) else ""
                raise ConnectorError(f"{self.spec.label}: the sign-in was refused ({reason[:80]}): renew the refresh "
                                     "token", kind="refused", status=response.status_code)
            lifetime = data.get("expires_in")
            expiry = time.time() + (float(lifetime) if isinstance(lifetime, (int, float)) else 3000.0)
            self._access = (token, expiry)
            return token

    async def _authorise(self, headers: dict[str, str], query: dict[str, Any], force: bool = False) -> None:
        auth = self.spec.auth
        if auth.kind == "none":
            return
        secret = await self._oauth_token(force) if auth.oauth_token_url else self.credential.raw()
        if not secret:
            if auth.optional:
                return
            raise ConnectorError(f"{self.spec.label}: no credential (environment variable {self.config.env_var} or "
                                 f"data/secrets/connector_{self.spec.name})", kind="refused")
        if auth.kind in ("bearer", "header"):
            headers[auth.header] = f"{auth.prefix if auth.kind == 'bearer' else ''}{secret}"
        elif auth.kind == "basic" and not self.config.account and auth.bearer_without_account:
            headers["Authorization"] = f"Bearer {secret}"
        elif auth.kind == "basic":
            if not self.config.account:
                raise ConnectorError(f"{self.spec.label}: no account (integrations.connectors.services."
                                     f"{self.spec.name}.account: {self.spec.account_hint or 'the user name'})",
                                     kind="invalid_input")
            pair = f"{self.config.account}:{secret}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        elif auth.kind == "query":
            for parameter, source in auth.query.items():
                query[parameter] = secret if source == "secret" else self.config.account

    # ------------------------------------------------------------------ one call

    def build(self, operation: Operation, arguments: dict[str, Any]) -> tuple[str, dict, Any]:
        """(url, query, JSON body or None) of a call: the path filled, the query and the body from the arguments."""
        if operation.prepare is not None:
            arguments = operation.prepare(dict(arguments))
        path = operation.path
        for name in [part.split("}")[0] for part in path.split("{")[1:]]:
            path = path.replace("{" + name + "}", self.path_value(operation, name, arguments))
        query = dict(operation.fixed_query)
        for argument, wire in wire_names(operation.query):
            if arguments.get(argument) not in (None, ""):
                value = arguments[argument]
                query[wire] = ("true" if value else "false") if isinstance(value, bool) else value
        body: Any = None
        if operation.body_arg:
            body = arguments.get(operation.body_arg) or {}
        elif operation.body or operation.fixed_body:
            body = dict(operation.fixed_body)
            for argument, wire in wire_names(operation.body):
                if argument in arguments:
                    body[wire] = arguments[argument]
        return self.base_for(operation) + path, query, body

    def path_value(self, operation: Operation, name: str, arguments: dict[str, Any]) -> str:
        """One {placeholder} of the path, checked as spec.py "Path values" says, percent-encoded."""
        if name == "account" and name not in arguments:
            if not self.config.account:
                raise ConnectorError(f"{self.spec.label}: no account configured", kind="invalid_input")
            return free_segment(name, self.config.account)        # the owner's own user name (Nextcloud)
        value = arguments.get(name)
        if value in (None, ""):
            raise ConnectorError(f"argument {name!r} is required for {operation.name}", kind="invalid_input")
        if name in operation.raw_path:
            value = str(value).strip("/")
            if ".." in value.split("/"):
                raise ConnectorError(f"{name}: '..' is not allowed in a path", kind="invalid_input")
            return quoted(value, keep_slashes=True)
        if name in operation.free_path or name in FREE_TEXT_PATH:
            return free_segment(name, value)
        return identifier(name, value, slash=name in operation.slash_path)

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        """The answer of one operation (parsed JSON, or text); ConnectorError when it fails."""
        url, query, body = self.build(operation, arguments)
        status, raw, content_type = await self.exchange(operation, url, query, body)
        return self._answer(operation, status, raw, content_type)

    async def exchange(self, operation: Operation, url: str, query: dict, body: Any) -> tuple[int, bytes, str]:
        """One request with the credential (status, raw answer, content type); a 401 refreshes an OAuth token once."""
        extra = {**self.spec.headers, **operation.headers}
        options = self.options()
        for header, option in self.spec.option_headers.items():
            if options.get(option) not in (None, ""):
                extra[header] = option_value(option, options[option])
        if operation.arg_header:                           # Dropbox content calls: the arguments in a JSON header
            extra[operation.arg_header] = json.dumps(body or {}, ensure_ascii=True)
            body = None
        cloud = any(same_origin(url, base) for base in self.cloud_bases())
        for attempt in (0, 1):
            headers = {"Accept": "application/json", "User-Agent": "CarlEgid", **extra}
            request_query = dict(query)
            await self._authorise(headers, request_query, force=attempt == 1)
            answer = await self._send(operation, url, request_query, body, headers, cloud)
            if answer[0] == 401 and attempt == 0 and self.credential.refresh_record() is not None:
                continue                                   # one refresh of the OAuth access token, one retry
            return answer
        raise AssertionError("unreachable")

    async def fetch(self, url: str, query: dict | None = None, name: str = "sync") -> Any:
        """A GET of an address of the service (a page of a listing, a nextLink / deltaLink), parsed like call()."""
        operation = Operation(name, "a read of the document sync")
        status, raw, content_type = await self.exchange(operation, url, dict(query or {}), None)
        return self._answer(operation, status, raw, content_type)

    async def download(self, url: str, query: dict | None, write: Callable[[bytes], None], *,
                       redirect_hosts: tuple[str, ...] = ()) -> str:
        """
        A file's bytes streamed into `write`, which keeps its own size limit (it raises to stop): the credential, the
        address checks and the one OAuth refresh of exchange(), but not MAX_BYTES. A 3xx to an https address on a
        host ending in one of `redirect_hosts` (Graph's pre-authenticated download address) is followed once,
        WITHOUT the credential, through a pinned public client. Returns the content type; ConnectorError otherwise.
        """
        operation = Operation("download", "a file of the document sync")
        cloud = any(same_origin(url, base) for base in self.cloud_bases())
        for attempt in (0, 1):
            headers = {"Accept": "*/*", "User-Agent": "CarlEgid", **self.spec.headers}
            request_query = dict(query or {})
            await self._authorise(headers, request_query, force=attempt == 1)
            status, detail, content_type = await self._stream(self._client(cloud), url, request_query, headers, write)
            if not (status == 401 and attempt == 0 and self.credential.refresh_record() is not None):
                break
        if 300 <= status < 400:
            target = urljoin(url, detail.decode("latin-1"))
            where = urlsplit(target)
            if where.scheme != "https" or not any((where.hostname or "").endswith(host) for host in redirect_hosts):
                raise ConnectorError(f"{self.spec.label} download: HTTP {status}, a redirect to "
                                     f"{where.scheme}://{where.hostname}, not followed", status=status)
            options: dict[str, Any] = {"follow_redirects": False, "timeout": self.config.timeout_s}
            client = (make_client("local", transport=self._transport, **options) if self._transport is not None
                      else make_client("online", pinned=True, **options))
            status, detail, content_type = await self._stream(client, target, {}, {"User-Agent": "CarlEgid"}, write)
        if status >= 300:
            raise self.failure(operation, status, detail if status >= 400 else b"")
        return content_type

    async def _stream(self, client: httpx.AsyncClient, url: str, query: dict, headers: dict,
                      write: Callable[[bytes], None]) -> tuple[int, bytes, str]:
        """(status, the Location of a 3xx or the start of an error body, content type); a 2xx body goes to write."""
        try:
            async with client:
                request = client.build_request("GET", url, params=query or None, headers=headers)
                response = await retry_safe(lambda: client.send(request, stream=True), method="GET")
                try:
                    content_type = response.headers.get("content-type", "")
                    if 300 <= response.status_code < 400:
                        return response.status_code, response.headers.get("location", "").encode("latin-1"), ""
                    if response.status_code >= 400:
                        detail = b""
                        async for chunk in response.aiter_bytes():
                            detail += chunk
                            if len(detail) > 4000:
                                break
                        return response.status_code, detail, content_type
                    async for chunk in response.aiter_bytes():
                        write(chunk)
                    return response.status_code, b"", content_type
                finally:
                    await response.aclose()
        except (UrlRefused, PermissionError) as exc:
            raise ConnectorError(f"{self.spec.label}: address refused ({exc})", kind="refused") from None
        except httpx.HTTPError as exc:
            where = urlsplit(url)
            raise ConnectorError(f"{self.spec.label}: {type(exc).__name__} reaching {where.scheme}://{where.netloc}"
                                 ) from None

    def failure(self, operation: Operation, status: int, raw: bytes) -> ConnectorError:
        detail = redact(raw.decode("utf-8", errors="replace"), self._secrets()).strip().replace("\n", " ")[:300]
        meaning = {401: "the credential was refused", 403: "not allowed for this credential (scope or role)",
                   404: "not found", 409: "conflict", 429: "rate limited: try again later"}.get(status, "failed")
        return ConnectorError(f"{self.spec.label} {operation.name}: HTTP {status}, {meaning}"
                              + (f": {detail}" if detail else ""),
                              kind="refused" if status in (401, 403) else "execution", status=status)

    async def _send(self, operation: Operation, url: str, query: dict, body: Any, headers: dict,
                    cloud: bool) -> tuple[int, bytes, str]:
        content = None
        if body is not None:
            content = json.dumps(body).encode() if not isinstance(body, (bytes, str)) else (
                body.encode() if isinstance(body, str) else body)
            headers.setdefault("Content-Type", "application/json")
        try:
            async with self._client(cloud) as client:
                async def send() -> httpx.Response:
                    request = client.build_request(operation.method, url, params=query or None, content=content,
                                                   headers=headers)
                    return await client.send(request, stream=True)

                response = await retry_safe(send, method=operation.method, idempotent=not operation.write)
                try:
                    raw = b""
                    async for chunk in response.aiter_bytes():
                        raw += chunk
                        if len(raw) > MAX_BYTES:
                            raise ConnectorError(f"{self.spec.label}: the answer is larger than {MAX_BYTES:,} bytes: "
                                                 "ask for fewer results")
                finally:
                    await response.aclose()
                return response.status_code, raw, response.headers.get("content-type", "")
        except UrlRefused as exc:
            raise ConnectorError(f"{self.spec.label}: address refused ({exc})", kind="refused") from None
        except PermissionError as exc:                         # the pinned transport's refusal
            raise ConnectorError(f"{self.spec.label}: address refused ({exc})", kind="refused") from None
        except httpx.HTTPError as exc:
            where = urlsplit(url)
            raise ConnectorError(f"{self.spec.label}: {type(exc).__name__} reaching {where.scheme}://{where.netloc}"
                                 ) from None

    def _answer(self, operation: Operation, status: int, raw: bytes, content_type: str) -> Any:
        text = raw.decode("utf-8", errors="replace")
        if status >= 400:
            raise self.failure(operation, status, raw)
        if 300 <= status < 400:
            raise ConnectorError(f"{self.spec.label} {operation.name}: HTTP {status}, a redirect, not followed: check "
                                 "the address", status=status)
        if not text.strip():
            return {"ok": True, "status": status}
        if operation.parse is not None:
            return redact(str(operation.parse(raw)), self._secrets())
        if operation.text or ("json" not in content_type and not text.lstrip().startswith(("{", "["))):
            return redact(text, self._secrets())
        try:
            data = json.loads(text)
        except ValueError:
            return redact(text, self._secrets())
        data = pick(data, operation.result) if operation.result else data
        if operation.shape is None:
            return data
        try:
            return operation.shape(data)
        except ConnectorError as exc:                      # a GraphQL error list may echo what was sent
            raise ConnectorError(redact(str(exc), self._secrets()), kind=exc.kind) from None
