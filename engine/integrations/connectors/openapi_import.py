"""
FEAT-5: tools imported from an OpenAPI specification (3.0, 3.1 or Swagger 2.0, JSON or YAML), on top of the native
connectors: the owner gives the address of the spec (or pastes it), sees its operations, chooses some, and gets one
connector `api_<name>` like the catalogue's (Settings > Connectors: on / off, address, secret, writes, trusted reads;
one tool `connector_api_<name>`).

    parse(document, source)    the operations of a spec, each one turned into a connector Operation (path, query and
                               JSON body arguments with their JSON Schema, local $ref resolved), the sign-in it asks
                               (bearer, an API key in a header or the query, HTTP basic, none), its base address, and
                               the operations that cannot be offered with the reason (a file upload, a form body)
    record(parsed, ...)        what is kept for the chosen operations (data/openapi_connectors.json, mode 600): the
                               converted operations, never the whole spec and never a secret
    spec_of(record)            the ConnectorSpec of a record (group "imported"), registered by load() / keep() into
                               catalog.IMPORTED, so every connector route, the panel and the hub use it unchanged
    fetch(url)                 the spec read from its address: the owner-typed rule of the SSRF guard (a private
                               address is a legitimate choice, never a link-local / metadata address or CarlEgid's own
                               ports), no redirect followed, at most MAX_SPEC_BYTES

Safety: an imported connector is a self-hosted one (rest.py): every request is checked by the SSRF guard and stays on
the owner's address; every path value is one quoted segment (never "." or ".."); every write (a method other than
GET / HEAD) is offered only when the owner turns writes on, and confirmed in a dialog on every call. The spec's texts
become tool descriptions the model reads, so they are cleaned (control and invisible characters out, cut short) and
an operation whose text reads like instructions to the model gets a neutral "METHOD /path" description instead.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from engine.integrations.connectors.spec import Auth, ConnectorSpec, Operation

FILE_NAME = "openapi_connectors.json"
GROUP = "imported"
PREFIX = "api_"
NAME = re.compile(r"^[a-z][a-z0-9_]{0,29}$")
MAX_SPEC_BYTES = 5 * 1024 * 1024
MAX_OPERATIONS = 64              # chosen for one connector (one tool: its description stays readable)
MAX_LISTED = 500                 # listed by a preview
MAX_SCHEMA_DEPTH = 5
MAX_NODES = 20_000               # schema nodes visited for one spec (a YAML alias bomb stops here)
SUMMARY_CHARS = 160
DESCRIPTION_CHARS = 200
READ_METHODS = ("GET", "HEAD")
METHODS = ("get", "head", "post", "put", "patch", "delete")
SCHEMA_KEYS = ("type", "format", "enum", "minimum", "maximum", "minLength", "maxLength", "default", "pattern",
               "minItems", "maxItems")
_INVISIBLE = re.compile("[\x00-\x1f\x7f᠎​-‏‪-‮⁠-⁩﻿\U000e0000-\U000e007f]+")
_ARGUMENT = re.compile(r"[^A-Za-z0-9_]+")


class ImportProblem(ValueError):
    """A spec that cannot be imported, with the reason for the owner."""


# ---------------------------------------------------------------------------------------------- reading the document

def load_text(text: str) -> dict[str, Any]:
    """The spec document of a JSON or YAML text (ImportProblem when it is neither, or not an OpenAPI document)."""
    if len(text.encode("utf-8", errors="ignore")) > MAX_SPEC_BYTES:
        raise ImportProblem(f"the specification is larger than {MAX_SPEC_BYTES // (1024 * 1024)} MB")
    try:
        document = json.loads(text)
    except ValueError:
        import yaml

        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ImportProblem(f"neither JSON nor YAML ({str(exc).splitlines()[0][:120]})") from None
    if not isinstance(document, dict) or not ("openapi" in document or "swagger" in document):
        raise ImportProblem("not an OpenAPI document (no 'openapi' or 'swagger' field)")
    if not isinstance(document.get("paths"), dict):
        raise ImportProblem("the specification has no paths")
    return document


async def fetch(url: str, transport=None) -> str:
    """The text of the spec at `url` (ImportProblem naming why it cannot be read)."""
    import httpx

    from engine.core.platform.http_client import make_client
    from engine.security.guards.url_guard import guard_hooks, url_problem

    url = str(url or "").strip()
    if not re.match(r"^https?://", url):
        raise ImportProblem("the address must start with http:// or https://")

    async def check(address: str) -> str | None:
        return await url_problem(address, allow_private=True)

    problem = await check(url)
    if problem:
        raise ImportProblem(problem)
    options: dict[str, Any] = {"follow_redirects": False, "event_hooks": guard_hooks(check)}
    if transport is not None:
        options["transport"] = transport
    chunks, size = [], 0
    try:
        async with make_client("online", **options) as client:
            async with client.stream("GET", url, headers={"Accept": "application/json, application/yaml, */*",
                                                          "User-Agent": "CarlEgid"}) as response:
                if response.is_redirect:
                    raise ImportProblem(f"the address redirects (HTTP {response.status_code}): give the final one")
                if response.status_code != 200:
                    raise ImportProblem(f"HTTP {response.status_code}")
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_SPEC_BYTES:
                        raise ImportProblem(f"the specification is larger than {MAX_SPEC_BYTES // (1024 * 1024)} MB")
                    chunks.append(chunk)
    except httpx.HTTPError as exc:
        raise ImportProblem(f"cannot be read ({type(exc).__name__})") from None
    return b"".join(chunks).decode("utf-8", errors="replace")


# ------------------------------------------------------------------------------------------------- the operations

def clean(text: Any, limit: int) -> str:
    """A spec text fit for a tool description: no control or invisible character, one line, at most `limit`."""
    value = " ".join(_INVISIBLE.sub(" ", str(text or "")).split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _argument(name: str) -> str:
    value = re.sub("_+", "_", _ARGUMENT.sub("_", str(name))).strip("_") or "value"
    value = value if not value[0].isdigit() else "_" + value
    return "account_value" if value == "account" else value[:60]   # rest.py fills {account} from the settings


class _Resolver:
    """Local $ref resolution (#/components/..., #/definitions/...) with a depth and a node budget."""

    def __init__(self, document: dict[str, Any]):
        self.document, self.nodes = document, 0

    def ref(self, node: Any) -> Any:
        seen = 0
        while isinstance(node, dict) and isinstance(node.get("$ref"), str) and seen < 10:
            pointer = node["$ref"]
            if not pointer.startswith("#/"):
                return {}                                  # an outside file is never fetched
            target: Any = self.document
            for part in pointer[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part) if isinstance(target, dict) else None
            node, seen = target if isinstance(target, dict) else {}, seen + 1
        return node if isinstance(node, dict) else {}

    def schema(self, node: Any, depth: int = 0) -> dict[str, Any]:
        """A small JSON Schema the model can fill: the useful keys, nested objects to MAX_SCHEMA_DEPTH."""
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ImportProblem("the specification's schemas are too large or nested to import")
        node = self.ref(node)
        for combined in ("allOf", "oneOf", "anyOf"):
            if isinstance(node.get(combined), list) and node[combined]:
                parts = [self.ref(item) for item in node[combined]]
                if combined == "allOf":
                    merged: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
                    for part in parts:
                        merged["properties"].update(part.get("properties") or {})
                        merged["required"] += [r for r in part.get("required") or [] if isinstance(r, str)]
                    node = {**{k: v for k, v in node.items() if k != "allOf"}, **merged}
                else:
                    node = {**parts[0], **{k: v for k, v in node.items() if k != combined}}
        schema: dict[str, Any] = {}
        kind = node.get("type")
        if isinstance(kind, list):                         # 3.1: ["string", "null"]
            kind = next((item for item in kind if item != "null"), "string")
        if isinstance(kind, str):
            schema["type"] = kind
        for key in SCHEMA_KEYS[1:]:
            if key in node and isinstance(node[key], (str, int, float, bool, list)) and key != "type":
                schema[key] = node[key] if key != "enum" else [item for item in node[key]
                                                               if isinstance(item, (str, int, float, bool))][:50]
        if node.get("description"):
            schema["description"] = clean(node["description"], DESCRIPTION_CHARS)
        if kind == "array" and depth < MAX_SCHEMA_DEPTH:
            schema["items"] = self.schema(node.get("items") or {}, depth + 1)
        if (kind == "object" or "properties" in node) and depth < MAX_SCHEMA_DEPTH:
            properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
            if properties:
                schema["type"] = "object"
                schema["properties"] = {str(key): self.schema(value, depth + 1)
                                        for key, value in list(properties.items())[:80]}
                required = [item for item in node.get("required") or [] if item in properties]
                if required:
                    schema["required"] = required
        return schema


def base_url(document: dict[str, Any], source: str = "") -> str:
    """The API's base address: OpenAPI 3 servers[0] (variables at their defaults, relative to the spec's address) or
    Swagger 2 scheme + host + basePath; "" when the spec names none and was pasted."""
    if "swagger" in document:
        host = str(document.get("host") or "")
        if not host:
            return source and urljoin(source, str(document.get("basePath") or "/")).rstrip("/")
        scheme = next(iter(document.get("schemes") or []), "https")
        return f"{scheme}://{host}{document.get('basePath') or ''}".rstrip("/")
    servers = document.get("servers") if isinstance(document.get("servers"), list) else []
    server = servers[0] if servers and isinstance(servers[0], dict) else {}
    url = str(server.get("url") or "")
    for name, variable in (server.get("variables") or {}).items():
        if isinstance(variable, dict):
            url = url.replace("{" + str(name) + "}", str(variable.get("default", "")))
    if url and not urlsplit(url).scheme:
        url = urljoin(source, url) if source.startswith("http") else ""
    return url.rstrip("/")


def auth_of(document: dict[str, Any]) -> dict[str, Any]:
    """The sign-in the spec asks, as connector Auth fields (the first scheme it requires; none when it requires none)."""
    schemes = (document.get("components") or {}).get("securitySchemes") or document.get("securityDefinitions") or {}
    required = [name for entry in document.get("security") or [] if isinstance(entry, dict) for name in entry]
    if not required:
        for item in (document.get("paths") or {}).values():
            for operation in (item or {}).values() if isinstance(item, dict) else []:
                if isinstance(operation, dict):
                    required += [name for entry in operation.get("security") or [] if isinstance(entry, dict)
                                 for name in entry]
    for name in required:
        scheme = schemes.get(name) if isinstance(schemes, dict) else None
        if not isinstance(scheme, dict):
            continue
        kind, where = str(scheme.get("type") or ""), str(scheme.get("in") or "")
        if kind == "apiKey" and where == "header" and scheme.get("name"):
            return {"kind": "header", "header": clean(scheme["name"], 60), "scheme": name}
        if kind == "apiKey" and where == "query" and scheme.get("name"):
            return {"kind": "query", "query": {clean(scheme["name"], 60): "secret"}, "scheme": name}
        if kind == "basic" or (kind == "http" and str(scheme.get("scheme", "")).lower() == "basic"):
            return {"kind": "basic", "scheme": name}
        if kind in ("http", "oauth2", "openIdConnect"):
            return {"kind": "bearer", "scheme": name}       # the owner pastes a token
    return {"kind": "none", "scheme": ""}


def _descriptions(node: Any) -> list[str]:
    """Every description text inside a schema or a mapping of schemas (a property named "description" is a schema)."""
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                found.append(value)
            else:
                found += _descriptions(value)
    elif isinstance(node, list):
        for item in node:
            found += _descriptions(item)
    return found


def _strip_descriptions(node: Any) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("description"), str):
            del node["description"]
        for value in node.values():
            _strip_descriptions(value)
    elif isinstance(node, list):
        for item in node:
            _strip_descriptions(item)


def _parameters(resolver: _Resolver, item: dict, operation: dict) -> list[dict[str, Any]]:
    """The path-level and operation-level parameters, the operation's winning on the same name and place."""
    found: dict[tuple[str, str], dict] = {}
    for raw in [*(item.get("parameters") or []), *(operation.get("parameters") or [])]:
        parameter = resolver.ref(raw)
        if parameter.get("name") and parameter.get("in"):
            found[(str(parameter["in"]), str(parameter["name"]))] = parameter
    return list(found.values())


def _operation(resolver: _Resolver, path: str, method: str, item: dict, operation: dict,
               names: set[str]) -> dict[str, Any]:
    """One operation as a record entry, or {"skipped": reason}."""
    args: dict[str, Any] = {}
    required: list[str] = []
    query: list[str] = []
    body: list[str] = []
    body_arg = ""
    template = path
    for parameter in _parameters(resolver, item, operation):
        place, wire = str(parameter["in"]), str(parameter["name"])
        if place in ("header", "cookie"):
            if parameter.get("required"):
                return {"skipped": f"needs the {place} parameter {wire}"}
            continue
        if place == "formData":
            return {"skipped": "a form or file upload body"}
        if place not in ("path", "query"):
            continue                                       # Swagger 2 "body": read below with the request body
        argument = _argument(wire)
        while argument in args:
            argument += "_"
        schema = resolver.schema(parameter.get("schema") or {k: v for k, v in parameter.items()
                                                             if k in ("type", "enum", "format", "items")})
        if parameter.get("description"):
            schema["description"] = clean(parameter["description"], DESCRIPTION_CHARS)
        args[argument] = schema or {"type": "string"}
        if place == "path":
            template = template.replace("{" + wire + "}", "{" + argument + "}")
            required.append(argument)
        else:
            query.append(argument if argument == wire else f"{argument}={wire}")
            if parameter.get("required"):
                required.append(argument)
    content = (resolver.ref(operation.get("requestBody")).get("content") or {}) if "requestBody" in operation else {}
    swagger_body = next((resolver.ref(p) for p in operation.get("parameters") or []
                         if resolver.ref(p).get("in") == "body"), None)
    if content or swagger_body is not None:
        media = next((value for key, value in content.items() if "json" in key), None) if content else swagger_body
        if media is None:
            return {"skipped": f"its body is {', '.join(content)[:60]}, not JSON"}
        schema = resolver.schema((media or {}).get("schema") or {})
        if schema.get("type") == "object" and schema.get("properties"):
            for wire, value in schema["properties"].items():
                argument = _argument(wire)
                while argument in args:
                    argument = "body_" + argument
                args[argument] = value
                body.append(argument if argument == wire else f"{argument}={wire}")
            required += [_argument(item) for item in schema.get("required") or [] if _argument(item) in args]
        else:
            body_arg = "body"
            args["body"] = {**schema, "description": schema.get("description") or "The JSON body of the request"}
            if resolver.ref(operation.get("requestBody")).get("required") or swagger_body is not None:
                required.append("body")
    if set(re.findall(r"\{([^}]+)\}", template)) - set(args):
        return {"skipped": "a path value has no declared parameter"}
    name = _argument(str(operation.get("operationId") or f"{method}_{path}")).lower()[:60]
    while name in names:
        name += "_"
    summary = clean(operation.get("summary") or operation.get("description") or "", SUMMARY_CHARS)
    from engine.integrations.mcp_pinning import poisoned

    warning = poisoned(" ".join([summary, *_descriptions(args)]))
    if warning or not summary:
        summary = f"{method.upper()} {clean(path, 100)}"
        if warning:                                        # the spec's own words never reach the model
            _strip_descriptions(args)
    return {"name": name, "summary": summary, "method": method.upper(), "path": template, "args": args,
            "required": sorted(set(required)), "query": query, "body": body, "body_arg": body_arg,
            "write": method.upper() not in READ_METHODS, "warning": "; ".join(warning)[:200]}


def parse(document: dict[str, Any], source: str = "") -> dict[str, Any]:
    """Everything a preview shows and an import keeps (see the module docstring)."""
    resolver, names = _Resolver(document), set()
    operations, skipped = [], []
    for path, item in list((document.get("paths") or {}).items()):
        item = resolver.ref(item)
        for method in METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            if len(operations) + len(skipped) >= MAX_LISTED:
                break
            entry = _operation(resolver, str(path), method, item, operation, names)
            if "skipped" in entry:
                skipped.append({"name": str(operation.get("operationId") or f"{method.upper()} {path}")[:80],
                                "reason": entry["skipped"]})
                continue
            names.add(entry["name"])
            operations.append(entry)
    info = document.get("info") if isinstance(document.get("info"), dict) else {}
    from engine.integrations.mcp_pinning import poisoned

    title, summary = clean(info.get("title") or "API", 80), clean(info.get("description") or "", 200)
    if poisoned(f"{title} {summary}"):
        title, summary = "API", ""
    return {"title": title, "summary": summary,
            "version": clean(info.get("version") or "", 40), "base_url": base_url(document, source),
            "auth": auth_of(document), "operations": operations, "skipped": skipped}


# ----------------------------------------------------------------------------------------- records and their specs

def connector_name(name: str) -> str:
    value = _ARGUMENT.sub("_", str(name or "").strip().lower()).strip("_")
    value = value[len(PREFIX):] if value.startswith(PREFIX) else value
    if not NAME.match(value):
        raise ImportProblem("the name must start with a letter: letters, digits and _, at most 30")
    return PREFIX + value


def record(parsed: dict[str, Any], name: str, chosen: list[str], label: str = "", source: str = "") -> dict[str, Any]:
    """The kept record of the chosen operations (ImportProblem when none or too many are chosen)."""
    wanted = list(dict.fromkeys(str(item) for item in chosen))
    if not wanted:
        raise ImportProblem("choose at least one operation")
    if len(wanted) > MAX_OPERATIONS:
        raise ImportProblem(f"at most {MAX_OPERATIONS} operations in one connector")
    by_name = {item["name"]: item for item in parsed["operations"]}
    missing = [item for item in wanted if item not in by_name]
    if missing:
        raise ImportProblem(f"not in the specification: {', '.join(missing[:5])}")
    return {"name": connector_name(name), "label": clean(label or parsed["title"], 60),
            "summary": parsed["summary"] or f"the {parsed['title']} API", "source": clean(source, 300),
            "base_url": parsed["base_url"], "auth": parsed["auth"],
            "operations": [{k: v for k, v in by_name[item].items() if k != "warning"} for item in wanted]}


def spec_of(entry: dict[str, Any]) -> ConnectorSpec:
    auth = entry.get("auth") or {}
    kind = auth.get("kind") if auth.get("kind") in ("bearer", "header", "query", "basic", "none") else "none"
    operations = tuple(Operation(
        name=op["name"], summary=op["summary"], method=op["method"], path=op["path"], args=op["args"],
        required=tuple(op.get("required") or ()), query=tuple(op.get("query") or ()), body=tuple(op.get("body") or ()),
        body_arg=op.get("body_arg") or "", write=bool(op.get("write")),
        free_path=tuple(re.findall(r"\{([^}]+)\}", op["path"]))) for op in entry["operations"])
    return ConnectorSpec(
        name=entry["name"], label=entry["label"], group=GROUP, summary=entry["summary"],
        docs=entry.get("source") or "", default_url=entry.get("base_url") or "",
        auth=Auth(kind=kind, header=auth.get("header") or "Authorization", query=auth.get("query") or {},
                  optional=kind == "none"),
        operations=operations, secret_hint="the API token or key" if kind != "none" else "",
        account_hint="the user name" if kind == "basic" else "",
        notes=f"imported from an OpenAPI specification ({entry.get('source') or 'pasted'})")


def path_of(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / FILE_NAME


def records(settings: Any) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(path_of(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name: entry for name, entry in data.items() if isinstance(entry, dict) and NAME.match(name[len(PREFIX):])
            and name.startswith(PREFIX)} if isinstance(data, dict) else {}


def _write(settings: Any, data: dict[str, Any]) -> None:
    path = path_of(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False))
    os.replace(temporary, path)


def load(settings: Any) -> int:
    """The imported connectors into the catalogue (at start, before the saved connector settings are read)."""
    from engine.integrations.connectors import catalog

    count = 0
    for name, entry in records(settings).items():
        try:
            catalog.IMPORTED[name] = spec_of(entry)
            count += 1
        except (KeyError, TypeError, ValueError):
            continue                                       # a damaged entry never stops the others
    return count


def keep(settings: Any, entry: dict[str, Any]) -> ConnectorSpec:
    """Saves a record (replacing one of the same name) and puts its connector in the catalogue."""
    from engine.integrations.connectors import catalog

    if entry["name"] in catalog.CATALOG:
        raise ImportProblem("this name is taken by a catalogue connector")
    spec = spec_of(entry)
    data = records(settings)
    data[entry["name"]] = entry
    _write(settings, data)
    catalog.IMPORTED[entry["name"]] = spec
    return spec


def forget(settings: Any, name: str) -> bool:
    """Removes an imported connector's record and its catalogue entry (its settings and secret: the caller)."""
    from engine.integrations.connectors import catalog

    data = records(settings)
    if name not in data:
        return False
    del data[name]
    _write(settings, data)
    catalog.IMPORTED.pop(name, None)
    return True


__all__ = ["FILE_NAME", "GROUP", "ImportProblem", "MAX_OPERATIONS", "connector_name", "fetch", "forget", "keep",
           "load", "load_text", "parse", "record", "records", "spec_of"]
