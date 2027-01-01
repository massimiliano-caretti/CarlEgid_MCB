"""
The Hugging Face Hub's public API as the Model Hub page reads it (UNS-9). Every call is a network request to
huggingface.co, made only when the owner presses a button on the page; nothing here runs in the background, nothing
is cached on disk, and no token is sent (a token is the owner's open decision UNS-D1: the code path has none).

  search(query, kind, sort, ...)    GET /api/models | /api/datasets: id, downloads, likes, trending score, task,
                                    library, gated, last change, GGUF / safetensors tags; the next page's cursor
  info(repo, kind, revision)        GET /api/<kind>s/<repo>[/revision/<rev>]?blobs=true: the files with their sizes
                                    and sha256 (LFS) or git blob id, the commit, licence, gated, card data, the
                                    config's architecture and auto_map, the parameter counts the Hub computed
  small_file(repo, name, revision)  a small text file (config.json, README.md) of the repo, at most `cap` bytes
  head_bytes(repo, name, revision)  the first bytes of a file (an HTTP Range request): a GGUF header, never weights

Clients come from engine.core.platform.http_client (pinned to public addresses); tests replace TRANSPORT with an
httpx.MockTransport (a fake Hub: no network).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx

from engine.core.platform.http_client import ONLINE, STREAM, make_client

HUB = "https://huggingface.co"
TRANSPORT: httpx.AsyncBaseTransport | None = None          # tests: a fake Hub
SORTS = {"trending": "trendingScore", "downloads": "downloads", "likes": "likes", "recent": "lastModified"}
KINDS = ("model", "dataset")
MAX_LIMIT = 50
SMALL_CAP = 1024 * 1024
HEAD_CAP = 16 * 1024 * 1024
REPO = re.compile(r"^[\w.-]+(/[\w.-]+)?$")
FILE = re.compile(r"^[\w ./()+,=@~-]{1,300}$")
REVISION = re.compile(r"^[\w.-]{1,96}$")
EXPAND = ("downloads", "likes", "trendingScore", "pipeline_tag", "library_name", "tags", "lastModified", "gated")


class HubError(Exception):
    """The Hub did not answer what was asked (the message says why, for the page)."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def client(kind: str = ONLINE) -> httpx.AsyncClient:
    options: dict[str, Any] = {"follow_redirects": True, "headers": {"User-Agent": "CarlEgid-model-hub"}}
    if TRANSPORT is not None:
        return make_client(kind, transport=TRANSPORT, **options)
    return make_client(kind, pinned=True, **options)


def repo_id(raw: Any) -> str:
    text = str(raw or "").strip().removeprefix(HUB + "/").strip("/")
    if not REPO.fullmatch(text) or ".." in text:
        raise HubError(f"not a Hugging Face repository id: {raw!r}", 400)
    return text


def file_name(raw: Any) -> str:
    text = str(raw or "").strip()
    if not FILE.fullmatch(text) or any(part in ("", ".", "..") for part in text.split("/")):
        raise HubError(f"not a file name of the repository: {raw!r}", 400)
    return text


def revision_of(raw: Any) -> str:
    text = str(raw or "main").strip()
    if not REVISION.fullmatch(text) or ".." in text:
        raise HubError(f"not a branch, tag or commit: {raw!r}", 400)
    return text


def kind_of(raw: Any) -> str:
    return "dataset" if raw == "dataset" else "model"


def file_url(repo: str, name: str, revision: str, kind: str = "model") -> str:
    prefix = "datasets/" if kind == "dataset" else ""
    return f"{HUB}/{prefix}{repo}/resolve/{quote(revision, safe='')}/{quote(name)}"


def failure(response: httpx.Response, what: str) -> HubError:
    if response.status_code == 404:
        return HubError(f"{what}: not found on the Hub (or private)", 404)
    if response.status_code in (401, 403):
        return HubError(f"{what}: gated or private (accept the licence on huggingface.co; CarlEgid sends no token)", 403)
    if response.status_code == 429:
        return HubError(f"{what}: the Hub asks to wait (too many requests)", 429)
    return HubError(f"{what}: the Hub answered HTTP {response.status_code}")


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #

def _row(item: dict, kind: str) -> dict:
    tags = [str(tag) for tag in item.get("tags") or []]
    licence = next((tag.split(":", 1)[1] for tag in tags if tag.startswith("license:")), "")
    return {"id": str(item.get("id") or item.get("modelId") or ""), "kind": kind,
            "downloads": int(item.get("downloads") or 0), "likes": int(item.get("likes") or 0),
            "trending": float(item.get("trendingScore") or 0), "task": str(item.get("pipeline_tag") or ""),
            "library": str(item.get("library_name") or ""), "gated": bool(item.get("gated")),
            "modified": str(item.get("lastModified") or ""), "licence": licence,
            "gguf": "gguf" in tags, "safetensors": "safetensors" in tags}


def _cursor(response: httpx.Response) -> str:
    link = response.headers.get("link") or ""
    match = re.search(r'<([^>]+)>;\s*rel="next"', link)
    if not match:
        return ""
    found = parse_qs(urlparse(match.group(1)).query).get("cursor") or [""]
    return found[0][:512]


async def search(query: str, kind: str = "model", sort: str = "trending", limit: int = 24, gguf_only: bool = False,
                 author: str = "", cursor: str = "") -> dict:
    kind = kind_of(kind)
    params: list[tuple[str, str]] = [("search", str(query or "").strip()[:200]),
                                     ("sort", SORTS.get(sort, SORTS["trending"])), ("direction", "-1"),
                                     ("limit", str(max(1, min(int(limit or 24), MAX_LIMIT))))]
    params += [("expand[]", field) for field in EXPAND if kind == "model" or field not in ("pipeline_tag", "library_name")]
    if gguf_only and kind == "model":
        params.append(("filter", "gguf"))
    if author and REPO.fullmatch(author.strip()):
        params.append(("author", author.strip()))
    if cursor:
        params.append(("cursor", cursor[:512]))
    async with client() as http:
        response = await http.get(f"{HUB}/api/{kind}s", params=params)
    if response.status_code >= 400:
        raise failure(response, "search")
    items = response.json()
    if not isinstance(items, list):
        raise HubError("search: the Hub's answer is not a list")
    return {"kind": kind, "sort": sort if sort in SORTS else "trending", "results": [_row(item, kind) for item in items
                                                                                       if isinstance(item, dict)],
            "next": _cursor(response)}


# --------------------------------------------------------------------------- #
# A repository
# --------------------------------------------------------------------------- #

def _file(sibling: dict) -> dict:
    lfs = sibling.get("lfs") if isinstance(sibling.get("lfs"), dict) else {}
    return {"name": str(sibling.get("rfilename") or ""), "size": int(sibling.get("size") or lfs.get("size") or 0),
            "sha256": str(lfs.get("sha256") or ""), "blob": str(sibling.get("blobId") or ""), "lfs": bool(lfs)}


def _licence(data: dict) -> str:
    card = data.get("cardData") if isinstance(data.get("cardData"), dict) else {}
    licence = card.get("license") or next((t.split(":", 1)[1] for t in data.get("tags") or []
                                           if str(t).startswith("license:")), "")
    return ", ".join(licence) if isinstance(licence, list) else str(licence or "")


def _params(data: dict) -> int:
    for key in ("safetensors", "gguf"):
        block = data.get(key) if isinstance(data.get(key), dict) else {}
        if block.get("total"):
            return int(block["total"])
    return 0


async def info(repo: str, kind: str = "model", revision: str = "") -> dict:
    kind, repo = kind_of(kind), repo_id(repo)
    path = f"{HUB}/api/{kind}s/{repo}" + (f"/revision/{quote(revision_of(revision), safe='')}" if revision else "")
    async with client() as http:
        response = await http.get(path, params={"blobs": "true"})
    if response.status_code >= 400:
        raise failure(response, repo)
    data = response.json()
    if not isinstance(data, dict):
        raise HubError(f"{repo}: the Hub's answer is not an object")
    card = data.get("cardData") if isinstance(data.get("cardData"), dict) else {}
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    base = card.get("base_model")
    gguf = data.get("gguf") if isinstance(data.get("gguf"), dict) else {}
    return {"repo": repo, "kind": kind, "sha": str(data.get("sha") or ""), "licence": _licence(data),
            "gated": data.get("gated") or False, "private": bool(data.get("private")),
            "downloads": int(data.get("downloads") or 0), "likes": int(data.get("likes") or 0),
            "task": str(data.get("pipeline_tag") or ""), "library": str(data.get("library_name") or ""),
            "modified": str(data.get("lastModified") or ""), "tags": [str(t) for t in data.get("tags") or []][:40],
            "base_model": str(base[0] if isinstance(base, list) and base else base or ""),
            "architectures": [str(a) for a in config.get("architectures") or []][:5],
            "model_type": str(config.get("model_type") or ""),
            "auto_map": {str(k): str(v) for k, v in (config.get("auto_map") or {}).items()}
            if isinstance(config.get("auto_map"), dict) else {},
            "params": _params(data), "gguf_context": int(gguf.get("context_length") or 0),
            "gguf_architecture": str(gguf.get("architecture") or ""),
            "files": [_file(s) for s in data.get("siblings") or [] if isinstance(s, dict) and s.get("rfilename")]}


async def small_file(repo: str, name: str, revision: str = "main", kind: str = "model", cap: int = SMALL_CAP) -> str:
    """A small text file of the repo (at most `cap` bytes read: a bigger answer is cut)."""
    url = file_url(repo_id(repo), file_name(name), revision_of(revision), kind)
    data = await _first_bytes(url, cap, ranged=False)
    return data.decode("utf-8", errors="replace")


async def head_bytes(repo: str, name: str, revision: str, size: int, kind: str = "model") -> bytes:
    """The first `size` bytes of a file (HEAD_CAP at most) through a Range request."""
    url = file_url(repo_id(repo), file_name(name), revision_of(revision), kind)
    return await _first_bytes(url, max(1, min(int(size), HEAD_CAP)), ranged=True)


async def _first_bytes(url: str, cap: int, ranged: bool) -> bytes:
    headers = {"Range": f"bytes=0-{cap - 1}"} if ranged else {}
    chunks, total = [], 0
    async with client(STREAM) as http, http.stream("GET", url, headers=headers) as response:
        if response.status_code >= 400:
            raise failure(response, url.rsplit("/", 1)[-1])
        async for chunk in response.aiter_bytes(1 << 16):
            chunks.append(chunk[:cap - total])
            total += len(chunks[-1])
            if total >= cap:
                break
    return b"".join(chunks)
