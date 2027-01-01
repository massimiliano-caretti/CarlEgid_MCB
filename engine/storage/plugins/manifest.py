"""
Reading a plugin folder of Claude Code's format, and the marketplace file that lists plugins.

Every path a manifest names is relative to the plugin ("./commands/extra"), never absolute, never with "..", a
backslash or a NUL; a symbolic link anywhere in the folder refuses the whole plugin (it could point outside), as does
a folder over the size or file-count limits. The digest is the sha256 of every file's relative path and bytes in
order: any change of any file gives another digest (the consent of registry.py is bound to it).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from engine.core.i18n import msg

PLUGIN_DIR = ".claude-plugin"
MANIFEST_FILE = f"{PLUGIN_DIR}/plugin.json"
MARKETPLACE_FILE = f"{PLUGIN_DIR}/marketplace.json"
HOOKS_FILE = "hooks/hooks.json"
MCP_FILE = ".mcp.json"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
SKIPPED_DIRS = (".git",)                  # a clone's history: never copied, never hashed
MAX_FILES = 1000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
MAX_JSON_BYTES = 256 * 1024
MAX_DEPTH = 12
MAX_LISTED = 200                          # marketplace entries read
ROOT_VARIABLE = "${CLAUDE_PLUGIN_ROOT}"   # the plugin's folder, in hook commands and MCP server commands
COMPONENTS = {"commands": "commands", "agents": "agents", "skills": "skills"}


class PluginError(ValueError):
    """The plugin or marketplace cannot be used; the message (msg()) says why."""


# --------------------------------------------------------------------------- #
# Paths and files
# --------------------------------------------------------------------------- #

def safe_relative(value: Any) -> PurePosixPath:
    """A path a manifest names, relative to the plugin ("./x", "x/y"); PluginError when it could leave it."""
    text = str(value or "").strip()
    pure = PurePosixPath(text)
    if (not text or "\\" in text or "\x00" in text or pure.is_absolute() or ".." in pure.parts
            or re.match(r"^[A-Za-z]:", text)):
        raise PluginError(msg("A path of the plugin leaves its folder: {path}", path=text[:200]))
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts:
        raise PluginError(msg("A path of the plugin leaves its folder: {path}", path=text[:200]))
    return PurePosixPath(*parts)


def walk(root: Path) -> list[tuple[str, Path]]:
    """
    (relative posix path, path) of every regular file, sorted; PluginError on a symbolic link, a special file, too
    many files, too deep a tree or too many bytes. The top-level .git folder is left out.
    """
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise PluginError(msg("Not a plugin folder: {path}", path=str(root)))
    found: list[tuple[str, Path]] = []
    total = 0
    for folder, dirs, files in os.walk(root):
        relative_folder = Path(folder).relative_to(root)
        if len(relative_folder.parts) > MAX_DEPTH:
            raise PluginError(msg("The plugin folder is too deep: {path}", path=str(relative_folder)))
        if not relative_folder.parts:
            dirs[:] = [name for name in dirs if name not in SKIPPED_DIRS]
        for name in sorted(dirs + files):
            path = Path(folder) / name
            mode = path.lstat().st_mode
            relative = (relative_folder / name).as_posix()
            if stat.S_ISLNK(mode):
                raise PluginError(msg("The plugin contains a symbolic link, refused: {path}", path=relative))
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                raise PluginError(msg("The plugin contains a special file, refused: {path}", path=relative))
            size = path.lstat().st_size
            total += size
            if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                raise PluginError(msg("The plugin is larger than {size} MB", size=MAX_TOTAL_BYTES // (1024 * 1024)))
            found.append((relative, path))
            if len(found) > MAX_FILES:
                raise PluginError(msg("The plugin has more than {count} files", count=MAX_FILES))
    return sorted(found)


def signature(root: Path) -> tuple:
    """A cheap identity of the folder's files (path, size, mtime): the digest is computed again only when it changes."""
    try:
        return tuple((relative, path.stat().st_size, path.stat().st_mtime_ns) for relative, path in walk(root))
    except (OSError, PluginError):
        return ()


def digest(root: Path) -> str:
    """sha256 of every file's relative path and content, in order (PluginError as walk())."""
    hasher = hashlib.sha256()
    for relative, path in walk(root):
        hasher.update(relative.encode("utf-8") + b"\x00")
        hasher.update(hashlib.sha256(path.read_bytes()).digest())
    return hasher.hexdigest()


def read_json(path: Path, label: str) -> Any:
    """A JSON file of the plugin (bounded); PluginError when missing, too large or malformed."""
    try:
        if path.is_symlink() or not path.is_file():
            raise PluginError(msg("{file} is missing", file=label))
        if path.stat().st_size > MAX_JSON_BYTES:
            raise PluginError(msg("{file} is too large", file=label))
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PluginError(msg("{file} is not valid JSON: {problem}", file=label, problem=str(exc)[:200])) from exc
    except OSError as exc:
        raise PluginError(msg("{file} is not readable: {problem}", file=label, problem=str(exc)[:200])) from exc


def inside(root: Path, relative: Any) -> Path:
    """The path a manifest names, checked to stay in the plugin folder (also after resolving)."""
    path = Path(root).joinpath(*safe_relative(relative).parts)
    try:
        if not path.resolve().is_relative_to(Path(root).resolve()):
            raise PluginError(msg("A path of the plugin leaves its folder: {path}", path=str(relative)[:200]))
    except OSError as exc:
        raise PluginError(msg("A path of the plugin leaves its folder: {path}", path=str(relative)[:200])) from exc
    return path


# --------------------------------------------------------------------------- #
# plugin.json
# --------------------------------------------------------------------------- #

def _text(value: Any, limit: int) -> str:
    if isinstance(value, dict):                  # author: {"name", "email", "url"}
        value = " ".join(str(value.get(key) or "") for key in ("name", "email") if value.get(key))
    return " ".join(str(value or "").split())[:limit] if isinstance(value, (str, int, float, dict)) else ""


def read_manifest(root: Path) -> dict[str, Any]:
    """The checked fields of .claude-plugin/plugin.json; PluginError when it is missing or unusable."""
    data = read_json(Path(root) / MANIFEST_FILE, MANIFEST_FILE)
    if not isinstance(data, dict):
        raise PluginError(msg("{file} is not a JSON object", file=MANIFEST_FILE))
    name = str(data.get("name") or "").strip()
    if not NAME.match(name):
        raise PluginError(msg("The plugin name must be lowercase letters, digits, '-' and '_': {name}", name=name[:80]))
    manifest = {"name": name, "version": _text(data.get("version"), 40),
                "description": _text(data.get("description"), 1000), "author": _text(data.get("author"), 200),
                "homepage": _text(data.get("homepage"), 300), "license": _text(data.get("license"), 60)}
    for key in (*COMPONENTS, "hooks", "mcpServers"):         # custom component paths, checked here
        value = data.get(key)
        if value is None:
            continue
        if isinstance(value, dict) and key in ("hooks", "mcpServers"):
            manifest[key] = value                            # inline configuration
            continue
        paths = [value] if isinstance(value, str) else value if isinstance(value, list) else None
        if paths is None or not all(isinstance(item, str) for item in paths):
            raise PluginError(msg("{file}: \"{key}\" must be a path or a list of paths", file=MANIFEST_FILE, key=key))
        manifest[key] = [inside(root, item).relative_to(root).as_posix() for item in paths[:20]]
    return manifest


def component_paths(root: Path, manifest: dict[str, Any], kind: str) -> list[Path]:
    """The folders (or single .md files) of commands / agents / skills: the default folder, then the manifest's."""
    paths = [Path(root) / COMPONENTS[kind]]
    paths += [Path(root) / relative for relative in manifest.get(kind) or [] if isinstance(manifest.get(kind), list)]
    unique: list[Path] = []
    for path in paths:
        if path.exists() and path not in unique:
            unique.append(path)
    return unique


def hooks_block(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """The plugin's Claude Code "hooks" block (hooks/hooks.json, the manifest's file or inline), merged per event."""
    sources: list[Any] = []
    if (Path(root) / HOOKS_FILE).is_file():
        sources.append(read_json(Path(root) / HOOKS_FILE, HOOKS_FILE))
    value = manifest.get("hooks")
    if isinstance(value, dict):
        sources.append(value)
    for relative in value if isinstance(value, list) else []:
        if relative != HOOKS_FILE:
            sources.append(read_json(Path(root) / relative, relative))
    merged: dict[str, list] = {}
    for data in sources:
        block = data.get("hooks") if isinstance(data, dict) and isinstance(data.get("hooks"), dict) else data
        if not isinstance(block, dict):
            raise PluginError(msg("{file} is not a JSON object", file=HOOKS_FILE))
        for event, groups in block.items():
            if isinstance(groups, list):
                merged.setdefault(str(event), []).extend(group for group in groups if isinstance(group, dict))
    return merged


def mcp_block(root: Path, manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The plugin's MCP servers ({name: config} of .mcp.json, the manifest's file or inline)."""
    sources: list[Any] = []
    if (Path(root) / MCP_FILE).is_file():
        sources.append(read_json(Path(root) / MCP_FILE, MCP_FILE))
    value = manifest.get("mcpServers")
    if isinstance(value, dict):
        sources.append(value)
    for relative in value if isinstance(value, list) else []:
        if relative != MCP_FILE:
            sources.append(read_json(Path(root) / relative, relative))
    servers: dict[str, dict[str, Any]] = {}
    for data in sources:
        block = data.get("mcpServers") if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict) else data
        if not isinstance(block, dict):
            raise PluginError(msg("{file} is not a JSON object", file=MCP_FILE))
        servers.update({str(name): config for name, config in block.items() if isinstance(config, dict)})
    return servers


def with_root(text: str, root: Path) -> str:
    """${CLAUDE_PLUGIN_ROOT} (and $CLAUDE_PLUGIN_ROOT) replaced by the plugin's folder."""
    return str(text).replace(ROOT_VARIABLE, str(root)).replace("$CLAUDE_PLUGIN_ROOT", str(root))


# --------------------------------------------------------------------------- #
# marketplace.json
# --------------------------------------------------------------------------- #

@dataclass
class MarketplaceEntry:
    name: str
    description: str = ""
    version: str = ""
    path: str = ""                         # a folder of the marketplace (relative), or
    url: str = ""                          # a git repository of its own (https)
    problem: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "version": self.version, "path": self.path,
                "url": self.url, "problem": self.problem}


@dataclass
class Marketplace:
    name: str
    description: str = ""
    owner: str = ""
    plugins: list[MarketplaceEntry] = field(default_factory=list)


def _entry_source(source: Any, plugin_root: str) -> tuple[str, str]:
    """(relative path, git url) of a marketplace entry's "source"; PluginError for a kind not supported."""
    if isinstance(source, str) and not re.match(r"^[a-z][a-z0-9+.-]*://", source):
        base = PurePosixPath(*safe_relative(plugin_root).parts) if plugin_root and not source.startswith("./") \
            else PurePosixPath()
        return (base / safe_relative(source)).as_posix(), ""
    if isinstance(source, str):
        return "", source
    if isinstance(source, dict):
        kind = str(source.get("source") or "")
        if kind == "github" and re.fullmatch(r"[\w.-]+/[\w.-]+", str(source.get("repo") or "")):
            return "", f"https://github.com/{source['repo']}.git"
        if kind in ("url", "git") and isinstance(source.get("url"), str):
            return "", source["url"]
    raise PluginError(msg("Unsupported plugin source in the marketplace"))


def read_marketplace(root: Path) -> Marketplace:
    """The plugins a marketplace lists; an entry that cannot be used keeps its problem (shown, not installable)."""
    data = read_json(Path(root) / MARKETPLACE_FILE, MARKETPLACE_FILE)
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), list):
        raise PluginError(msg("{file} has no \"plugins\" list", file=MARKETPLACE_FILE))
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    plugin_root = str(metadata.get("pluginRoot") or "")
    market = Marketplace(_text(data.get("name"), 80), _text(metadata.get("description") or data.get("description"), 500),
                         _text(data.get("owner"), 200))
    for raw in data["plugins"][:MAX_LISTED]:
        if not isinstance(raw, dict):
            continue
        entry = MarketplaceEntry(_text(raw.get("name"), 80), _text(raw.get("description"), 500),
                                 _text(raw.get("version"), 40))
        try:
            if not NAME.match(entry.name):
                raise PluginError(msg("The plugin name must be lowercase letters, digits, '-' and '_': {name}",
                                      name=entry.name))
            entry.path, entry.url = _entry_source(raw.get("source"), plugin_root)
        except PluginError as exc:
            entry.problem = str(exc)
        market.plugins.append(entry)
    return market
