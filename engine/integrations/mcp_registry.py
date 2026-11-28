"""
MCP-W: finding MCP servers in the official MCP registry (registry.modelcontextprotocol.io, the registry of the
protocol's maintainers; API v0.1, preview: its shape is read defensively, a field it lacks is simply absent).

  search(settings, query, limit) -> [Candidate]   the latest active version of the servers matching the query
  get(settings, name) -> Candidate | None         one server, its latest version

A Candidate says how it can be reached and what it needs, so the owner can choose before anything is added:
  remotes    [{type: streamable-http | sse, url, headers: [{name, required, secret, description}]}]
  packages   [{type: npm | pypi | oci | ..., identifier, version, runtime, transport, env: [...], args: [...]}]
  free       usable without any secret: a remote that requires no header, or a package that requires no secret
             variable (a free account may still raise its limits)
  priced     its description mentions a price per use ("$0.01/query"): no key needed does not mean free of charge
  needs      the secrets it requires (header and variable names)
Results are cached CACHE_S per (registry, query, limit): a model that searches twice costs one request. Every
request is an MCP-W use (net_activity kind "mcp", the light of the MCP-W chip) and goes through the engine's
"online" HTTP client policy (engine/core/platform/http_client.py).
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import quote

CACHE_S = 600.0
# Multilingual registry-text data (descriptions are mostly English): a price per use
PRICE = re.compile(r"[$€£]\s?\d|\d\s?(?:usd|eur)\b|per (?:query|request|call)\b|/(?:query|request|call)\b|"
                   r"\bpricing\b|\bpaid\b|\bcredits?\b|\bsubscription\b", re.IGNORECASE)
MAX_LIMIT = 20
_cache: dict[tuple, tuple[float, list]] = {}


@dataclass
class Candidate:
    name: str
    title: str = ""
    description: str = ""
    version: str = ""
    website: str = ""
    repository: str = ""
    published: str = ""
    remotes: list[dict] = field(default_factory=list)
    packages: list[dict] = field(default_factory=list)
    free: bool = False
    needs: list[str] = field(default_factory=list)
    priced: bool = False             # its description mentions a price ("$0.01/query"): no key does not mean free

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _inputs(items: Any) -> list[dict]:
    found = []
    for item in items or []:
        if isinstance(item, dict) and item.get("name"):
            found.append({"name": str(item["name"]), "required": bool(item.get("isRequired")),
                          "secret": bool(item.get("isSecret")), "description": str(item.get("description") or "")[:200],
                          "default": str(item.get("default") or "")[:200] if not item.get("isSecret") else ""})
    return found


def candidate(entry: dict) -> Candidate | None:
    """A registry entry ({server, _meta}) as a Candidate (None when it is not usable: no name, or not active)."""
    server = entry.get("server") if isinstance(entry.get("server"), dict) else entry
    if not isinstance(server, dict) or not server.get("name"):
        return None
    meta = ((entry.get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {})
    if meta and str(meta.get("status") or "active") != "active":
        return None
    remotes = [{"type": str(r.get("type") or "streamable-http"), "url": str(r.get("url") or ""),
                "headers": _inputs(r.get("headers"))}
               for r in server.get("remotes") or [] if isinstance(r, dict) and str(r.get("url") or "").startswith("https://")]
    packages = [{"type": str(p.get("registryType") or ""), "identifier": str(p.get("identifier") or ""),
                 "version": str(p.get("version") or ""), "runtime": str(p.get("runtimeHint") or ""),
                 "transport": str((p.get("transport") or {}).get("type") or "stdio"),
                 "env": _inputs(p.get("environmentVariables")),
                 "args": [str(a.get("value") or "") for a in p.get("packageArguments") or [] if isinstance(a, dict)
                          and a.get("type") == "positional" and a.get("value")]}
                for p in server.get("packages") or [] if isinstance(p, dict) and p.get("identifier")]
    remote_needs = [[h["name"] for h in r["headers"] if h["required"]] for r in remotes]
    package_needs = [[v["name"] for v in p["env"] if v["required"] and v["secret"]] for p in packages]
    free = any(not needs for needs in remote_needs + package_needs)
    needs = sorted({name for group in remote_needs + package_needs for name in group}) if not free else []
    return Candidate(name=str(server["name"]), title=str(server.get("title") or ""),
                     description=" ".join(str(server.get("description") or "").split())[:400],
                     version=str(server.get("version") or ""), website=str(server.get("websiteUrl") or ""),
                     repository=str((server.get("repository") or {}).get("url") or ""),
                     published=str(meta.get("publishedAt") or "")[:10], remotes=remotes, packages=packages,
                     free=free, needs=needs, priced=bool(PRICE.search(str(server.get("description") or ""))))


async def _get(settings: Any, path: str) -> dict:
    from engine.core.platform import net_activity
    from engine.core.platform.http_client import make_client
    from engine.integrations.mcp_web import options

    section = options(settings)
    base = str(section.get("registry_url") or "").rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("the MCP registry address must start with https://")
    with net_activity.using("MCP registry", kind="mcp"):
        async with make_client("online", timeout=float(section.get("timeout_s") or 20), follow_redirects=True) as client:
            response = await client.get(f"{base}{path}", headers={"Accept": "application/json"})
            response.raise_for_status()
            return response.json()


async def search(settings: Any, query: str, limit: int = 8) -> list[Candidate]:
    from engine.integrations.mcp_web import options

    query = " ".join(str(query or "").split())[:100]
    limit = max(1, min(int(limit or 8), MAX_LIMIT))
    key = (str(options(settings).get("registry_url")), query.lower(), limit)
    cached = _cache.get(key)
    if cached is not None and time.monotonic() - cached[0] < CACHE_S:
        return list(cached[1])
    data = await _get(settings, f"/v0.1/servers?search={quote(query)}&version=latest&limit={limit * 2}")
    found, seen = [], set()
    for entry in data.get("servers") or []:
        item = candidate(entry) if isinstance(entry, dict) else None
        if item is not None and item.name not in seen and (item.remotes or item.packages):
            seen.add(item.name)
            found.append(item)
    found = found[:limit]
    _cache[key] = (time.monotonic(), found)
    return list(found)


async def get(settings: Any, name: str) -> Candidate | None:
    data = await _get(settings, f"/v0.1/servers/{quote(str(name), safe='')}/versions/latest")
    return candidate(data) if isinstance(data, dict) else None


def forget() -> None:
    """Tests: no cached search."""
    _cache.clear()


__all__ = ["CACHE_S", "Candidate", "candidate", "forget", "get", "search"]
