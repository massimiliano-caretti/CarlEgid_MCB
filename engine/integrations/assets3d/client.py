"""
The HTTP side of the 3D asset search (find_3d_asset): read-only GETs to the catalogues' public APIs, with the outbound
policy of the web tools (engine/tools/web/web.py network_limits: a network user's turn reaches public sites only), a
polite rate per catalogue, bounded answers, and a short cache so the same search asks nobody twice.

    search(context, settings, query, kind, animated, realistic, cc0_only, limit) -> (candidates, notes)
    candidate(id) -> dict | None      a candidate a recent search returned (fetch_3d_asset downloads only those)
    get_json(context, service, url, params, headers) -> Any

Poly Haven asks API users to identify themselves (a User-Agent); nothing about the person is ever sent. Sketchfab's
search needs no token; its downloads do (fetch.py).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from typing import Any

import httpx

from engine.integrations.assets3d import catalogues

USER_AGENT = "carlegid-asset-search"
MAX_JSON = 24 * 1024 * 1024               # Poly Haven's whole texture list is about 3 MB
RATES = {"polyhaven": 2.0, "ambientcg": 1.0, "sketchfab": 1.0}       # requests per second, at most
LISTING_S = 3600.0                         # a catalogue's full list (Poly Haven) is kept an hour
REMEMBERED_S = 2 * 3600.0                  # a candidate shown may be fetched for two hours
MAX_REMEMBERED = 500
TIMEOUT_S = 30.0
# Tests replace the transport (no real network in tests)
TRANSPORT: httpx.AsyncBaseTransport | None = None

_cache: dict[tuple, tuple[float, Any]] = {}
_seen: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_limiter = None


class CatalogueError(Exception):
    """A catalogue that could not answer (network, status, an unreadable answer): the others still do."""


def _rate_limiter():
    global _limiter
    if _limiter is None:
        from engine.integrations.science_databases.client import RateLimiter

        _limiter = RateLimiter()
    return _limiter


def reset() -> None:
    """Forgets the cache, the candidates and the rate slots (tests)."""
    _cache.clear()
    _seen.clear()
    if _limiter is not None:
        _limiter.reset()


async def get_json(context: Any, service: str, url: str, params: dict | None = None,
                   headers: dict | None = None) -> Any:
    """One GET of a JSON answer (at most MAX_JSON bytes); CatalogueError when it fails."""
    from engine.core.platform.bounded_download import read_truncated
    from engine.core.platform.http_client import make_client
    from engine.tools.web.web import network_limits

    await _rate_limiter().wait(service, RATES.get(service, 1.0))
    options: dict[str, Any] = {"headers": {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})},
                               "follow_redirects": True, **network_limits(context)}
    if TRANSPORT is not None:
        options["transport"] = TRANSPORT
    try:
        async with make_client("online", timeout=httpx.Timeout(TIMEOUT_S, connect=15), **options) as client:
            async with client.stream("GET", url, params=params) as response:
                body, cut = await read_truncated(response, MAX_JSON)
                if response.status_code >= 400:
                    raise CatalogueError(f"{service} answered HTTP {response.status_code}")
                if cut:
                    raise CatalogueError(f"{service}'s answer is larger than {MAX_JSON // 2 ** 20} MB")
    except PermissionError as exc:                       # the public-only hooks of a network user's turn
        raise CatalogueError(str(exc)) from exc
    except httpx.HTTPError as exc:
        raise CatalogueError(f"{service} did not answer ({type(exc).__name__})") from exc
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CatalogueError(f"{service}'s answer is not JSON") from exc


async def _cached(key: tuple, seconds: float, fetch) -> Any:
    now = time.monotonic()
    found = _cache.get(key)
    if found and found[0] > now:
        return found[1]
    value = await fetch()
    _cache[key] = (now + seconds, value)
    return value


def remember(found: list[dict]) -> None:
    """The candidates shown, for fetch_3d_asset (two hours, the newest MAX_REMEMBERED)."""
    until = time.monotonic() + REMEMBERED_S
    for item in found:
        _seen[item["id"]] = (until, item)
        _seen.move_to_end(item["id"])
    while len(_seen) > MAX_REMEMBERED:
        _seen.popitem(last=False)


def candidate(asset_id: str) -> dict | None:
    """A candidate a recent search returned (None: never shown, or shown too long ago)."""
    found = _seen.get(str(asset_id or ""))
    if not found or found[0] < time.monotonic():
        return None
    return found[1]


async def _polyhaven(context: Any, kind: str, cache_s: float) -> list[dict]:
    kind_type = catalogues.POLYHAVEN_TYPES[kind]
    listing = await _cached(("polyhaven", kind_type), max(cache_s, LISTING_S), lambda: get_json(
        context, "polyhaven", "https://api.polyhaven.com/assets", {"t": kind_type}))
    return catalogues.polyhaven(listing if isinstance(listing, dict) else {}, kind)


async def _ambientcg(context: Any, kind: str, query: str, cache_s: float) -> list[dict]:
    if kind not in catalogues.AMBIENTCG_TYPES:
        return []                                  # its 3D models are OBJ zips: not taken
    params = {"q": query, "type": catalogues.AMBIENTCG_TYPES[kind], "limit": 30,
              "include": "downloadData,tagData,imageData"}
    answer = await _cached(("ambientcg", kind, query), cache_s, lambda: get_json(
        context, "ambientcg", "https://ambientcg.com/api/v2/full_json", params))
    return catalogues.ambientcg(answer if isinstance(answer, dict) else {}, kind)


async def _sketchfab(context: Any, query: str, cache_s: float) -> list[dict]:
    # only the filters the search answers quickly (2026-12-17: license= and animated= timed out at the gateway);
    # the licence and the animation are filtered here
    params = {"type": "models", "q": query, "downloadable": "true", "count": 24}
    answer = await _cached(("sketchfab", query), cache_s, lambda: get_json(
        context, "sketchfab", "https://api.sketchfab.com/v3/search", params))
    return catalogues.sketchfab(answer if isinstance(answer, dict) else {})


async def search(context: Any, settings: Any, query: str, kind: str = "model", animated: bool = False,
                 realistic: bool = False, cc0_only: bool = False, limit: int = 5) -> tuple[list[dict], list[str]]:
    """
    The best candidates of every catalogue that has the kind (assets3d settings: Sketchfab only when on), ranked
    (catalogues.rank), at most `limit`; the notes say which catalogue could not answer and what was left out.
    """
    cache_s = max(0.0, float(getattr(settings, "cache_minutes", 30) or 0) * 60)
    cap = int(float(getattr(settings, "max_download_mb", 150) or 150) * 2 ** 20)
    jobs = {"Poly Haven": _polyhaven(context, kind, cache_s)}
    if kind in catalogues.AMBIENTCG_TYPES:
        jobs["ambientCG"] = _ambientcg(context, kind, query, cache_s)
    if kind == "model" and getattr(settings, "sketchfab", False):
        jobs["Sketchfab"] = _sketchfab(context, query, cache_s)
    answers = await asyncio.gather(*jobs.values(), return_exceptions=True)
    found: list[dict] = []
    notes: list[str] = []
    for name, answer in zip(jobs, answers):
        if isinstance(answer, BaseException):
            if not isinstance(answer, CatalogueError):
                raise answer
            notes.append(f"{name}: {answer}")
            continue
        found += answer
    if kind == "model" and not getattr(settings, "sketchfab", False):
        notes.append("Sketchfab (CC0 and CC BY models, many animals and rigged characters) is off: the owner can turn "
                     "it on in the settings (assets3d.sketchfab; downloads need their Sketchfab API token)")
    ranked = catalogues.rank(found, query, animated, realistic, cc0_only, cap)
    chosen = [{**item, "query": query} for item in ranked[:max(1, int(limit))]]   # the words it was found by
    remember(chosen)
    return chosen, notes
