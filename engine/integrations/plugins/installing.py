"""
Installing, updating and removing plugins, always in two steps the owner drives:

  1. stage()     copies the plugin into data/plugins/.staging/<id>/plugin: from a local folder, from a git repository
                 (https only, the safe shallow clone of package_catalog.git_clone: no hooks, no submodules, no LFS,
                 no symbolic links, a size and time limit; the route clones only with the owner's confirmation), or
                 from an entry of a marketplace (a folder or a git repository with .claude-plugin/marketplace.json).
                 Only the regular files are copied (a symbolic link refuses the plugin); the preview (preview.py)
                 is made from the copy, which is the very folder that gets installed.
  2. install()   the owner confirms the preview with its digest: the staged folder moves to data/plugins/<name>/
                 and its record is written (registry.py) with its commands, agents and skills enabled and its hooks
                 and MCP servers NOT approved. An update is the same with replace=True: the old folder goes to the
                 trash, the approvals stay recorded but are bound to the old digest, so a changed plugin asks again.
Nothing of the plugin runs in either step. uninstall() moves the folder to the trash and removes the record.
"""

from __future__ import annotations

import logging
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import msg
from engine.integrations.plugins.preview import preview
from engine.storage.plugins import manifest as plugin_manifest
from engine.storage.plugins import registry as plugin_registry
from engine.storage.plugins.manifest import PluginError

logger = logging.getLogger(__name__)

SOURCE_FOLDER, SOURCE_GIT, SOURCE_MARKETPLACE, SOURCE_PACKAGE = "folder", "git", "marketplace", "package"
SOURCE_KINDS = (SOURCE_FOLDER, SOURCE_GIT, SOURCE_MARKETPLACE)
PREVIEW_TTL_S = 900
MAX_PENDING = 5
Cloner = Callable[..., None]                     # (url, target, timeout_s, max_bytes=...), package_catalog.git_clone


# --------------------------------------------------------------------------- #
# Copies and downloads
# --------------------------------------------------------------------------- #

def staging_dir(data_dir: Path) -> Path:
    return plugin_registry.plugins_dir(data_dir) / plugin_registry.STAGING


def copy_checked(source: Path, target: Path) -> None:
    """The regular files of `source` (walk(): no symbolic link, bounded) copied into the new folder `target`."""
    files = plugin_manifest.walk(source)
    target.mkdir(parents=True, exist_ok=False)
    for relative, path in files:
        destination = target.joinpath(*relative.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination, follow_symlinks=False)


def _new_slot(data_dir: Path) -> Path:
    slot = staging_dir(data_dir) / secrets.token_hex(8)
    slot.mkdir(parents=True)
    return slot


def _clone(settings: Any, url: str, target: Path, cloner: Cloner | None) -> None:
    from engine.integrations import package_catalog

    url = package_catalog.check_url(url)
    config = package_catalog.options(settings)
    limit = float(config.get("max_repo_mb") or 50) * 1024 * 1024
    (cloner or package_catalog.git_clone)(url, target, float(config.get("timeout_s") or 120), max_bytes=limit)
    if not target.is_dir():
        raise PluginError(msg("The repository could not be downloaded: {detail}", detail="empty"))


def _market_entry(root: Path, name: str) -> plugin_manifest.MarketplaceEntry:
    market = plugin_manifest.read_marketplace(root)
    entry = next((item for item in market.plugins if item.name == name), None)
    if entry is None:
        raise PluginError(msg("The marketplace lists no plugin named {name}", name=name[:80]))
    if entry.problem:
        raise PluginError(entry.problem)
    return entry


def _local_folder(location: str) -> Path:
    folder = Path(str(location or "")).expanduser()
    if not str(location or "").strip() or not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
        raise PluginError(msg("Folder not found"))
    return folder


def stage(settings: Any, data_dir: Path, kind: str, location: str, entry: str = "",
          cloner: Cloner | None = None) -> tuple[Path, dict[str, Any]]:
    """
    (the staged plugin folder, its source record) of a folder, a git URL or a marketplace entry; PluginError (or
    package_catalog.CatalogError for a download) says why it cannot be used. The caller removes the slot on error.
    """
    if kind not in SOURCE_KINDS:
        raise PluginError(msg("Unknown plugin source: {kind}", kind=str(kind)[:40]))
    slot = _new_slot(data_dir)
    plugin = slot / "plugin"
    try:
        source: dict[str, Any] = {"kind": kind, "location": str(location).strip(), "entry": entry}
        if kind == SOURCE_FOLDER:
            copy_checked(_local_folder(location), plugin)
        elif kind == SOURCE_GIT:
            _clone(settings, location, slot / "repo", cloner)
            copy_checked(slot / "repo", plugin)
        else:
            market = slot / "market"
            if str(location).strip().lower().startswith("https://"):
                _clone(settings, location, market, cloner)
            else:
                copy_checked(_local_folder(location), market)
            item = _market_entry(market, entry)
            if item.url:
                _clone(settings, item.url, slot / "repo", cloner)
                copy_checked(slot / "repo", plugin)
            else:
                copy_checked(plugin_manifest.inside(market, item.path), plugin)
        for leftover in ("repo", "market"):
            shutil.rmtree(slot / leftover, ignore_errors=True)
        return plugin, source
    except BaseException:
        shutil.rmtree(slot, ignore_errors=True)
        raise


def marketplace(settings: Any, data_dir: Path, location: str, cloner: Cloner | None = None) -> dict[str, Any]:
    """The plugins a marketplace lists (its folder or a clone, removed at once): {name, description, plugins}."""
    slot = _new_slot(data_dir)
    try:
        root = slot / "market"
        if str(location).strip().lower().startswith("https://"):
            _clone(settings, location, root, cloner)
        else:
            copy_checked(_local_folder(location), root)
        market = plugin_manifest.read_marketplace(root)
        return {"name": market.name, "description": market.description, "owner": market.owner,
                "location": str(location).strip(), "plugins": [entry.to_dict() for entry in market.plugins]}
    finally:
        shutil.rmtree(slot, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Previews waiting for the owner
# --------------------------------------------------------------------------- #

@dataclass
class _Pending:
    account: str
    folder: Path
    source: dict[str, Any]
    preview: dict[str, Any]
    created: float


class PluginPreviews:
    """Staged plugins waiting for the owner's confirmation: bound to the account, single use, PREVIEW_TTL_S."""

    def __init__(self):
        self._pending: dict[str, _Pending] = {}

    def _drop(self, key: str) -> None:
        pending = self._pending.pop(key, None)
        if pending is not None:
            shutil.rmtree(pending.folder.parent, ignore_errors=True)

    def add(self, account: str, folder: Path, source: dict[str, Any], shown: dict[str, Any]) -> str:
        now = time.monotonic()
        for key in [k for k, v in self._pending.items() if now - v.created > PREVIEW_TTL_S]:
            self._drop(key)
        while len(self._pending) >= MAX_PENDING:
            self._drop(min(self._pending, key=lambda k: self._pending[k].created))
        preview_id = secrets.token_urlsafe(16)
        self._pending[preview_id] = _Pending(account, folder, source, shown, now)
        return preview_id

    def take(self, preview_id: str, account: str) -> _Pending | None:
        pending = self._pending.get(preview_id or "")
        if pending is None or pending.account != account or time.monotonic() - pending.created > PREVIEW_TTL_S:
            return None
        del self._pending[preview_id]
        return pending

    def discard(self, pending: _Pending) -> None:
        shutil.rmtree(pending.folder.parent, ignore_errors=True)


def staged_preview(folder: Path, registry: plugin_registry.PluginRegistry) -> dict[str, Any]:
    """The preview of a staged folder, with the installed plugin of that name (to tell an update apart)."""
    shown = preview(folder)
    record = registry.get(shown["name"])
    shown["installed"] = ({"version": record.get("version", ""), "digest": record.get("digest", ""),
                           "same": record.get("digest") == shown["digest"]} if record else None)
    return shown


# --------------------------------------------------------------------------- #
# Install, update, remove
# --------------------------------------------------------------------------- #

def install(registry: plugin_registry.PluginRegistry, pending: _Pending, digest: str, trash: Any,
            replace: bool = False, enable: bool = True) -> dict[str, Any]:
    """
    Moves a confirmed staged plugin into place and records it (hooks and MCP servers not approved). PluginError when
    the digest is not the one previewed, the files changed since, or the name is taken and this is not an update.
    """
    now = plugin_manifest.digest(pending.folder)
    if not digest or digest != pending.preview["digest"] or now != digest:
        raise PluginError(msg("The plugin changed since its preview: preview it again"))
    name = pending.preview["name"]
    target = registry.folder(name)
    previous = registry.get(name)
    if (previous is not None or target.exists()) and not replace:
        raise PluginError(msg("A plugin named {name} is already installed: update it instead", name=name))
    if target.exists() and trash.keep(target, reason=f"plugin {name} replaced", source="plugins") is None:
        raise PluginError(msg("The installed copy of {name} could not be moved to the trash", name=name))
    target.parent.mkdir(parents=True, exist_ok=True)
    pending.folder.rename(target)
    shutil.rmtree(pending.folder.parent, ignore_errors=True)
    manifest = plugin_manifest.read_manifest(target)
    record = plugin_registry.new_record(manifest, pending.source, digest,
                                        previous.get("enabled", enable) if previous else enable)
    if previous is not None:
        record["consent"] = dict(previous.get("consent") or {})     # bound to the old digest: asked again on change
        record["installed_at"] = previous.get("installed_at")
    return registry.put(record)


def set_enabled(registry: plugin_registry.PluginRegistry, name: str, enabled: bool, digest: str = "") -> dict:
    """
    Enables or disables a plugin. A plugin whose files changed on disk is enabled again only with the digest of
    its files now (the owner read them again); its approvals stay bound to the old digest (asked again).
    """
    record = registry.get(name)
    if record is None:
        raise PluginError(msg("No plugin named {name}", name=name))
    status, now = plugin_registry.status_of(record, registry.folder(name))
    if not enabled:
        return registry.change(name, enabled=False)
    if status == plugin_registry.STATUS_MISSING:
        raise PluginError(msg("The files of the plugin {name} are missing", name=name))
    if status == plugin_registry.STATUS_CHANGED:
        if digest != now:
            raise PluginError(msg("The plugin changed since its preview: preview it again"))
        return registry.change(name, enabled=True, digest=now)
    return registry.change(name, enabled=True)


def set_consent(registry: plugin_registry.PluginRegistry, name: str, group: str, digest: str,
                approved: bool) -> dict:
    """The owner's answer for the hooks or the MCP servers of a plugin as its files are now (digest checked)."""
    record = registry.get(name)
    if record is None:
        raise PluginError(msg("No plugin named {name}", name=name))
    if group not in plugin_registry.GROUPS:
        raise PluginError(msg("Unknown plugin group: {group}", group=str(group)[:40]))
    status, now = plugin_registry.status_of(record, registry.folder(name))
    if approved and (status in (plugin_registry.STATUS_CHANGED, plugin_registry.STATUS_MISSING) or digest != now):
        raise PluginError(msg("The plugin changed since its preview: preview it again"))
    return registry.change(name, consent={group: now if approved else ""})


def uninstall(registry: plugin_registry.PluginRegistry, name: str, trash: Any) -> bool:
    """The plugin's folder to the trash and its record removed (False: no such plugin)."""
    record = registry.get(name)
    folder = registry.folder(name)
    if record is None and not folder.exists():
        return False
    if folder.exists() and trash.keep(folder, reason=f"plugin {name} uninstalled", source="plugins") is None:
        raise PluginError(msg("The installed copy of {name} could not be moved to the trash", name=name))
    registry.remove(name)
    return True


def rows(registry: plugin_registry.PluginRegistry) -> list[dict[str, Any]]:
    """Every installed plugin: its record, status, digest now, approvals in force and what it contains."""
    found = []
    for name, record in sorted(registry.load().items()):
        folder = registry.folder(name)
        status, now = plugin_registry.status_of(record, folder)
        try:
            contents = preview(folder) if status != plugin_registry.STATUS_MISSING else {}
            problem = ""
        except PluginError as exc:
            contents, problem = {}, str(exc)
        found.append({
            "name": name, "version": record.get("version", ""), "description": record.get("description", ""),
            "source": record.get("source") or {}, "installed_at": record.get("installed_at", ""),
            "updated_at": record.get("updated_at", ""), "enabled": bool(record.get("enabled")), "status": status,
            "digest": now, "problem": problem,
            "hooks_approved": plugin_registry.consented(record, plugin_registry.GROUP_HOOKS, now),
            "mcp_approved": plugin_registry.consented(record, plugin_registry.GROUP_MCP, now),
            **{key: contents.get(key, []) for key in ("commands", "agents", "skills", "hooks", "mcp_servers")},
        })
    return found
