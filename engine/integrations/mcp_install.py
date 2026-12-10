"""
MCP-W: adding a server found in the MCP registry (engine/integrations/mcp_registry.py) on the owner's request, into
the local MCP_W folder (mcp_web.install_dir, default <data_dir>/MCP_W; the owner, 2026-10-24).

  plan(candidate, how, settings) -> Plan       what would be added, how, where and how much it downloads; nothing
                                               is changed (the permission dialog shows it)
  apply(plan, settings) -> dict                does it and returns the connector's configuration:
      remote   nothing downloaded: the connector is its https address (streamable HTTP or SSE, mcp_http.py)
      npm      `npm install --prefix MCP_W/<name> --ignore-scripts --no-audit --no-fund <id>@<version>`: never global,
               no install script runs; the command is `node <the package's bin>` inside that folder
      pypi     its own virtual environment MCP_W/<name>/venv (python -m venv, then pip install <id>==<version>); the
               command is the package's console script inside it
      oci      refused (CarlEgid never pulls container images)
The size shown before is the registry's own figure (npm dist.unpackedSize, PyPI wheel size: the package itself,
its dependencies come on top); after the install the folder is measured and written in MCP_W/<name>/carlegid.json
(name, version, how, size, date). A server that requires a secret (an API key header or variable) is not added
from a chat: secrets never go through the model; Settings > Connectors adds it with the key typed there.
Every added connector starts with "ask before every use" and on demand (started at its first call, stopped when idle).
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.platform import spawn

INSTALL_TIMEOUT_S = 600.0
NAME = re.compile(r"[^a-z0-9_-]+")


@dataclass
class Plan:
    server: str                      # the registry name (io.github.owner/name)
    name: str                        # the connector name in CarlEgid
    how: str                         # remote | npm | pypi
    version: str = ""
    url: str = ""
    transport: str = "streamable-http"
    identifier: str = ""
    folder: str = ""
    size_bytes: int | None = None    # the registry's figure (None = unknown)
    description: str = ""
    problem: str = ""                # why it cannot be added from here ("" = it can)
    notes: list[str] = field(default_factory=list)
    secrets: list[str] = field(default_factory=list)    # header / variable names the owner must type (Settings)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def connector_name(server: str) -> str:
    """io.github.owner/weather-server -> weather-server (a valid connector name, at most 31 characters)."""
    tail = str(server or "").rsplit("/", 1)[-1].lower()
    name = NAME.sub("-", tail).strip("-_")[:31] or "mcp-server"
    return name if name[0].isalpha() else f"m-{name}"[:31]


def plan(candidate: Any, how: str = "", settings: Any = None, secrets_typed: bool = False) -> Plan:
    """
    The way to add a candidate: `how` = remote | npm | pypi (default: a free remote, else a free package).
    secrets_typed: the owner types the required keys in Settings (Plan.secrets lists them); from a chat they are a
    problem (secrets never go through the model).
    """
    from engine.integrations.mcp_web import install_dir

    name = connector_name(candidate.name)
    base = Plan(server=candidate.name, name=name, how=how or "", version=candidate.version,
                description=candidate.description)
    remotes = [r for r in candidate.remotes if r["type"] in ("streamable-http", "sse")]
    packages = [p for p in candidate.packages if p["type"] in ("npm", "pypi") and p["transport"] == "stdio"]
    free_remote = next((r for r in remotes if not any(h["required"] for h in r["headers"])), None)
    free_package = next((p for p in packages if not any(v["required"] and v["secret"] for v in p["env"])), None)
    choice = how or ("remote" if free_remote else (free_package["type"] if free_package else
                     ("remote" if remotes else (packages[0]["type"] if packages else ""))))
    base.how = choice
    if choice == "remote":
        remote = free_remote or (remotes[0] if remotes else None)
        if remote is None:
            base.problem = msg("This server has no remote address: install its package instead.")
            return base
        base.url, base.transport = remote["url"], remote["type"]
        base.secrets = [h["name"] for h in remote["headers"] if h["required"]]
        if base.secrets and not secrets_typed:
            base.problem = msg("It needs {names}: add it in Settings > Connectors with your key (secrets never go "
                               "through the chat).", names=", ".join(h["name"] for h in remote["headers"] if h["required"]))
        return base
    package = next((p for p in packages if p["type"] == choice), None) if choice in ("npm", "pypi") else None
    if package is None:
        if any(p["type"] == "oci" for p in candidate.packages):
            base.problem = msg("Only a container image is published: CarlEgid does not pull container images.")
        else:
            base.problem = msg("No remote address and no npm or PyPI package CarlEgid can install.")
        return base
    base.identifier, base.version = package["identifier"], package["version"] or candidate.version
    base.folder = str(install_dir(settings) / name) if settings is not None else ""
    secrets = [v["name"] for v in package["env"] if v["required"] and v["secret"]]
    base.secrets = secrets
    if secrets and not secrets_typed:
        base.problem = msg("It needs {names}: add it in Settings > Connectors with your key (secrets never go "
                           "through the chat).", names=", ".join(secrets))
    needed = "npm" if choice == "npm" else None
    if needed and not shutil.which(needed):
        base.problem = msg("npm is not installed on this computer: CarlEgid cannot install this package.")
    base.notes = [f"{v['name']}={v['default']}" for v in package["env"] if v["required"] and not v["secret"] and v["default"]]
    return base


async def size_of(plan_: Plan, settings: Any) -> int | None:
    """The registry's own size of the package (npm unpackedSize, PyPI wheel); None when unknown."""
    from engine.core.platform.http_client import make_client

    try:
        async with make_client("online", timeout=15, follow_redirects=True) as client:
            if plan_.how == "npm":
                data = (await client.get(f"https://registry.npmjs.org/{plan_.identifier}/{plan_.version or 'latest'}")).json()
                return int((data.get("dist") or {}).get("unpackedSize") or 0) or None
            if plan_.how == "pypi":
                path = f"{plan_.identifier}/{plan_.version}/json" if plan_.version else f"{plan_.identifier}/json"
                data = (await client.get(f"https://pypi.org/pypi/{path}")).json()
                wheels = [u for u in data.get("urls") or [] if u.get("packagetype") == "bdist_wheel"] or data.get("urls") or []
                return int(wheels[0].get("size") or 0) or None if wheels else None
    except Exception:
        return None
    return None


async def _run(arguments: list[str], cwd: Path) -> tuple[int, str]:
    from engine.core.platform.processes import communicate

    process = await spawn.start(*arguments, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL,
                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await communicate(process, timeout=INSTALL_TIMEOUT_S)
    return process.returncode or 0, (out or b"").decode("utf-8", "replace")[-2000:]


def folder_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file() and not item.is_symlink())


def _npm_command(folder: Path, identifier: str) -> list[str]:
    manifest = json.loads((folder / "node_modules" / identifier / "package.json").read_text(encoding="utf-8"))
    binaries = manifest.get("bin")
    if isinstance(binaries, str):
        target = binaries
    elif isinstance(binaries, dict) and binaries:
        short = identifier.rsplit("/", 1)[-1]
        target = binaries.get(short) or next(iter(binaries.values()))
    else:
        target = manifest.get("main") or "index.js"
    node = shutil.which("node") or "node"
    return [node, str((folder / "node_modules" / identifier / target).resolve())]


async def _pypi_command(folder: Path, identifier: str) -> list[str]:
    python = folder / "venv" / ("Scripts" if sys.platform == "win32" else "bin") / "python"
    code, out = await _run([str(python), "-c", "import importlib.metadata as m, sys; "
                            "print('\\n'.join(e.name for e in m.distribution(sys.argv[1]).entry_points "
                            "if e.group == 'console_scripts'))", identifier], folder)
    scripts = [line.strip() for line in out.splitlines() if line.strip()] if code == 0 else []
    if not scripts:
        return [str(python), "-m", identifier.replace("-", "_")]
    short = identifier.lower().replace("_", "-")
    script = next((s for s in scripts if s.lower() == short), scripts[0])
    return [str(python.parent / script)]


async def apply(plan_: Plan, settings: Any, values: dict[str, str] | None = None) -> dict[str, Any]:
    """
    Adds it (module docstring): the connector configuration (start on demand, ask before every use). values: the
    keys the owner typed in Settings for plan_.secrets (headers of a remote, variables of a package).
    """
    if plan_.problem:
        raise ValueError(plan_.problem)
    values = {str(k): str(v).strip() for k, v in (values or {}).items() if str(v).strip()}
    missing = [name for name in plan_.secrets if name not in values]
    if missing:
        raise ValueError(msg("Missing value: {fields}", fields=", ".join(missing)))
    config: dict[str, Any] = {"enabled": True, "permission": "ask", "start": "on_demand", "source": "mcp_registry",
                              "registry_name": plan_.server, "version": plan_.version}
    if plan_.how == "remote":
        config.update(url=plan_.url, transport=plan_.transport)
        if plan_.secrets:
            config["headers"] = {name: values[name] for name in plan_.secrets}
        return config
    folder = Path(plan_.folder)
    folder.mkdir(parents=True, exist_ok=True)
    if plan_.how == "npm":
        npm = shutil.which("npm") or "npm"
        code, out = await _run([npm, "install", "--prefix", str(folder), "--ignore-scripts", "--no-audit", "--no-fund",
                                f"{plan_.identifier}@{plan_.version}" if plan_.version else plan_.identifier], folder)
        if code:
            raise RuntimeError(msg("npm install failed: {output}", output=out[-600:]))
        command = _npm_command(folder, plan_.identifier)
    else:
        code, out = await _run([sys.executable, "-m", "venv", str(folder / "venv")], folder)
        pip = folder / "venv" / ("Scripts" if sys.platform == "win32" else "bin") / "pip"
        spec = f"{plan_.identifier}=={plan_.version}" if plan_.version else plan_.identifier
        if not code:
            code, out = await _run([str(pip), "install", "--disable-pip-version-check", spec], folder)
        if code:
            raise RuntimeError(msg("pip install failed: {output}", output=out[-600:]))
        command = await _pypi_command(folder, plan_.identifier)
    config.update(command=command[0], args=command[1:], cwd=str(folder), sandbox=True)   # mcp_sandbox.py
    env = {note.split("=", 1)[0]: note.split("=", 1)[1] for note in plan_.notes if "=" in note}
    env.update({name: values[name] for name in plan_.secrets})
    if env:
        config["env"] = env
    size = folder_size(folder)
    (folder / "carlegid.json").write_text(json.dumps({
        "server": plan_.server, "connector": plan_.name, "version": plan_.version, "how": plan_.how,
        "identifier": plan_.identifier, "size_bytes": size, "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
        indent=2), encoding="utf-8")
    config["size_bytes"] = size
    return config


__all__ = ["Plan", "apply", "connector_name", "folder_size", "plan", "size_of"]
