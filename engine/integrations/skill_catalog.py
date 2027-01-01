"""
The official skill catalogs (SKC-1): the skill folders published in GitHub repositories (agent.skill_catalog_sources,
default ["anthropics/skills"]), listed on the Skills page's "Official repositories" tab and installed on request.

Nothing is fetched until the owner opens the tab and presses Load (or Install): no request at start, none in a turn.

  catalog(settings, fetch, refresh)   every source's skills: {source, path, name, description, license, license_file,
                                      files [{path, size, sha}], total_bytes, url, installable}. Per source:
                                        GET api.github.com/repos/<source>                       its default branch
                                        GET api.github.com/repos/<source>/git/trees/<branch>?recursive=1
                                        GET raw.githubusercontent.com/<source>/<branch>/<dir>/SKILL.md   (frontmatter)
                                      cached in <data>/cache/skill_catalog/<owner>__<name>.json for CACHE_TTL_S; after
                                      that revalidated with If-None-Match (a 304 does not count against GitHub's
                                      unauthenticated limit of 60 requests an hour); a SKILL.md whose blob did not
                                      change is not read again. Refused (403 / 429): the last catalog kept, with the
                                      time to try again (X-RateLimit-Reset / Retry-After).
  download(settings, source, path, fetch)
                                      the files of ONE listed skill from raw.githubusercontent.com, each checked
                                      against its git blob hash, bounded like an import (portable.MAX_*); the caller
                                      installs it through the strict import (skill_editor/creator.bring_in)

Only https to api.github.com and raw.githubusercontent.com, for the configured sources (ALLOWED_HOSTS: any other host,
a redirect or an unlisted source is refused); public addresses only (pinned client); a generic User-Agent, no token,
nothing about the user. Timeouts and sizes are bounded. The owner's only (the routes check it); the WEB button blocks
it like any of his Internet work (the routes run it as his).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path, PurePosixPath
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from engine.core.i18n import Localizable, msg

logger = logging.getLogger(__name__)

API_HOST, RAW_HOST = "api.github.com", "raw.githubusercontent.com"
ALLOWED_HOSTS = frozenset({API_HOST, RAW_HOST})
USER_AGENT = "CarlEgid-skill-catalog"
CACHE_TTL_S = 24 * 3600
MAX_API_BYTES = 8 * 1024 * 1024          # a recursive tree of a large repository
MAX_SKILL_FILE_BYTES = 64 * 1024
MAX_SKILLS_PER_SOURCE = 100
SOURCE_RULE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}$")
LICENSE_FILES = ("LICENSE.txt", "LICENSE.md", "LICENSE")
SKILL_FILE = "SKILL.md"
SYMLINK_MODE = "120000"

# fetch(url, headers, cap) -> (status, lower-case headers, body): the real one is http_fetch; the tests pass a fake
Fetch = Callable[[str, dict[str, str], int], Awaitable[tuple[int, dict[str, str], bytes]]]


class CatalogError(Exception):
    """A source could not be read: its status for the route, its message, when to try again (epoch seconds)."""

    def __init__(self, status: int, message: Localizable, retry_at: float | None = None):
        super().__init__(str(message))
        self.status, self.message, self.retry_at = status, message, retry_at


def sources(settings: Any) -> list[str]:
    """The configured repositories (owner/name), in order, the malformed ones left out."""
    found = getattr(getattr(settings, "agent", None), "skill_catalog_sources", None)
    found = ["anthropics/skills"] if found is None else found
    return list(dict.fromkeys(str(item).strip() for item in found if SOURCE_RULE.match(str(item).strip())))


def cache_dir(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "cache" / "skill_catalog"


def _cache_file(settings: Any, source: str) -> Path:
    return cache_dir(settings) / (source.replace("/", "__") + ".json")


def _read_cache(settings: Any, source: str) -> dict | None:
    try:
        found = json.loads(_cache_file(settings, source).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) and found.get("source") == source else None
    except (OSError, ValueError):
        return None


def _write_cache(settings: Any, source: str, data: dict) -> None:
    path = _cache_file(settings, source)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #

def check_url(url: str) -> None:
    """Only https to the two GitHub hosts (ValueError otherwise)."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS or parts.port not in (None, 443) \
            or parts.username or parts.password:
        raise ValueError(f"not an official catalog address: {url[:80]}")


async def http_fetch(url: str, headers: dict[str, str], cap: int) -> tuple[int, dict[str, str], bytes]:
    """GET one URL of the two hosts (no redirect followed, public addresses only, the body capped)."""
    from engine.core.platform.bounded_download import read_truncated
    from engine.core.platform.http_client import ONLINE, make_client

    check_url(url)
    async with make_client(ONLINE, pinned=True, follow_redirects=False,
                           headers={"User-Agent": USER_AGENT}) as client:
        async with client.stream("GET", url, headers=headers) as response:
            body, truncated = await read_truncated(response, cap + 1)
            if "Range" in headers and (truncated or len(body) > cap):
                body = body[:cap]  # only the head was asked: a server that ignores the Range is cut, not refused
            elif truncated or len(body) > cap:
                raise CatalogError(502, msg("The catalog answer is too large: {url}", url=url[:120]))
            return response.status_code, {k.lower(): v for k, v in response.headers.items()}, body


def _refused(status: int, headers: dict[str, str], now: float) -> CatalogError | None:
    """A 403 / 429 of the rate limit as a CatalogError with the time to try again (None for any other answer)."""
    if status not in (403, 429):
        return None
    retry_at = None
    if headers.get("x-ratelimit-reset", "").isdigit():
        retry_at = float(headers["x-ratelimit-reset"])
    elif headers.get("retry-after", "").strip().isdigit():
        retry_at = now + float(headers["retry-after"].strip())
    elif headers.get("x-ratelimit-remaining") == "0" or status == 429:
        retry_at = now + 3600
    if retry_at is None and status == 403:
        return CatalogError(403, msg("GitHub refused the request ({status})", status=status))
    return CatalogError(429, msg("GitHub's limit for requests without an account is reached: try again later"),
                        retry_at)


async def _get(fetch: Fetch, url: str, now: float, *, etag: str = "", cap: int = MAX_API_BYTES,
               api: bool = True, head_only: bool = False) -> tuple[int, dict[str, str], bytes]:
    """
    One GET. head_only: only the first `cap` bytes are wanted (a SKILL.md's frontmatter): a Range is asked, and a
    206 answer is accepted like a 200.
    """
    check_url(url)
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"} if api else {}
    if etag:
        headers["If-None-Match"] = etag
    if head_only:
        headers["Range"] = f"bytes=0-{cap - 1}"
    try:
        status, answer, body = await fetch(url, headers, cap)
    except CatalogError:
        raise
    except Exception as exc:  # noqa: BLE001 - offline, timeout, refused: one clear message
        raise CatalogError(502, msg("GitHub could not be reached: {error}", error=str(exc)[:160] or type(exc).__name__)) \
            from exc
    refused = _refused(status, answer, now)
    if refused is not None:
        raise refused
    if status == 404:
        raise CatalogError(404, msg("Not found on GitHub: {url}", url=url[:160]))
    if status not in (200, 304) and not (head_only and status == 206):
        raise CatalogError(502, msg("GitHub answered {status} to {url}", status=status, url=url[:160]))
    return status, answer, body


def _json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CatalogError(502, msg("The catalog answer is not readable")) from exc


# --------------------------------------------------------------------------- #
# The catalog of one source
# --------------------------------------------------------------------------- #

def skills_of_tree(tree: dict) -> list[dict]:
    """The skill folders of a recursive git tree: every folder holding a SKILL.md (the repository's root excluded),
    with its files (blobs below it; a folder holding a symbolic link is listed but not installable)."""
    entries = [item for item in tree.get("tree") or [] if isinstance(item, dict) and isinstance(item.get("path"), str)]
    folders = sorted({str(PurePosixPath(item["path"]).parent) for item in entries
                      if item.get("type") == "blob" and PurePosixPath(item["path"]).name == SKILL_FILE
                      and "/" in item["path"]})
    found = []
    for folder in folders[:MAX_SKILLS_PER_SOURCE]:
        inside = [item for item in entries if item["path"].startswith(folder + "/")]
        if any(folder != other and folder.startswith(other + "/") for other in folders):
            continue                                       # a SKILL.md inside another skill's folder: part of it
        files = [{"path": item["path"][len(folder) + 1:], "size": int(item.get("size") or 0),
                  "sha": str(item.get("sha") or "")} for item in inside if item.get("type") == "blob"]
        links = any(item.get("mode") == SYMLINK_MODE for item in inside)
        skill_md = next((item for item in files if item["path"] == SKILL_FILE), None)
        license_file = next((name for name in LICENSE_FILES if any(f["path"] == name for f in files)), "")
        found.append({"path": folder, "files": files, "total_bytes": sum(f["size"] for f in files),
                      "skill_sha": skill_md["sha"] if skill_md else "", "license_file": license_file,
                      "links": links})
    return found


def frontmatter(text: str) -> dict[str, str]:
    """name, description and license of a SKILL.md (lenient: whatever is readable, as text)."""
    from engine.memory import skill_spec

    data, _, _ = skill_spec.split(text)
    data = data or {}
    return {key: " ".join(str(data.get(key) or "").split())[:1024] for key in ("name", "description", "license")}


def _raw_url(source: str, branch: str, path: str) -> str:
    return f"https://{RAW_HOST}/{source}/{quote(branch, safe='')}/{quote(path, safe='/')}"


def _entry(source: str, branch: str, folder: dict, meta: dict[str, str]) -> dict:
    from engine.memory.skill_editor import portable

    installable = (not folder["links"] and len(folder["files"]) <= portable.MAX_FILES
                   and folder["total_bytes"] <= portable.MAX_TOTAL_BYTES
                   and all(f["size"] <= portable.MAX_FILE_BYTES for f in folder["files"]))
    url = f"https://github.com/{source}/tree/{quote(branch, safe='')}/{quote(folder['path'], safe='/')}"
    return {"source": source, "path": folder["path"], "name": meta.get("name") or PurePosixPath(folder["path"]).name,
            "folder": PurePosixPath(folder["path"]).name, "description": meta.get("description") or "",
            "license": meta.get("license") or "", "license_file": folder["license_file"],
            "license_url": f"{url}/{folder['license_file']}" if folder["license_file"] else "",
            "files": folder["files"], "total_bytes": folder["total_bytes"], "url": url, "installable": installable,
            "skill_sha": folder["skill_sha"]}


async def _skill_meta(fetch: Fetch, url: str, now: float) -> dict[str, str]:
    """
    name, description and license of one listed skill, from the head of its SKILL.md (the frontmatter comes first, so
    a long SKILL.md is read only up to MAX_SKILL_FILE_BYTES). One skill that cannot be read is listed by its folder
    name, without a description, instead of losing the whole catalog; a refusal of GitHub (rate limit) still stops it.
    """
    try:
        _, _, raw = await _get(fetch, url, now, cap=MAX_SKILL_FILE_BYTES, api=False, head_only=True)
    except CatalogError as error:
        if error.status in (403, 429):
            raise
        logger.info("Skill catalog: %s not read: %s", url[:160], error)
        return {}
    return frontmatter(raw[:MAX_SKILL_FILE_BYTES].decode("utf-8", errors="replace"))


async def source_catalog(settings: Any, source: str, fetch: Fetch, *, refresh: bool = False,
                         now: float | None = None) -> dict:
    """The catalog of one source (from the cache while it is fresh; revalidated with its ETags afterwards)."""
    now = time.time() if now is None else now
    cached = _read_cache(settings, source)
    if cached and not refresh and now - float(cached.get("checked_at") or 0) < CACHE_TTL_S:
        return cached
    repo_url = f"https://{API_HOST}/repos/{source}"
    status, headers, body = await _get(fetch, repo_url, now, etag=(cached or {}).get("etag_repo", ""))
    if status == 304 and cached:
        branch, etag_repo = cached["branch"], cached.get("etag_repo", "")
    else:
        branch = str(_json(body).get("default_branch") or "main")
        etag_repo = headers.get("etag", "")
    same_branch = bool(cached) and cached.get("branch") == branch
    tree_url = f"https://{API_HOST}/repos/{source}/git/trees/{quote(branch, safe='')}?recursive=1"
    status, headers, body = await _get(fetch, tree_url, now, etag=cached.get("etag_tree", "") if same_branch else "")
    if status == 304 and same_branch:
        data = {**cached, "etag_repo": etag_repo, "checked_at": now}
        _write_cache(settings, source, data)
        return data
    tree = _json(body)
    known = {item.get("skill_sha"): item for item in (cached or {}).get("skills", []) if item.get("skill_sha")}
    skills = []
    for folder in skills_of_tree(tree):
        previous = known.get(folder["skill_sha"])
        if previous is not None:
            meta = {key: previous.get(key, "") for key in ("name", "description", "license")}
        else:
            meta = await _skill_meta(fetch, _raw_url(source, branch, f"{folder['path']}/{SKILL_FILE}"), now)
        skills.append(_entry(source, branch, folder, meta))
    data = {"source": source, "branch": branch, "etag_repo": etag_repo, "etag_tree": headers.get("etag", ""),
            "checked_at": now, "fetched_at": now, "truncated": bool(tree.get("truncated")), "skills": skills}
    _write_cache(settings, source, data)
    return data


async def catalog(settings: Any, fetch: Fetch | None = None, *, refresh: bool = False,
                  now: float | None = None) -> dict:
    """Every configured source's skills; a source that fails keeps its last catalog, with the error."""
    fetch = fetch or http_fetch
    skills: list[dict] = []
    errors: list[dict] = []
    checked: list[float] = []
    for source in sources(settings):
        try:
            data = await source_catalog(settings, source, fetch, refresh=refresh, now=now)
        except CatalogError as error:
            logger.info("Skill catalog %s not read: %s", source, error)
            errors.append({"source": source, "text": str(error.message), "key": error.message.key,
                           "params": error.message.params, "retry_at": error.retry_at})
            data = _read_cache(settings, source) or {}
        skills += [{key: value for key, value in item.items() if key != "skill_sha"} for item in data.get("skills", [])]
        if data.get("checked_at"):
            checked.append(float(data["checked_at"]))
    return {"sources": sources(settings), "skills": skills, "errors": errors,
            "checked_at": min(checked) if checked else None}


# --------------------------------------------------------------------------- #
# Installing one skill
# --------------------------------------------------------------------------- #

def git_blob_sha(data: bytes) -> str:
    """The hash git gives a file's content (the tree lists it for every file)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def listed(settings: Any, source: str, path: str) -> tuple[dict, dict]:
    """(the cached catalog of a configured source, its entry for `path`); CatalogError 404 otherwise."""
    if source not in sources(settings):
        raise CatalogError(404, msg("This repository is not in the skill catalogs: {source}", source=source[:120]))
    cached = _read_cache(settings, source)
    entry = next((item for item in (cached or {}).get("skills", []) if item.get("path") == path), None)
    if cached is None or entry is None:
        raise CatalogError(404, msg("Load the catalog again: this skill is not in it"))
    return cached, entry


async def download(settings: Any, source: str, path: str, fetch: Fetch | None = None, *,
                   now: float | None = None):
    """The files of one listed skill as a portable.Package (each file checked against its git hash)."""
    from engine.memory.skill_editor import portable

    fetch = fetch or http_fetch
    now = time.time() if now is None else now
    cached, entry = listed(settings, source, path)
    if not entry.get("installable"):
        raise CatalogError(400, msg("The skill is too large: at most {count} files and {limit} MB",
                                    count=portable.MAX_FILES, limit=portable.MAX_TOTAL_BYTES // (1024 * 1024)))
    files: dict[str, bytes] = {}
    for item in entry["files"]:
        if not portable.safe_relative(item["path"]):
            raise CatalogError(400, msg("Unsafe path in the skill: {path}", path=item["path"][:200]))
        _, _, data = await _get(fetch, _raw_url(source, cached["branch"], f"{path}/{item['path']}"), now,
                                cap=portable.MAX_FILE_BYTES, api=False)
        if item.get("sha") and git_blob_sha(data) != item["sha"]:
            raise CatalogError(409, msg("A file changed on GitHub since the catalog was loaded: load it again"))
        files[item["path"]] = data
    if sum(len(data) for data in files.values()) > portable.MAX_TOTAL_BYTES:
        raise CatalogError(400, msg("The skill is too large: at most {count} files and {limit} MB",
                                    count=portable.MAX_FILES, limit=portable.MAX_TOTAL_BYTES // (1024 * 1024)))
    return portable.Package(folder=PurePosixPath(path).name, files=files)
