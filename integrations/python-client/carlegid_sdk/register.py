"""
`carlegid-sdk tool register <dir>`: an own tool (a folder made by `carlegid-sdk tool new`, or any folder with a
carlegid-tool.json) registered in CarlEgid through the engine's existing MCP routes; nothing new in the engine.

  stdio (the default)  the server joins the code folder's `.mcp.json` (Claude Code's format, read by
                       engine/integrations/mcp_project.py) with absolute paths, then the owner's approval of that
                       list is recorded (GET /api/mcp/project, POST /api/mcp/project/consent with the file's digest:
                       the same consent the chat's dialog asks). Its tools are offered in the chats of that folder,
                       started on demand, every call asks; any later change of the file asks the approval again.
  --url URL            an MCP server over HTTP the owner keeps running: a connector of the "remote" catalog entry
                       (POST /api/mcp/servers, template "remote", permission "ask"), offered in every chat.

Both routes are owner only (this computer's engine needs no token; another one CARLEGID_TOKEN). The approval covers
the whole `.mcp.json`: every server it lists is shown first and, without `yes`, `confirm` must say yes.
A TypeScript tool must be built first: the build command (it installs packages) is named, never run.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from carlegid_sdk.scaffold import MANIFEST, SDK_FOLDER, check_name

PROJECT_FILE = ".mcp.json"
SCRIPT_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".jar", ".rb", ".lua", ".pl", ".php", ".R", ".jl")


class RegisterError(Exception):
    pass


@dataclass
class Registration:
    name: str
    how: str                                   # "project" | "connector"
    status: str = ""                           # project: approved | pending | denied; connector: the server's
    file: str = ""
    servers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        where = f"in {self.file}" if self.how == "project" else "as a CarlEgid connector"
        lines = [f"{self.name}: registered {where} ({self.status or 'done'})", *self.notes]
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The manifest and the .mcp.json entry (no I/O with the engine: tested on their own)
# --------------------------------------------------------------------------- #

def load_manifest(folder: Path) -> dict:
    path = folder / MANIFEST
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RegisterError(f"{path} not found: make the tool with `carlegid-sdk tool new`, or write it") from exc
    except ValueError as exc:
        raise RegisterError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or not data.get("command"):
        raise RegisterError(f"{path}: a \"command\" is needed")
    return data


def _resolved(folder: Path, arg: str) -> str:
    """A relative argument naming a file of the tool (it exists, or it is a script still to be built) made absolute."""
    if arg.startswith("-") or "://" in arg or os.path.isabs(arg):
        return arg
    return str(folder / arg) if (folder / arg).exists() or arg.endswith(SCRIPT_SUFFIXES) else arg


def server_entry(folder: Path, manifest: dict, python: str | None = None) -> dict:
    """The `.mcp.json` entry: the command and the arguments that are files of the tool made absolute (the server
    runs in the project's folder); a Python tool gets this interpreter and the SDK's folder on PYTHONPATH."""
    command, language = str(manifest["command"]), str(manifest.get("language") or "")
    entry: dict[str, Any] = {"command": command, "args": [_resolved(folder, str(arg)) for arg in manifest.get("args") or []]}
    env = {str(k): str(v) for k, v in (manifest.get("env") or {}).items()}
    if language == "python" and command in ("python", "python3"):
        entry["command"] = python or sys.executable
        env.setdefault("PYTHONPATH", SDK_FOLDER)
    if env:
        entry["env"] = env
    return entry


def check_built(folder: Path, manifest: dict, entry: dict) -> None:
    missing = [arg for arg in entry["args"] if arg.startswith(str(folder) + os.sep) and not os.path.exists(arg)]
    if missing:
        build = manifest.get("build") or "the build"
        raise RegisterError(f"{missing[0]} does not exist yet: build the tool first (your choice, it may download "
                            f"packages): cd {folder} && {build}")


def merged_project_file(project: Path, name: str, entry: dict, replace: bool = False) -> tuple[dict, bool]:
    """(the project's `.mcp.json` with the entry, whether it changed); a different entry of that name only with
    `replace`; a file that is not a JSON object is never overwritten."""
    path = project / PROJECT_FILE
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RegisterError(f"{path} is not valid JSON ({exc}): fix it first, nothing written") from exc
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
            raise RegisterError(f"{path}: not an object with \"mcpServers\": nothing written")
    servers = dict(data.get("mcpServers") or {})
    if servers.get(name) == entry:
        return data, False
    if name in servers and not replace:
        raise RegisterError(f"{path} already has a server {name!r} (a different one): use --replace or --name")
    servers[name] = entry
    return {**data, "mcpServers": servers}, True


# --------------------------------------------------------------------------- #
# Through the engine
# --------------------------------------------------------------------------- #

def _quoted(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def register_project(transport: Any, folder: Path, project: Path, *, name: str | None = None, yes: bool = False,
                     replace: bool = False, confirm: Callable[[str], bool] | None = None,
                     python: str | None = None) -> Registration:
    manifest = load_manifest(folder)
    name = check_name(name or str(manifest.get("name") or folder.name))
    if not project.is_dir():
        raise RegisterError(f"{project}: not a folder")
    entry = server_entry(folder, manifest, python)
    check_built(folder, manifest, entry)
    data, changed = merged_project_file(project, name, entry, replace)
    path = project / PROJECT_FILE
    if changed:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    state = transport.request("GET", f"/api/mcp/project?folder={_quoted(str(project))}") or {}
    result = Registration(name, "project", str(state.get("status") or ""), str(path),
                          [str(s.get("summary") or s.get("name")) for s in state.get("servers") or []])
    if state.get("problems"):
        result.notes += [f"left out of {path}: {problem}" for problem in state["problems"]]
    if result.status == "approved":
        result.notes.append("the list was already approved: nothing to approve")
        return result
    question = (f"Approve the MCP servers of {path} for CarlEgid (each call of their tools still asks)?\n"
                + "\n".join(f"  - {line}" for line in result.servers))
    if not yes and not (confirm and confirm(question)):
        result.notes.append(f"not approved now: the next chat turn in {project} asks the owner")
        return result
    state = transport.request("POST", "/api/mcp/project/consent",
                              {"folder": str(project), "digest": state.get("digest") or "", "approved": True}) or {}
    result.status = str(state.get("status") or "")
    return result


def register_url(transport: Any, folder: Path | None, url: str, *, name: str | None = None) -> Registration:
    if not url.startswith(("http://", "https://")):
        raise RegisterError("--url must start with http:// or https://")
    manifest = load_manifest(folder) if folder is not None and (folder / MANIFEST).exists() else {}
    name = check_name(name or str(manifest.get("name") or (folder.name if folder else "")))
    servers = transport.request("POST", "/api/mcp/servers", {"name": name, "template": "remote",
                                                            "values": {"url": url}, "permission": "ask"}) or []
    found = next((s for s in servers if isinstance(s, dict) and s.get("name") == name), {})
    result = Registration(name, "connector", str(found.get("status") or ""))
    if found.get("error"):
        result.notes.append(f"the engine says: {found['error']} (is the server running at {url}?)")
    return result
