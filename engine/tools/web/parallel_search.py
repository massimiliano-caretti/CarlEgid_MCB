"""
web_search through the free Parallel Search MCP server (MCP-W, engine/integrations/mcp_web.py; no account, no key).

Measured 2026-10-24 on 10 of the owner's kinds of queries against the ddgs engines: answered 10 vs 8 (ddgs: "No results
found" twice), median 0.66 s vs 1.69 s, p90 0.91 s vs 4.30 s (tmp bench, one persistent session). Its results carry
ranked excerpts that usually answer without a fetch; each is cut at EXCERPT_CHARS (whole results: ~12k characters, as
much as ~3k tokens a search for a small model).

  results(services, query, limit, conversation_id, model) -> [{title, url, snippet}] | None
      None = not used (MCP-W off, search "ddgs", cooling down after a failure, or this call failed): the caller uses
      the ddgs engines as before. A failure starts a cooldown (COOLDOWN_S, doubled up to COOLDOWN_MAX_S) so a server
      that is down or rate-limits the free tier costs one try, not one per search.
The session id the free tier asks for is stable per chat (a hash of the conversation id, never the id itself).
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

EXCERPT_CHARS = 600
COOLDOWN_S = 60.0
COOLDOWN_MAX_S = 600.0
_client: Any = None
_cooldown = {"until": 0.0, "length": 0.0}


def _session_id(conversation_id: str | None) -> str:
    return hashlib.sha256(f"carlegid-search:{conversation_id or 'none'}".encode()).hexdigest()[:40]


def wanted(settings: Any) -> bool:
    from engine.integrations import mcp_web

    if not mcp_web.enabled(settings):
        return False
    return str(mcp_web.options(settings).get("search") or "auto").lower() in ("auto", "parallel")


def _remote(settings: Any) -> Any:
    global _client
    from engine.integrations.mcp_web import RemoteMcp, options

    section = options(settings)
    url = str(section.get("parallel_url") or "").strip()
    if not url:
        return None
    if _client is None or _client.url != url:
        _client = RemoteMcp(url, float(section.get("timeout_s") or 20), label="Parallel Search")
    return _client


def _failed(exc: BaseException) -> None:
    length = min(COOLDOWN_MAX_S, max(COOLDOWN_S, _cooldown["length"] * 2))
    _cooldown.update(until=time.monotonic() + length, length=length)
    logger.info("Parallel Search not used for %.0f s: %s", length, exc)


def parse(result: Any, limit: int) -> list[dict]:
    """The search result as CarlEgid's uniform results (structuredContent, else the JSON text)."""
    data = getattr(result, "structured_content", None)
    if not data:
        import json

        text = " ".join(getattr(item, "text", "") for item in getattr(result, "content", None) or [])
        try:
            data = json.loads(text)
        except ValueError:
            return []
    found = []
    for item in (data.get("results") if isinstance(data, dict) else None) or []:
        url = str(item.get("url") or "")
        if not url:
            continue
        excerpt = " ".join(" ".join(str(part) for part in item.get("excerpts") or []).split())
        found.append({"title": str(item.get("title") or url), "url": url, "snippet": excerpt[:EXCERPT_CHARS]})
        if len(found) >= limit:
            break
    return found


async def results(services: SettingsView, query: str, limit: int, conversation_id: str | None, model: str = "") -> list[dict] | None:
    settings = getattr(services, "settings", None)
    if settings is None or not wanted(settings) or time.monotonic() < _cooldown["until"]:
        return None
    client = _remote(settings)
    if client is None:
        return None
    arguments = {"objective": query, "search_queries": [query], "session_id": _session_id(conversation_id)}
    if model:
        arguments["model_name"] = model
    try:
        result = await client.call("web_search", arguments)
    except Exception as exc:
        _failed(exc)
        return None
    if getattr(result, "is_error", False):
        _failed(RuntimeError(" ".join(getattr(item, "text", "") for item in result.content or [])[:200]))
        return None
    _cooldown.update(until=0.0, length=0.0)
    found = parse(result, limit)
    return found or None


def reset() -> None:
    """Tests: no session, no cooldown."""
    global _client
    if _client is not None:
        _client.close()
    _client = None
    _cooldown.update(until=0.0, length=0.0)


__all__ = ["EXCERPT_CHARS", "parse", "reset", "results", "wanted"]
