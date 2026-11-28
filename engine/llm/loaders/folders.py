"""
The Hugging Face folders of the models folder (paths.models_dir, one level down), read once per folder change.

    ModelFolders.scan()          every model folder with safetensors (hf_folder.inspect), from the cache when the folder
                                 and its output folder have not changed (one stat each)
    ModelFolders.model_infos()   with model_folders.scan on: the chat folders not converted yet as "convertible"
                                 entries of the model list (an extra source of the registry; the owner converts them
                                 from the menu or Settings > Models). Off: nothing, the list exactly as before

A convertible entry is never a chat model (runs_locally is False): it is offered like an importable GGUF.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from engine.core.service_views import ModelAccess
from engine.llm.loaders.hf_folder import HfFolder, OUTPUT_SUFFIX, folder_stamp, inspect

logger = logging.getLogger(__name__)

CONVERTIBLE_SOURCE = "convertible"
NAME_TAG = ":hf"


def entry_name(folder: HfFolder) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", folder.name.lower()).strip("-") + NAME_TAG


def _size_label(parameters: int) -> str:
    return f"{parameters / 1e9:.1f}B" if parameters >= 1e8 else (f"{parameters / 1e6:.0f}M" if parameters else "")


class ModelFolders:
    def __init__(self, models_dir: Path, listed: bool = False):
        self.models_dir = Path(models_dir)
        self.listed = listed                       # model_folders.scan: the convertible entries in the model list
        self._cache: dict[str, tuple[tuple, HfFolder | None]] = {}
        self._found: list[HfFolder] = []

    def scan(self) -> list[HfFolder]:
        found: list[HfFolder] = []
        seen: set[str] = set()
        try:
            entries = sorted(os.scandir(self.models_dir), key=lambda item: item.name)
        except OSError:
            entries = []
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith(".") or entry.name.endswith(OUTPUT_SUFFIX):
                continue
            folder = Path(entry.path)
            seen.add(entry.path)
            stamp = folder_stamp(folder)
            cached = self._cache.get(entry.path)
            if cached is None or cached[0] != stamp:
                try:
                    cached = (stamp, inspect(folder))
                except OSError as exc:              # an unreadable folder never breaks the list
                    logger.debug("Model folder %s not read: %s", folder, exc)
                    cached = (stamp, None)
                self._cache[entry.path] = cached
            if cached[1] is not None:
                found.append(cached[1])
        for gone in set(self._cache) - seen:
            self._cache.pop(gone, None)
        self._found = found
        return found

    async def refresh(self) -> None:
        """A refresh hook of the model registry: the scan off the event loop."""
        await asyncio.to_thread(self.scan)

    def folder(self, name: str) -> HfFolder | None:
        """A scanned folder by its folder name or its menu name (scanned again when not known yet)."""
        for found in self._found or self.scan():
            if name in (found.name, entry_name(found)):
                return found
        return None

    def model_infos(self) -> list:
        if not self.listed:
            return []
        from engine.llm.catalogue.model_registry import ModelInfo

        return [ModelInfo(name=entry_name(found), source=CONVERTIBLE_SOURCE, size_bytes=found.weights_bytes,
                          family=found.model_type or None, parameter_size=_size_label(found.parameter_count) or None,
                          quantization=found.dtype or None, architecture=found.architecture or None,
                          gguf_path=found.path)
                for found in self._found if found.chat and not found.converted and not found.mlx_quantized]


def folders_of(services: ModelAccess) -> ModelFolders:
    """The engine's ModelFolders (made on first use: nothing at start-up unless model_folders.scan is on)."""
    found = getattr(services, "model_folders", None)
    if found is None:
        settings = services.settings
        found = ModelFolders(Path(settings.paths.models_dir), listed=False)
        try:
            services.model_folders = found
        except AttributeError:                      # a read-only stand-in: made again next time
            pass
    return found


def attach_model_folders(services: ModelAccess) -> ModelFolders | None:
    """model_folders.scan on: the convertible folders join the model list (an extra source and a refresh hook)."""
    config = getattr(services.settings, "model_folders", None)
    if not getattr(config, "scan", False):
        return None
    folders = ModelFolders(Path(services.settings.paths.models_dir), listed=True)
    services.model_folders = folders
    services.models.extra_sources.append(folders.model_infos)
    services.models.refresh_hooks.append(folders.refresh)
    return folders


__all__ = ["CONVERTIBLE_SOURCE", "ModelFolders", "attach_model_folders", "entry_name", "folders_of"]
