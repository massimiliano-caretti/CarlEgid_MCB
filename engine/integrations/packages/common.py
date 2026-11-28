"""CarlEgid packages: names, front matter and the requirements of an item."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

from engine.core.service_views import SettingsView



FORMAT = "carlegid-package"
VERSION = 1
MANIFEST = "manifest.json"
ITEM_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_PACKAGE_BYTES = 5 * 1024 * 1024          # the file as uploaded
MAX_ENTRIES = 300
MAX_ITEM_BYTES = 1024 * 1024                 # one item, uncompressed
MAX_TOTAL_BYTES = 16 * 1024 * 1024           # every item, uncompressed
MAX_RATIO = 50                               # uncompressed / compressed, for entries above RATIO_FROM_BYTES
RATIO_FROM_BYTES = 64 * 1024
REVIEW_TTL_S = 900
MAX_REVIEWS = 10
PREVIEW_CHARS = 20000


class PackageError(ValueError):
    """The package cannot be exported, read or installed; the message says why."""


def item_name(text: str) -> str:
    """A safe item name from any text (lowercase letters, digits, '-' and '_')."""
    return re.sub(r"[^a-z0-9_-]+", "-", (text or "").lower()).strip("-_")[:64] or "item"


def _frontmatter(text: str) -> dict[str, Any]:
    """The YAML frontmatter of a Markdown file ({} when absent or invalid)."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text or "", re.S)
    if not match:
        return {}
    try:
        import yaml
        data = yaml.safe_load(match.group(1))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, list):
        return [str(part).strip() for part in value if str(part).strip()]
    return []


def _requires_of_text(text: str) -> dict[str, set[str]]:
    """What an agent / recipe / prompt text asks for: tools of its frontmatter, MCP servers of mcp__ tool names."""
    meta = _frontmatter(text)
    tools = set(_as_list(meta.get("tools")))
    servers = {m.group(1) for m in re.finditer(r"\bmcp__([A-Za-z0-9_-]+?)__", text or "")}
    for extension in meta.get("extensions") or []:          # goose-style recipes
        if isinstance(extension, dict) and extension.get("name"):
            servers.add(str(extension["name"]))
    return {"tools": tools, "mcp_servers": servers}


def _empty_requires() -> dict[str, set[str]]:
    return {"tools": set(), "mcp_servers": set(), "files": set(), "permissions": set(), "network": set()}


def _data_dir(services: SettingsView) -> Path:
    return Path(services.settings.paths.data_dir)


# --------------------------------------------------------------------------- #
# Import: safe reading, review, install
# --------------------------------------------------------------------------- #

def _safe_member_name(name: str) -> bool:
    if not name or "\\" in name or name.startswith("/") or ":" in name or "\x00" in name:
        return False
    parts = PurePosixPath(name).parts
    return all(part not in ("", ".", "..") for part in parts) and "/".join(parts) == name
