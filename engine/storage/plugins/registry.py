"""
The installed plugins: data/plugins/<name>/ (the plugin's files) and data/plugins/registry.json (the records).

A record: {name, version, description, source {kind, location, entry}, installed_at, updated_at, digest, enabled,
consent {hooks, mcp}}. `digest` is the content digest the owner confirmed at install or update; `consent.hooks` /
`consent.mcp` hold the digest the owner approved that group for ("" = not approved). So:
  - nothing of a plugin is used when it is disabled, or when its files no longer have the confirmed digest
    (edited on disk: the owner confirms it again, its hooks and servers asked again too);
  - its commands, skills and agents are used once it is enabled (the install confirmation);
  - its hooks and MCP servers only when their group's consent equals the digest: a changed plugin asks again.
active_plugins() is what the loaders read; the digest of a folder is computed again only when a file changes.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.ids import utc_now_iso
from engine.storage.plugins import manifest as plugin_manifest
from engine.storage.plugins.manifest import PluginError

logger = logging.getLogger(__name__)

FOLDER = "plugins"
REGISTRY_FILE = "registry.json"
STAGING = ".staging"                       # downloads and copies waiting for the owner's confirmation
GROUP_HOOKS, GROUP_MCP = "hooks", "mcp"
GROUPS = (GROUP_HOOKS, GROUP_MCP)
STATUS_ACTIVE, STATUS_DISABLED, STATUS_CHANGED, STATUS_MISSING = "active", "disabled", "changed", "missing"
_LOCK = threading.Lock()
_DIGESTS: dict[str, tuple[tuple, str]] = {}          # folder -> (signature, digest)


# --------------------------------------------------------------------------- #
# Where they live
# --------------------------------------------------------------------------- #

def data_dir_of(settings: Any = None) -> Path:
    """CarlEgid's data folder: the given settings', else the engine's."""
    paths = getattr(settings, "paths", None)
    if paths is not None and getattr(paths, "data_dir", None):
        return Path(paths.data_dir)
    from engine.core.settings import get_settings
    return Path(get_settings().paths.data_dir)


def plugins_dir(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER


def current_digest(root: Path) -> str:
    """The folder's content digest ("" when it cannot be read), computed again only after a file changed."""
    key = str(root)
    stamp = plugin_manifest.signature(root)
    cached = _DIGESTS.get(key)
    if cached is not None and cached[0] == stamp and stamp:
        return cached[1]
    try:
        value = plugin_manifest.digest(root)
    except (OSError, PluginError) as exc:
        logger.info("Plugin folder %s not readable: %s", root, exc)
        value = ""
    if len(_DIGESTS) > 200:
        _DIGESTS.clear()
    _DIGESTS[key] = (stamp, value)
    return value


# --------------------------------------------------------------------------- #
# The records
# --------------------------------------------------------------------------- #

class PluginRegistry:
    """data/plugins/registry.json, written atomically under a lock."""

    def __init__(self, data_dir: Path):
        self.root = plugins_dir(data_dir)
        self.file = self.root / REGISTRY_FILE

    def folder(self, name: str) -> Path:
        if not plugin_manifest.NAME.match(name or ""):
            raise PluginError(f"invalid plugin name: {name!r}")
        return self.root / name

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        plugins = data.get("plugins") if isinstance(data, dict) else None
        return {name: record for name, record in (plugins or {}).items()
                if isinstance(record, dict) and plugin_manifest.NAME.match(name)}

    def get(self, name: str) -> dict[str, Any] | None:
        return self.load().get(name)

    def _save(self, plugins: dict[str, dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{REGISTRY_FILE}.", dir=self.root)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump({"plugins": plugins}, handle, ensure_ascii=False, indent=1)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.file)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def put(self, record: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            plugins = self.load()
            record = {**record, "updated_at": utc_now_iso()}
            record.setdefault("installed_at", record["updated_at"])
            plugins[record["name"]] = record
            self._save(plugins)
        return record

    def change(self, name: str, **fields: Any) -> dict[str, Any] | None:
        """Updates some fields of a record (consent: merged per group); None when there is no such plugin."""
        with _LOCK:
            plugins = self.load()
            record = plugins.get(name)
            if record is None:
                return None
            consent = {**(record.get("consent") or {}), **(fields.pop("consent", None) or {})}
            record.update(fields, consent=consent, updated_at=utc_now_iso())
            self._save(plugins)
        return record

    def remove(self, name: str) -> bool:
        with _LOCK:
            plugins = self.load()
            if plugins.pop(name, None) is None:
                return False
            self._save(plugins)
        return True


def new_record(manifest: dict[str, Any], source: dict[str, Any], digest: str, enabled: bool) -> dict[str, Any]:
    """The record of a plugin just confirmed by the owner: hooks and MCP servers not approved yet."""
    return {"name": manifest["name"], "version": manifest.get("version", ""),
            "description": manifest.get("description", ""), "source": dict(source), "digest": digest,
            "enabled": bool(enabled), "consent": {group: "" for group in GROUPS}}


def status_of(record: dict[str, Any], folder: Path) -> tuple[str, str]:
    """(status, the folder's digest now) of a record: active | disabled | changed | missing."""
    if not folder.is_dir() or folder.is_symlink():
        return STATUS_MISSING, ""
    now = current_digest(folder)
    if not now or now != record.get("digest"):
        return STATUS_CHANGED, now
    return (STATUS_ACTIVE if record.get("enabled") else STATUS_DISABLED), now


def consented(record: dict[str, Any], group: str, digest: str) -> bool:
    return bool(digest) and (record.get("consent") or {}).get(group) == digest


# --------------------------------------------------------------------------- #
# What the loaders read
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class ActivePlugin:
    name: str
    root: Path
    manifest: dict[str, Any] = field(default_factory=dict, hash=False, compare=False)
    hooks: bool = False                    # its hooks were approved for these exact files
    mcp: bool = False                      # its MCP servers were approved for these exact files

    def paths(self, kind: str) -> list[Path]:
        """Folders / files of its commands, agents or skills."""
        return plugin_manifest.component_paths(self.root, self.manifest, kind)


def active_plugins(settings: Any = None, data_dir: Path | None = None) -> list[ActivePlugin]:
    """The enabled plugins whose files still have the confirmed digest, by name ([] when none is installed)."""
    registry = PluginRegistry(Path(data_dir) if data_dir is not None else data_dir_of(settings))
    if not registry.file.is_file():
        return []
    found: list[ActivePlugin] = []
    for name, record in sorted(registry.load().items()):
        if not record.get("enabled"):
            continue
        folder = registry.root / name
        status, digest = status_of(record, folder)
        if status != STATUS_ACTIVE:
            continue
        try:
            manifest = plugin_manifest.read_manifest(folder)
        except PluginError as exc:
            logger.info("Plugin %s not used: %s", name, exc)
            continue
        if manifest["name"] != name:
            continue
        found.append(ActivePlugin(name, folder, manifest, consented(record, GROUP_HOOKS, digest),
                                  consented(record, GROUP_MCP, digest)))
    return found


def component_sources(kind: str, settings: Any = None) -> list[tuple[str, Path]]:
    """(plugin name, folder or file) of the commands / agents / skills of the active plugins; [] on any problem."""
    try:
        return [(plugin.name, path) for plugin in active_plugins(settings) for path in plugin.paths(kind)]
    except Exception as exc:                  # the plugins are a help: never break a turn
        logger.warning("Plugins not read: %s", exc)
        return []
