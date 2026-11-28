"""
Packages: one local file that bundles custom agents, recipes, prompts, skills and MCP connectors.

File format (a zip, "<name>.carlegid.zip")
  manifest.json            {"format": "carlegid-package", "version": 1, "name", "description", "created_at",
                            "items": [{"kind", "name", "path", "sha256", "description"}],
                            "requires": {"tools", "mcp_servers", "files", "permissions", "network"}}
  items/<kind>/<name><ext> the content of each item: agent .md, recipe .yaml, prompt .md, skill .md/.py,
                           mcp .json (catalog template + the values that are not secret), skill_folder .json (a
                           portable SKILL.md folder: {"name", "description", "files": {relative path: text}}),
                           command .md (a Claude Code command file), hook .json (a Claude Code "hooks" block): both
                           installed into a plugin of the package (plugin_items.py), its hooks run only once the
                           owner approves them in Settings > Plugins

Export
  The owner picks the items. Secrets never leave: MCP secret fields, credentials files and inline env values are
  dropped (the manifest says which values the receiver must type), text items pass through the secret redaction,
  and the finished package is scanned once more: any remaining secret refuses the export.

Import (review first, nothing runs at install)
  inspect()  reads the file in memory only: size, entry count, per-file and total uncompressed size and compression
             ratio limits (zip bombs), no absolute paths / ".." / backslashes / symlinks / encrypted or duplicate
             entries, only the files the manifest lists, each with its sha256. The review shows every item (its
             content, where it would be installed, conflicts) and what the package needs, declared by the manifest
             AND detected from the content (a package declaring less than it contains is flagged).
  install()  the items the owner selected, through the handler of their kind: files written under fixed folders with
             names that passed the name pattern; MCP connectors are added DISABLED with permission "ask" (they start
             only when the owner types their secrets and enables them); skills are stored, never executed; skill
             folders are written as new folders under ~/.agents/skills (their scripts are never run at install).

Kinds are pluggable (HANDLERS): skill and mcp use the existing stores; agent, recipe and prompt are folder kinds
(FolderHandler) that install files into the documented folders and can be replaced by the owners of those features.
Packages arrive as local files, or from the catalog of a git repository (engine/integrations/package_catalog.py: a
download the owner confirms, then this same review and install).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, handlers, build, installing. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import hashlib
import io
import json
import re
import stat
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from engine.coding.verification.security.secret_scan import redact_secrets, scan_secrets
from engine.core.i18n import msg
from engine.integrations.mcp_catalog import NAME_PATTERN as MCP_NAME_PATTERN
from engine.integrations.mcp_catalog import build_config, catalog_entry
from engine.security.guards.url_guard import static_problem

from engine.integrations.packages.common import (
    FORMAT,
    ITEM_NAME,
    MANIFEST,
    MAX_ITEM_BYTES,
    MAX_PACKAGE_BYTES,
    MAX_RATIO,
    MAX_REVIEWS,
    MAX_TOTAL_BYTES,
    PREVIEW_CHARS,
    PackageError,
    RATIO_FROM_BYTES,
    REVIEW_TTL_S,
    VERSION,
    _as_list,
    _data_dir,
    _empty_requires,
    _frontmatter,
    _requires_of_text,
    _safe_member_name,
    item_name,
)
from engine.integrations.packages.handlers import (
    FolderHandler,
    HANDLERS,
    KINDS,
    KindHandler,
    McpHandler,
    SavedPromptHandler,
    SkillFolderHandler,
    SkillHandler,
    _json_object,
    _template_values,
)
from engine.integrations.packages.build import (
    _sorted_requires,
    build_package,
    exportable,
    read_package,
    register_handler,
)
from engine.integrations.packages.installing import (
    PackageReviews,
    _PendingReview,
    install,
    review,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "MAX_ENTRIES": "common",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
