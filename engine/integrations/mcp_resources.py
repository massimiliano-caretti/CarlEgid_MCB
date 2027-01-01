"""
I213 M4: the minimal `resources` capability of `carlegid mcp-serve`: the results of the fine-tuning runs, and nothing
else, so a client can open the resource links finetune_read status returns.

  listed()   resources/list: every run's results (engine/domains/science/mlresearch/training/run_results.py), newest
             run first, at most MAX_LISTED; uri, name, title, mimeType, size
  read()     resources/read of ONE of those results: the uri must be a file:// path that, resolved (symlinks
             followed), is one of the results of a run folder under the runs root (data/training/lora/<run>/): the
             run folders are where every result lives, so the session's --folder never widens it (a result is never
             "any file under --folder": read_file is that tool, with its permissions). Anything else - another file, a path outside,
             a run that does not exist - is "not found" (the CLI answers JSON-RPC -32602, 2025-11-25 server/resources
             "Resource not found"). A text result comes back as text; the loss chart (PNG, at most BLOB_MAX) as a blob;
             the adapter folder as a JSON listing of its files with their sizes; model weights (GGUF, safetensors...)
             are never sent, not even as a blob: the answer says where the file is.

Owner only (the routes), and read-only: nothing is written, nothing starts. Every read is logged (agent label "mcp").
With the "finetuning" feature off (engine/core/features.py) there is no result: the list is empty, every read "not
found".
"""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)
MAX_LISTED = 200


class ResourceNotFound(LookupError):
    """resources/read of something that is not one of the results (the CLI: -32602)."""


def _serving(services: SettingsView) -> bool:
    from engine.core.features import active

    return "finetuning" in active(services.settings)


def _root(services: SettingsView) -> Path:
    from engine.domains.science.mlresearch.training import run_record

    return run_record.runs_root(services.settings).resolve()


def listed(services: SettingsView) -> list[dict[str, Any]]:
    from engine.domains.science.mlresearch.training import run_results

    if not _serving(services):
        return []
    root = _root(services)
    if not root.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for run_dir in sorted((path for path in root.iterdir() if path.is_dir()), reverse=True):
        for item in run_results.results(run_dir):
            found.append({key: item[key] for key in ("uri", "name", "title", "mimeType", "size")})
            if len(found) >= MAX_LISTED:
                return found
    return found


def _path_of(uri: str) -> Path:
    parsed = urlparse(str(uri or ""))
    if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
        raise ResourceNotFound(f"Resource not found: {uri} (only file:// results of the fine-tuning runs)")
    return Path(unquote(parsed.path))


def _allowed(services: SettingsView, path: Path) -> Path:
    """The run folder holding `path` when `path` is one of its results (module docstring)."""
    from engine.domains.science.mlresearch.training import run_results

    if not _serving(services):
        raise ResourceNotFound(f"Resource not found: {path} (the fine-tuning feature is off)")
    root = _root(services)
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise ResourceNotFound(f"Resource not found: {path} (not a result of a fine-tuning run)")
    run_dir = root / resolved.relative_to(root).parts[0]
    if not run_dir.is_dir() or resolved not in run_results.result_paths(run_dir):
        raise ResourceNotFound(f"Resource not found: {path} (not a result of a fine-tuning run)")
    return run_dir


def read(services: SettingsView, uri: str) -> list[dict[str, Any]]:
    """The `contents` of resources/read (module docstring); ResourceNotFound otherwise."""
    from engine.domains.science.mlresearch.training import run_results

    path = _path_of(uri)
    _allowed(services, path)
    resolved = path.resolve()
    mime = run_results.mime_of(resolved)
    logger.info("MCP resources/read %s (agent mcp)", resolved)
    if resolved.is_dir():
        entries = [{"name": str(item.relative_to(resolved)), "size": item.stat().st_size}
                   for item in sorted(resolved.rglob("*")) if item.is_file() and not item.is_symlink()]
        return [{"uri": uri, "mimeType": "application/json",
                 "text": json.dumps({"folder": str(resolved), "files": entries}, ensure_ascii=False)}]
    if run_results.is_weights(resolved):
        return [{"uri": uri, "mimeType": "text/plain",
                 "text": f"Model weights are not sent over MCP ({resolved.stat().st_size} bytes): open {resolved}"}]
    if mime in run_results.TEXT_TYPES:
        return [{"uri": uri, "mimeType": mime, "text": resolved.read_text(encoding="utf-8", errors="replace")}]
    size = resolved.stat().st_size
    if size > run_results.BLOB_MAX:
        return [{"uri": uri, "mimeType": "text/plain", "text": f"Too large to send ({size} bytes): open {resolved}"}]
    return [{"uri": uri, "mimeType": mime, "blob": base64.b64encode(resolved.read_bytes()).decode("ascii")}]
