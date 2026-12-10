"""
The shapes of the connector catalogue (TODO CN-1 ... CN-7): what a service is, how it signs in, what it can do.

    ConnectorSpec   one service: name, label, catalogue group (documents / work / infra / databases / science /
                    automation / commerce), how it is
                    reached (a fixed public API, or an address the owner types for a self-hosted one), how it signs
                    in (Auth), its operations, what it needs (an optional Python library, a program), its official
                    documentation, and `status` (native: CarlEgid talks to it here; planned: listed, not written yet,
                    with the reason in `notes`), `read_only` (it can never write, whatever the settings say:
                    Stripe, Shopify), the options its address needs (`defaults`, `choices`), and `keywords` (a
                    regular expression on the request: the tool is then keyword-only, offered when the request names
                    the service)
    Operation       one call: method + path template (or a driver / local action), which arguments go into the
                    path, the query or the body, whether it WRITES (writes are offered only when the owner turned
                    them on for that connector, and each one is confirmed in a dialog every time)
    Auth            the credential's shape: a bearer token, a token header with its own prefix, HTTP basic (the
                    account in settings, the password / app token as the secret), query parameters (Joplin, Trello),
                    or none (a local socket)

Path values: every {placeholder} filled from the model's arguments must be a plain identifier (letters, digits and
- _ . ~ : @ = + , ; never "", "." or ".."): it can never change the endpoint. The exceptions are declared: `raw_path`
(a file path with "/", never ".."), `slash_path` (owner/name: two identifiers), and the free-text values of
FREE_TEXT_PATH (a sheet range, an index pattern, an Outlook id), each quoted as ONE segment and never "." or "..".
The option values that fill a base address (a Shopify shop, a Zotero library) must match OPTION_VALUE.

A secret is never in this file, in settings.yaml or in a tool argument: it is read at call time from an environment
variable or data/secrets (mode 600, channels.common.SecretStore), and it is never echoed to the model or the logs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping
from urllib.parse import quote

DOCUMENTS, WORK, INFRA, DATABASES = "documents", "work", "infra", "databases"
SCIENCE, AUTOMATION, COMMERCE = "science", "automation", "commerce"
GROUPS = {DOCUMENTS: "CN-1", WORK: "CN-2", INFRA: "CN-3", DATABASES: "CN-4", SCIENCE: "CN-5", AUTOMATION: "CN-6",
          COMMERCE: "CN-7"}
NATIVE, PLANNED = "native", "planned"
# How an operation runs: an HTTP request (rest), a WebDAV listing (webdav), a database driver (driver), the local
# file system (local), or a protocol of its own through its library: SSH / SFTP (ssh), SMB (smb), MQTT (mqtt)
REST, WEBDAV, DRIVER, LOCAL = "rest", "webdav", "driver", "local"
SSH, SMB, MQTT = "ssh", "smb", "mqtt"
SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_~:@=+,-][A-Za-z0-9_.~:@=+,-]*$")
OPTION_VALUE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")     # no "@", ":" or "/": it may sit in a host name
MAX_SEGMENT = 200
# Path arguments that are free text by nature in the catalogue (a sheet range "Data!A1:C9", an index pattern
# "logs-*", an Airtable table name, a Qdrant collection, an Outlook / OneDrive id "D46...!549", a calendar id with "#")
FREE_TEXT_PATH = frozenset({"range", "q", "table", "index", "doc_id", "collection", "message_id", "item_id",
                            "calendar_id"})


class ConnectorError(Exception):
    """A connector call that failed, with a message for the model (never a secret, never a full URL with its query)."""

    def __init__(self, message: str, *, kind: str = "execution", status: int = 0):
        super().__init__(message)
        self.kind = kind                   # execution | invalid_input | refused (credentials) | missing (library)
        self.status = status


def identifier(name: str, value: Any, slash: bool = False) -> str:
    """One checked, percent-encoded path value (two with `slash`: owner/name); ConnectorError when it could escape."""
    text = str(value if value is not None else "").strip()
    parts = text.split("/") if slash else [text]
    if not text or len(text) > MAX_SEGMENT or len(parts) > 2 or any(not SAFE_SEGMENT.match(part) for part in parts):
        raise ConnectorError(f"{name} must be an identifier (letters, digits, - _ . ~ :"
                             f"{' and one /' if slash else ''}), not {text[:60]!r}", kind="invalid_input")
    return "/".join(quote(part, safe="@:,=+~") for part in parts)


def free_segment(name: str, value: Any) -> str:
    """A free-text path value quoted as ONE segment ("/" becomes %2F); never "", "." or "..", no control character."""
    text = str(value if value is not None else "")
    if text.strip() in ("", ".", "..") or any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ConnectorError(f"{name}: not a usable path value ({text[:60]!r})", kind="invalid_input")
    return quote(text, safe="")


def option_value(name: str, value: Any) -> str:
    """An owner's option that fills a base address (a shop, a library id, an API version)."""
    text = str(value if value is not None else "").strip()
    if not OPTION_VALUE.match(text) or len(text) > MAX_SEGMENT:
        raise ConnectorError(f"the option {name} must be a plain name (letters, digits, - _ .), not {text[:60]!r}",
                             kind="invalid_input")
    return text


@dataclass(frozen=True)
class Auth:
    """
    kind: bearer      header `Authorization: <prefix><secret>` (prefix "Bearer " unless said: "Token ", "ApiKey ",
                      "" for ClickUp's personal tokens, "PVEAPIToken=" for Proxmox)
          header      another header name (Qdrant `api-key`)
          basic       HTTP basic: the account from settings (`account`), the secret as the password
          query       query parameters: {param: "secret" | "account"} (Joplin token=..., Trello key=...&token=...)
          none        nothing (a local socket, an unauthenticated local Prometheus)
    oauth_token_url: the token endpoint used when the secret is a refresh-token record (JSON with client_id,
                     client_secret, refresh_token): the access token is refreshed there and kept in memory only.
    oauth_authorize_url, oauth_scope, oauth_write_scope, oauth_params: the sign-in button of Settings > Connectors
                     (connectors/oauth.py): the provider's authorization endpoint, the exact scopes asked (the read
                     ones; the write ones are added only while the connector's writes are on) and the extra
                     parameters that make the provider issue a refresh token (Google access_type=offline...).
                     Placeholders ({tenant}, {url}) are filled from the connector's options and address.
    """
    kind: str = "bearer"
    prefix: str = "Bearer "
    header: str = "Authorization"
    query: Mapping[str, str] = field(default_factory=dict)
    oauth_token_url: str = ""
    oauth_authorize_url: str = ""
    oauth_scope: str = ""
    oauth_write_scope: str = ""
    oauth_params: Mapping[str, str] = field(default_factory=dict)
    optional: bool = False                 # the service may run without credentials (a local Prometheus, Docker)
    # basic without an account: the secret is sent as a bearer token instead (Confluence: an API token with the
    # Atlassian e-mail on Cloud, a personal access token alone on Data Center)
    bearer_without_account: bool = False


@dataclass(frozen=True)
class Operation:
    """
    One call of a connector. path: a template ("/tasks/{task_id}") filled from the arguments (each value quoted as
    one path segment unless the name is in `raw_path`); query / body: the argument names sent as query parameters /
    JSON body fields ("name=wire_name" renames); fixed_query / fixed_body: constants; body_arg: an argument that IS
    the whole JSON body (an Elasticsearch query). base: another base URL for this operation (the Google APIs live on
    several hosts). result: the dotted key of the answer to return ("results", "value"); text: the answer is text
    (a console log), not JSON. prepare: a function of the arguments (checked by the operation's schema) returning
    the arguments the request is built from (it may raise ConnectorError for a bad value). shape: a function of the
    parsed answer returning what the model reads (the useful fields; it may raise ConnectorError: GraphQL errors).
    """
    name: str
    summary: str
    method: str = "GET"
    path: str = ""
    args: Mapping[str, Any] = field(default_factory=dict)        # JSON Schema properties of the arguments
    required: tuple[str, ...] = ()
    query: tuple[str, ...] = ()
    body: tuple[str, ...] = ()
    body_arg: str = ""
    fixed_query: Mapping[str, Any] = field(default_factory=dict)
    fixed_body: Mapping[str, Any] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    arg_header: str = ""                   # the body fields travel as JSON in this header (Dropbox content calls)
    prepare: Callable[[dict], dict] | None = None   # turns the model's arguments into the wire ones (a raw e-mail)
    parse: Callable[[bytes], Any] | None = None     # reads a non-JSON answer (Docker's multiplexed log stream)
    raw_path: tuple[str, ...] = ()
    slash_path: tuple[str, ...] = ()       # owner/name values: two identifiers (a Hugging Face repository)
    free_path: tuple[str, ...] = ()        # free-text values besides FREE_TEXT_PATH, quoted as one segment
    shape: Callable[[Any], Any] | None = None
    base: str = ""
    result: str = ""
    text: bool = False
    write: bool = False
    runner: str = REST

    def schema(self) -> dict[str, Any]:
        """The JSON Schema of this operation's arguments (the catalogue's OperationSpec.args)."""
        schema: dict[str, Any] = {"type": "object", "properties": dict(self.args), "additionalProperties": False}
        if self.required:
            schema["required"] = list(self.required)
        return schema


@dataclass(frozen=True)
class ConnectorSpec:
    name: str
    label: str
    group: str
    summary: str                           # what the model reads about the service (one sentence)
    docs: str                              # the official API documentation the operations follow
    base_url: str = ""                     # a fixed public API ("" = the owner types the address: self-hosted)
    default_url: str = ""                  # suggested address of a self-hosted service (shown, never used unasked)
    auth: Auth = field(default_factory=Auth)
    operations: tuple[Operation, ...] = ()
    status: str = NATIVE
    dependency: str = ""                   # an optional Python library ("duckdb"), imported only when called
    dependency_mb: float = 0.0             # its download size, for the owner's decision
    program: str = ""                      # a program it talks to (docker / podman socket)
    secret_hint: str = ""                  # what to put in the secret (shown in Settings and the doctor)
    account_hint: str = ""                 # what `account` means for this service ("" = not used)
    scopes: str = ""                       # the read-only OAuth scopes to ask for (documentation for the owner)
    notes: str = ""                        # limits, what is left, why it is planned
    read_only: bool = False                # never writes, whatever `writes` says (payments: Stripe, Shopify)
    headers: Mapping[str, str] = field(default_factory=dict)          # sent with every request (an API version)
    option_headers: Mapping[str, str] = field(default_factory=dict)   # {header: option}: sent when the option is set
    defaults: Mapping[str, Any] = field(default_factory=dict)         # option values used when the owner sets none
    choices: Mapping[str, tuple[str, ...]] = field(default_factory=dict)   # {option: allowed values}
    keywords: str = ""                     # a regular expression on the request; "" = found by find_tools / semantics

    def __post_init__(self) -> None:
        if self.read_only and any(op.write for op in self.operations):
            raise ValueError(f"{self.name}: a read-only connector declares a write operation")

    @property
    def self_hosted(self) -> bool:
        return not self.base_url

    @property
    def online(self) -> bool:
        """Talks to a service on the Internet (the diagnostics say which connectors go online)."""
        return bool(self.base_url)

    def operation(self, name: str) -> Operation | None:
        return next((item for item in self.operations if item.name == name), None)


# Small helpers to keep the catalogue readable ---------------------------------------------------------------------

def text(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, **extra}


def number(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "integer", "description": description, **extra}


def flag(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "boolean", "description": description, **extra}


def obj(description: str, properties: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """An object argument. Without properties it is a free JSON object (a query DSL), said as such."""
    schema: dict[str, Any] = {"type": "object", "description": description}
    if properties:
        schema["properties"] = dict(properties)
    else:
        schema["additionalProperties"] = True
    return schema


def strings(description: str) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


def choice(description: str, values: list[str] | tuple[str, ...]) -> dict[str, Any]:
    return {"type": "string", "enum": list(values), "description": description}


def ident(description: str) -> dict[str, Any]:
    """An identifier argument (a path value: see "Path values" above)."""
    return text(description, maxLength=MAX_SEGMENT)


def keep(keys: tuple[str, ...]) -> Callable[[Any], Any]:
    """A shape keeping only these keys of every item of a list answer (or of the one object)."""
    def shape(answer: Any) -> Any:
        if isinstance(answer, list):
            return [{key: item.get(key) for key in keys if key in item} if isinstance(item, dict) else item
                    for item in answer]
        if isinstance(answer, dict):
            return {key: answer.get(key) for key in keys if key in answer}
        return answer
    return shape


LIMIT = number("How many results at most", minimum=1, maximum=100, default=20)
