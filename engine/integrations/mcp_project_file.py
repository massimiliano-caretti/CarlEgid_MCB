"""
MCP server lists in Claude Code's format: a project's `.mcp.json`, the user's `~/.claude.json` and Cursor's
`~/.cursor/mcp.json`, read into CarlEgid connector configurations (engine/integrations/mcp_bridge.py).

    {"mcpServers": {
        "files":  {"command": "npx", "args": ["-y", "server-files", "."], "env": {"TOKEN": "${FILES_TOKEN}"}},
        "remote": {"type": "http", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ${KEY}"}},
        "legacy": {"type": "sse", "url": "http://localhost:9000/sse"}}}

  stdio   "type": "stdio" or no type with a "command": command (text), args (list of texts), env ({name: text})
  http    "type": "http" / "streamable-http", or no type with a "url" (Cursor's form): url (http / https), headers
  sse     "type": "sse": the legacy HTTP+SSE transport
A malformed entry is left out and named in `problems`; the rest of the file is still read. Nothing here starts a
server or reads the environment: `${VAR}` and `${VAR:-default}` stay as written in the configurations, and
expand_config() replaces them only when the caller decided the server may start (an approved project list, an
imported connector the owner enabled).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

PROJECT_FILE = ".mcp.json"
MAX_FILE_BYTES = 256 * 1024
MAX_SERVERS = 32
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
HTTP_TYPES = {"http": "streamable-http", "streamable-http": "streamable-http", "streamable_http": "streamable-http",
              "sse": "sse"}


@dataclass
class ServerList:
    """The servers of one file: CarlEgid configurations by the file's own names, what was left out and why."""

    path: Path
    servers: dict[str, dict[str, Any]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    digest: str = ""                      # sha256 of the file's bytes ("" = no file)

    @property
    def exists(self) -> bool:
        return bool(self.digest)


# --------------------------------------------------------------------------- #
# One entry
# --------------------------------------------------------------------------- #

def _texts(value: Any) -> list[str] | None:
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(item, (str, int, float)) for item in value):
        return [str(item) for item in value]
    return None


def _mapping(value: Any) -> dict[str, str] | None:
    if value is None:
        return {}
    if isinstance(value, dict) and all(isinstance(item, (str, int, float, bool)) for item in value.values()):
        return {str(key): str(item) for key, item in value.items()}
    return None


def server_config(name: str, entry: Any) -> tuple[dict[str, Any] | None, str]:
    """(CarlEgid configuration, "") of one Claude Code entry, or (None, why it is left out)."""
    if not isinstance(entry, dict):
        return None, msg("{name}: not an object", name=name)
    kind = str(entry.get("type") or "").strip().lower()
    if kind == "stdio" or (kind == "" and entry.get("command") is not None and not entry.get("url")):
        command, args, env = entry.get("command"), _texts(entry.get("args")), _mapping(entry.get("env"))
        if not isinstance(command, str) or not command.strip():
            return None, msg("{name}: \"command\" is not a text", name=name)
        if args is None or env is None:
            return None, msg("{name}: \"args\" must be a list of texts and \"env\" an object of texts", name=name)
        return {"command": command.strip(), "args": args, "env": env}, ""
    if kind == "" or kind in HTTP_TYPES:
        url, headers = entry.get("url"), _mapping(entry.get("headers"))
        if not isinstance(url, str) or not re.match(r"^https?://", url.strip(), re.IGNORECASE):
            return None, msg("{name}: no \"command\" and no http(s) \"url\"", name=name)
        if headers is None:
            return None, msg("{name}: \"headers\" must be an object of texts", name=name)
        return {"url": url.strip(), "transport": HTTP_TYPES.get(kind, "streamable-http"), "headers": headers}, ""
    return None, msg("{name}: the server type \"{kind}\" is not supported", name=name, kind=kind)


def servers_of(block: Any, problems: list[str]) -> dict[str, dict[str, Any]]:
    """The valid configurations of an "mcpServers" object (problems appended for the rest)."""
    if block is None:
        return {}
    if not isinstance(block, dict):
        problems.append(msg("\"mcpServers\" is not an object: no server read"))
        return {}
    servers: dict[str, dict[str, Any]] = {}
    for name, entry in list(block.items())[:MAX_SERVERS]:
        config, problem = server_config(str(name), entry)
        if config is None:
            problems.append(problem)
        else:
            servers[str(name)] = config
    if len(block) > MAX_SERVERS:
        problems.append(msg("Only the first {count} servers are read", count=MAX_SERVERS))
    return servers


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def read_json_file(path: Path, problems: list[str], max_bytes: int = MAX_FILE_BYTES) -> tuple[Any, str]:
    """(parsed JSON, sha256 of the bytes) of a small regular file; (None, "") when absent, a problem when unreadable."""
    try:
        if not path.is_file():
            return None, ""
        if path.is_symlink() or path.stat().st_size > max_bytes:
            problems.append(msg("{file}: a link or larger than {size} KB, not read", file=path.name,
                                size=max_bytes // 1024))
            return None, ""
        raw = path.read_bytes()
    except OSError as exc:
        problems.append(msg("{file} could not be read: {error}", file=path.name, error=exc.strerror or exc))
        return None, ""
    digest = hashlib.sha256(raw).hexdigest()
    try:
        return json.loads(raw.decode("utf-8", errors="replace")), digest
    except ValueError:
        problems.append(msg("{file} is not valid JSON: ignored", file=path.name))
        return None, digest


def read_server_file(path: Path, max_bytes: int = MAX_FILE_BYTES) -> ServerList:
    """The servers of a file whose top level holds "mcpServers" (.mcp.json, ~/.cursor/mcp.json, ~/.claude.json)."""
    found = ServerList(Path(path))
    data, found.digest = read_json_file(found.path, found.problems, max_bytes)
    if data is None:
        return found
    if not isinstance(data, dict):
        found.problems.append(msg("{file}: the top level is not an object", file=found.path.name))
        return found
    found.servers = servers_of(data.get("mcpServers"), found.problems)
    return found


def read_project_servers(root: Path | str) -> ServerList:
    """<root>/.mcp.json (an empty list without the file)."""
    return read_server_file(Path(os.path.realpath(root)) / PROJECT_FILE)


# --------------------------------------------------------------------------- #
# ${VAR} expansion (only for servers allowed to start)
# --------------------------------------------------------------------------- #

def variables_of(config: dict[str, Any]) -> list[str]:
    """The names of the environment variables a configuration reads, in order, once each."""
    names: list[str] = []
    for text in _strings(config):
        for match in VARIABLE.finditer(text):
            if match.group(1) not in names:
                names.append(match.group(1))
    return names


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def expand_config(config: dict[str, Any], environ: dict[str, str] | None = None,
                  missing: list[str] | None = None) -> dict[str, Any]:
    """
    A copy of the configuration with ${VAR} / ${VAR:-default} replaced from the engine's environment in command,
    args, env, url and headers; an unset variable without a default becomes "" (its name appended to `missing`).
    """
    source = os.environ if environ is None else environ

    def replace(match: re.Match) -> str:
        value = source.get(match.group(1))
        if value is None or (value == "" and match.group(2) is not None):
            if match.group(2) is None and missing is not None and match.group(1) not in missing:
                missing.append(match.group(1))
            return match.group(2) or ""
        return value

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return VARIABLE.sub(replace, value)
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        return value

    expanded = dict(config)
    for key in ("command", "args", "env", "url", "headers"):
        if key in expanded:
            expanded[key] = walk(expanded[key])
    return expanded


def describe_server(name: str, config: dict[str, Any]) -> str:
    """One line for a dialog or a preview: what runs or where it connects, and the variables it reads (never values)."""
    if config.get("url"):
        where = f"{config['url']} ({config.get('transport') or 'streamable-http'})"
    else:
        where = " ".join([str(config.get("command") or ""), *[str(arg) for arg in config.get("args") or []]])
    variables = variables_of(config)
    reads = msg(" - reads {variables}", variables=", ".join(variables)) if variables else ""
    keys = sorted({*(config.get("env") or {}), *(config.get("headers") or {})})
    sets = msg(" - sets {names}", names=", ".join(keys)) if keys else ""
    return f"{name}: {where}{reads}{sets}"
