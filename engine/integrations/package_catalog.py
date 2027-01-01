"""
Package catalog: browse the CarlEgid packages (agents, skills, recipes, prompts, connectors) published in a git
repository, then review and install them with the existing package import (engine/integrations/packages/).

  browse()   ONLY after the owner's explicit confirmation of the URL (the route refuses without it): a shallow clone
             of an https repository into a temporary folder of CarlEgid's own, with nothing of the repository ever
             run: no hooks (core.hooksPath=/dev/null), no submodules, no LFS / smudge filters, no symbolic links,
             the system / global git configuration ignored (no filters or helpers from there), only https, no
             credentials prompt, a time limit and a size limit (integrations.package_catalog.max_repo_mb).
             The packages it holds are listed from catalog.json at the root ({"packages": [{"path", "name",
             "description"}]}, optional) and from every *.carlegid.zip file; each is read IN MEMORY with every check
             of read_package() (size, zip bombs, unsafe names, manifest, sha256), so a broken one is listed with
             the reason and cannot be reviewed. The clone is removed at once; the parsed packages stay in memory
             for REVIEW_TTL_S, bound to the account.
  package()  one listed package -> the same review and install flow as an uploaded file (nothing runs at install:
             connectors are added disabled, skills are stored, never executed).

Sources (integrations.package_catalog.sources) are the URLs the owner listed to browse; any URL needs the same
confirmation, and the clone always happens on the owner's request, never in the background.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.parse import urlsplit

from engine.core.i18n import msg
from engine.core.platform import net_activity
from engine.core.settings import integration_options
from engine.integrations import packages
from engine.security.guards.url_guard import static_problem

SETTINGS_SECTION = "package_catalog"
CATALOG_FILE = "catalog.json"
PACKAGE_SUFFIX = ".carlegid.zip"
MAX_LISTED = 100
BROWSE_TTL_S = packages.REVIEW_TTL_S
MAX_BROWSES = 5
GIT_SAFETY = ("-c", f"core.hooksPath={os.devnull}", "-c", "core.symlinks=false", "-c", "protocol.allow=never",
              "-c", "protocol.https.allow=always", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.process=",
              "-c", "filter.lfs.required=false", "-c", "submodule.recurse=false", "-c", "core.fsmonitor=false",
              "-c", "credential.helper=")
Cloner = Callable[..., None]                    # (url, target, timeout_s, max_bytes=...)
SIZE_PROBE_S = 0.5


class CatalogError(ValueError):
    """The repository cannot be browsed; the message (msg()) says why."""


def options(settings) -> dict[str, Any]:
    return integration_options(settings, SETTINGS_SECTION)


def sources(settings) -> list[str]:
    return [str(url).strip() for url in options(settings).get("sources") or [] if str(url).strip()]


def check_url(url: str) -> str:
    """The URL to clone (https only, no credentials inside), else CatalogError."""
    url = str(url or "").strip()
    problem = static_problem(url)
    if problem or urlsplit(url).scheme != "https":
        raise CatalogError(msg("Only https:// git addresses can be browsed: {problem}",
                               problem=problem or "not https"))
    return url


def git_clone(url: str, target: Path, timeout_s: float, max_bytes: float = 0) -> None:
    """_clone, counted by the WEB icon while it runs."""
    with net_activity.using("git clone"):
        _clone(url, target, timeout_s, max_bytes)


def _clone(url: str, target: Path, timeout_s: float, max_bytes: float = 0) -> None:
    """
    A shallow clone that runs nothing of the repository (see the module docstring). With max_bytes the folder is
    measured every SIZE_PROBE_S while git downloads: a larger repository is stopped there, not after it filled the
    disk (review 2026-10-29).
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_LFS_SKIP_SMUDGE": "1", "GIT_ALLOW_PROTOCOL": "https", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
    command = ["git", *GIT_SAFETY, "clone", "--depth", "1", "--no-tags", "--single-branch",
               "--no-recurse-submodules", "--quiet", "--", url, str(target)]
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as errors:
        try:
            process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=errors, text=True)
        except FileNotFoundError as exc:
            raise CatalogError(msg("git is not installed")) from exc
        deadline = time.monotonic() + timeout_s
        try:
            while True:
                try:
                    returncode = process.wait(timeout=max(0.0, min(SIZE_PROBE_S, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise CatalogError(msg("The repository took too long to download")) from None
                    if max_bytes and target.is_dir() and _tree_size(target) > max_bytes:
                        raise CatalogError(msg("The repository is larger than {size} MB",
                                               size=int(max_bytes // (1024 * 1024)))) from None
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        errors.seek(0)
        stderr = errors.read()
    if returncode != 0:
        detail = (stderr or "").strip().splitlines()[-1:] or [""]
        raise CatalogError(msg("The repository could not be downloaded: {detail}", detail=detail[0][:300]))


def _tree_size(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            total += path.stat().st_size
    return total


def _inside(root: Path, relative: str) -> Path | None:
    """A regular file of the clone named by a relative path (no "..", no symbolic link), else None."""
    pure = PurePosixPath(str(relative or ""))
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        return None
    path = root.joinpath(*pure.parts)
    try:
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            return None
    except OSError:
        return None
    return path


def _listed(root: Path) -> list[dict[str, str]]:
    """catalog.json entries first, then every other *.carlegid.zip (outside .git), at most MAX_LISTED."""
    entries: list[dict[str, str]] = []
    index = _inside(root, CATALOG_FILE)
    if index is not None and index.stat().st_size <= packages.MAX_ITEM_BYTES:
        try:
            data = json.loads(index.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = {}
        for item in (data.get("packages") if isinstance(data, dict) else None) or []:
            if isinstance(item, dict) and str(item.get("path") or "").endswith(PACKAGE_SUFFIX):
                entries.append({"path": str(item["path"]), "name": str(item.get("name") or "")[:80],
                                "description": str(item.get("description") or "")[:500]})
    known = {entry["path"] for entry in entries}
    for path in sorted(root.rglob(f"*{PACKAGE_SUFFIX}")):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(".git/") or relative in known:
            continue
        entries.append({"path": relative, "name": "", "description": ""})
    return entries[:MAX_LISTED]


def browse(settings, url: str, cloner: Cloner | None = None) -> dict[str, Any]:
    """Clone (confirmed by the caller), list and read the packages of a repository: {url, packages: [...]}."""
    url = check_url(url)
    config = options(settings)
    limit = float(config.get("max_repo_mb") or 50) * 1024 * 1024
    with tempfile.TemporaryDirectory(prefix="carlegid-catalog-") as folder:
        root = Path(folder) / "repo"
        (cloner or git_clone)(url, root, float(config.get("timeout_s") or 120), max_bytes=limit)
        if not root.is_dir():
            raise CatalogError(msg("The repository could not be downloaded: {detail}", detail="empty"))
        if _tree_size(root) > limit:
            raise CatalogError(msg("The repository is larger than {size} MB", size=int(limit // (1024 * 1024))))
        listed = []
        for entry in _listed(root):
            row: dict[str, Any] = {**entry, "error": "", "items": [], "package": None}
            path = _inside(root, entry["path"])
            try:
                if path is None:
                    raise packages.PackageError(msg("Not a file of the repository"))
                if path.stat().st_size > packages.MAX_PACKAGE_BYTES:
                    raise packages.PackageError(msg("The package is too large"))
                package = packages.read_package(path.read_bytes())
                row.update(package=package, name=entry["name"] or package["name"],
                           description=entry["description"] or package["description"],
                           items=[{"kind": item["kind"], "name": item["name"]} for item in package["items"]])
            except packages.PackageError as exc:
                row["error"] = exc.args[0]
            listed.append(row)
    return {"url": url, "packages": listed}


def public(listing: dict[str, Any]) -> dict[str, Any]:
    """The listing as the interface sees it (no item contents: those come with the review)."""
    return {"url": listing["url"], "packages": [
        {"path": row["path"], "name": row["name"], "description": row["description"], "items": row["items"],
         "error": str(row["error"]) if row["error"] else "", **({"error_key": row["error"].key,
                                                                 "error_params": row["error"].params}
                                                                if hasattr(row["error"], "key") else {})}
        for row in listing["packages"]]}


@dataclass
class _Browse:
    account: str
    listing: dict[str, Any]
    created: float


class CatalogBrowses:
    """Repositories browsed by the owner: in memory, bound to the account, for BROWSE_TTL_S."""

    def __init__(self):
        self._items: dict[str, _Browse] = {}

    def add(self, account: str, listing: dict[str, Any]) -> str:
        now = time.monotonic()
        for key in [k for k, v in self._items.items() if now - v.created > BROWSE_TTL_S]:
            del self._items[key]
        while len(self._items) >= MAX_BROWSES:
            del self._items[min(self._items, key=lambda k: self._items[k].created)]
        browse_id = secrets.token_urlsafe(16)
        self._items[browse_id] = _Browse(account, listing, now)
        return browse_id

    def package(self, browse_id: str, account: str, path: str) -> dict[str, Any] | None:
        """The parsed package at `path` of a browse of this account (None: unknown, expired or not readable)."""
        found = self._items.get(browse_id or "")
        if found is None or found.account != account or time.monotonic() - found.created > BROWSE_TTL_S:
            return None
        for row in found.listing["packages"]:
            if row["path"] == path and row["package"] is not None:
                return row["package"]
        return None
