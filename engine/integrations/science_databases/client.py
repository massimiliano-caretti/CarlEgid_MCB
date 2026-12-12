"""
HTTP layer of the scientific database queries.

Every request of the science_db tool goes through Session.request():
  - the same outbound policy as fetch_webpage: httpx with redirects followed and, for a user connected from the
    network (ToolContext.restricted), the public-only hooks (every request, redirects included, only towards public
    sites); the tool's own permission policy (settings.yaml agent.permissions.science_db) and the injection guard are
    applied by the agent loop before the call, like for every tool;
  - a rate limit per service (minimum interval between two requests, shared by every chat of this engine): NCBI 3
    requests/s without an API key and 10 with one, arXiv one request every 3 s, the others a polite few per second;
    science_db.rate_limits overrides them;
  - a bounded size: an answer bigger than science_db.max_download_mb (declared by Content-Length, or found while
    reading) is not downloaded until the user confirms it in a permission dialog that shows the size; where nobody
    can answer (automations, remote channels, sub-agents) it is refused with a hint to narrow the query. A confirmed
    download is still capped by science_db.max_confirmed_download_mb;
  - the raw answer is saved in the chat's downloads folder, never overwriting a file, next to a .source.json sidecar
    with the source URL (API keys removed) and the retrieval date, and registered as external content (reading it
    later with read_file is treated as untrusted).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from engine.core.i18n import msg
from engine.core.platform.bounded_download import read_truncated
from engine.storage.file_store import safe_filename
from engine.tools.framework.base import ToolContext
from engine.core.platform.http_client import make_client

logger = logging.getLogger(__name__)

USER_AGENT = "CarlEgid/1.0 (local research assistant; read-only database queries)"
MB = 1024 ** 2
# Requests per second of each service (documented limits, or a polite rate where none is published)
DEFAULT_RATES: dict[str, float] = {
    "ncbi": 3.0, "ncbi_key": 10.0,          # NCBI E-utilities: 3/s without an API key, 10/s with one
    "pubchem": 5.0,                         # PubChem PUG REST / PUG View: no more than 5 requests/s per address
    "uniprot": 5.0, "ensembl": 10.0,        # Ensembl REST allows 15/s
    "pdb": 5.0, "alphafold": 5.0,
    "simbad": 5.0, "vizier": 5.0, "sesame": 5.0, "gaia": 2.0, "mast": 5.0,
    "ads": 1.0,                             # 5000 requests per day per token
    "arxiv": 1 / 3,                         # arXiv API: one request every 3 seconds
    # literature sources of the academic agent (engine/domains/science/academic/scholarly.py)
    "semantic_scholar": 1.0,                # shared public pool without a key
    "openalex": 5.0, "crossref": 5.0,       # polite pools (with the contact e-mail) allow more
    "dblp": 1.0, "wikicfp": 0.5,
    "zotero": 20.0,                         # Zotero's local API on this computer
}
SECRET_PARAMETERS = {"api_key", "apikey", "token", "access_token"}
SECRET_IN_TEXT = re.compile(r"\b(api_key|apikey|token|access_token)=[^&\s'\"]+", re.IGNORECASE)

# Tests replace the transport (no real network in tests)
TRANSPORT: httpx.AsyncBaseTransport | None = None


class ScienceDbError(Exception):
    """A failure explained to the model (bad identifier, service error, refused download)."""


class RateLimiter:
    """Minimum interval between two requests to the same service; the slots are reserved without awaiting."""

    def __init__(self):
        self._next: dict[str, float] = {}
        self.clock = time.monotonic
        self.sleep = asyncio.sleep

    def reserve(self, service: str, per_second: float) -> float:
        """Seconds to wait before this request may start (its slot is taken now)."""
        interval = 1.0 / per_second if per_second > 0 else 0.0
        now = self.clock()
        start = max(now, self._next.get(service, 0.0))
        self._next[service] = start + interval
        return start - now

    async def wait(self, service: str, per_second: float) -> None:
        delay = self.reserve(service, per_second)
        if delay > 0:
            await self.sleep(delay)

    def reset(self) -> None:
        self._next.clear()


LIMITER = RateLimiter()


def rate_for(service: str, settings: Any = None) -> float:
    """Requests per second allowed for a service: science_db.rate_limits overrides DEFAULT_RATES."""
    overrides = getattr(settings, "rate_limits", None) or {}
    if service in overrides:
        return float(overrides[service])
    return DEFAULT_RATES.get(service, 2.0)


def masked_url(url: str) -> str:
    """The URL without its secret query parameters (API keys never reach the model, the logs or the saved files)."""
    parts = urlsplit(str(url))
    if not parts.query:
        return str(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if key.lower() not in SECRET_PARAMETERS]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def size_text(size: int) -> str:
    return f"{size / MB:.1f} MB" if size >= MB / 10 else f"{size / 1024:.1f} KB"


@dataclass
class Fetched:
    url: str                     # final URL, secrets removed
    status: int
    content_type: str
    data: bytes
    saved: Path | None = None

    @property
    def text(self) -> str:
        return self.data.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.data)
        except (ValueError, RecursionError) as exc:
            raise ScienceDbError(f"the service did not answer with JSON ({self.content_type})") from exc

    def json_object(self) -> dict:
        """The answer as a JSON object (a list, a string or a number where an object is expected is an error the
        model can read, not an AttributeError deep in the formatting)."""
        value = self.json()
        if not isinstance(value, dict):
            raise ScienceDbError(f"the service answered a JSON {type(value).__name__} where an object was expected")
        return value


@dataclass
class Session:
    """The requests of one tool call: settings, context, what was saved and what is attached to the chat."""
    context: ToolContext
    tool_name: str
    settings: Any                                  # engine.core.settings.ScienceDbSettings
    saved: list[Path] = field(default_factory=list)
    attachments: list[Path] = field(default_factory=list)

    @property
    def limit_bytes(self) -> int:
        return max(1, int(float(self.settings.max_download_mb) * MB))

    @property
    def hard_limit_bytes(self) -> int:
        return max(self.limit_bytes, int(float(self.settings.max_confirmed_download_mb) * MB))

    def rate(self, service: str) -> float:
        return rate_for(service, self.settings)

    async def get(self, service: str, url: str, **options) -> Fetched:
        return await self.request(service, "GET", url, **options)

    async def post(self, service: str, url: str, **options) -> Fetched:
        return await self.request(service, "POST", url, **options)

    async def request(self, service: str, method: str, url: str, *, params: dict | None = None, data: dict | None = None,
                      json_body: Any = None, headers: dict | None = None, rate_key: str = "", save: str = "",
                      extension: str = ".json", attach: bool = False, accept_status: tuple[int, ...] = ()) -> Fetched:
        """
        One request: rate limit, size gate (confirmation above the limit), raw body saved as save_<timestamp><ext>
        when `save` names it (attach: also shown in the chat as a file). Raises ScienceDbError.
        """
        cap, confirmed = self.limit_bytes, False
        while True:
            await LIMITER.wait(rate_key or service, self.rate(rate_key or service))
            outcome = await self._transfer(method, url, params, data, json_body, headers, cap, confirmed)
            if isinstance(outcome, Fetched):
                break
            if confirmed:                                  # beyond the hard cap even after the confirmation
                raise ScienceDbError(f"the answer is bigger than the confirmed download limit "
                                     f"({size_text(self.hard_limit_bytes)}, science_db.max_confirmed_download_mb)")
            declared, shown_url = outcome
            shown = size_text(declared) if declared else f"more than {size_text(self.limit_bytes)}"
            if not await self._confirm_size(service, shown_url, shown):
                raise ScienceDbError(
                    f"not downloaded: the answer is {shown}, over the {size_text(self.limit_bytes)} limit "
                    f"(science_db.max_download_mb), and it was not confirmed. Narrow the query (fewer results, a "
                    f"smaller radius, one record) or ask the user to confirm the bigger download.")
            cap, confirmed = self.hard_limit_bytes, True
        if outcome.status >= 400 and outcome.status not in accept_status:
            detail = " ".join(outcome.text.split())[:300]
            raise ScienceDbError(f"{service} answered HTTP {outcome.status}: {detail}")
        if save and outcome.data:
            outcome.saved = self._save(service, save, extension, outcome)
            if attach and outcome.saved is not None:
                self.attachments.append(outcome.saved)
        return outcome

    async def _transfer(self, method: str, url: str, params, data, json_body, headers, cap: int,
                        confirmed: bool) -> Fetched | tuple[int, str]:
        """The body (at most `cap` bytes), or (declared size or 0, URL) when it is bigger than the cap."""
        from engine.tools.web.web import network_limits

        options: dict[str, Any] = {"timeout": httpx.Timeout(float(self.settings.timeout_s), connect=20),
                                   "headers": {"User-Agent": USER_AGENT, **(headers or {})},
                                   "follow_redirects": True, **network_limits(self.context)}
        if TRANSPORT is not None:
            options["transport"] = TRANSPORT
        try:
            async with make_client("online", **options) as client:
                async with client.stream(method, url, params=params, data=data, json=json_body) as response:
                    final_url = masked_url(str(response.url))
                    try:
                        declared = max(0, int(response.headers.get("content-length") or 0))
                    except ValueError:                     # a malformed header: the size is found while reading
                        declared = 0
                    if declared > cap and response.status_code < 400:
                        return declared, final_url
                    body, truncated = await read_truncated(response, cap)
                    if truncated and response.status_code < 400:  # an error page is only cut, never confirmed
                        return 0, final_url
                    return Fetched(final_url, response.status_code, response.headers.get("content-type", ""), body)
        except PermissionError as exc:                     # public-only hooks (users connected from the network)
            raise ScienceDbError(str(exc)) from exc
        except httpx.HTTPError as exc:
            detail = SECRET_IN_TEXT.sub(r"\1=***", str(exc))[:200]
            raise ScienceDbError(f"network error contacting {urlsplit(url).netloc}: {type(exc).__name__} {detail}") from exc

    async def _confirm_size(self, service: str, url: str, shown: str) -> bool:
        """The user's explicit confirmation of a download over the limit (the normal permission dialog, always asked)."""
        context = self.context
        permissions = getattr(context.services, "permissions", None)
        if not context.interactive or permissions is None:
            return False
        summary = msg("Download {size} from {service} ({url})? It is bigger than the limit of {limit} "
                      "(science_db.max_download_mb).", size=shown, service=service, url=url,
                      limit=size_text(self.limit_bytes))
        return await permissions.request(context.conversation_id, self.tool_name,
                                         {"source": service, "url": url, "size": shown}, summary, context.emit,
                                         force_ask=True, always_ask=True, destructive_checked=True)

    def _save(self, service: str, stem: str, extension: str, fetched: Fetched) -> Path | None:
        """Raw body + .source.json sidecar in the chat's downloads folder; never overwrites (exclusive creation)."""
        try:
            directory = self.context.workspace / "downloads"
            directory.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now()
            slug = re.sub(r"[^\w.-]+", "_", stem).strip("_")[:60] or "answer"
            base = safe_filename(f"{service}_{slug}_{stamp:%Y%m%d_%H%M%S}")
            path = None
            for number in range(1, 1000):
                candidate = directory / f"{base}{'' if number == 1 else f'_{number}'}{extension}"
                try:
                    with candidate.open("xb") as handle:
                        handle.write(fetched.data)
                    path = candidate
                    break
                except FileExistsError:
                    continue
            if path is None:
                return None
            sidecar = {"service": service, "source_url": fetched.url, "retrieved": stamp.isoformat(timespec="seconds"),
                       "content_type": fetched.content_type, "bytes": len(fetched.data)}
            try:
                with path.with_name(path.name + ".source.json").open("x", encoding="utf-8") as handle:
                    json.dump(sidecar, handle, indent=1)
            except FileExistsError:
                pass
        except OSError as exc:                             # saving is a help: the compact answer still reaches the model
            logger.warning("Raw answer of %s not saved: %s", service, exc)
            return None
        guard_store = getattr(self.context.services, "guard", None)
        if guard_store is not None and hasattr(guard_store, "for_conversation"):
            guard = guard_store.for_conversation(self.context.conversation_id)
            if hasattr(guard, "register_external_path"):
                guard.register_external_path(path)
        self.saved.append(path)
        return path
