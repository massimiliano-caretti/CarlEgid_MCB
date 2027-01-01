"""Registered steered models, their folders and directions, and the live scale of the chat slider."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

from engine.core.i18n import msg
from engine.llm.activation_steering.directions import SUFFIXES, DirectionFileError, LayerSpecError, check_size, parse_layers, read_metadata
from engine.llm.activation_steering.model_files import ModelFolder, ModelFolderError, read_model_folder

from engine.llm.activation_steering.backend.models import SCALE_LIMIT, SteeredModel, logger, model_name, steered_name


def _stored_name(raw: dict) -> str:
    """The listed name of a stored entry (the same rule as SteeredModel.from_dict)."""
    return model_name(str(raw.get("name") or Path(str(raw.get("path") or "")).name), str(raw.get("direction") or ""))


class RegistryMixin:
    """The steered models of the owner (steering_models.json) and their live scales; state set in SteeringBackend.__init__."""

    # ------------------------------------------------------------------ #
    # Registered models
    # ------------------------------------------------------------------ #

    @property
    def directions_dir(self) -> Path:
        configured = getattr(self._settings, "directions_dir", "") or ""
        return Path(os.path.expanduser(configured)) if configured else self._data_dir / "steering"

    def _load_store(self) -> list[dict]:
        try:
            data = json.loads(self._store_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            # The next save writes the list it read: the registered models are kept aside first, never lost
            from engine.core.atomic_write import keep_unreadable
            keep_unreadable(self._store_file, exc)
            return []
        models = data.get("models") if isinstance(data, dict) else None
        return [model for model in models if isinstance(model, dict)] if isinstance(models, list) else []

    def _reload_models(self) -> None:
        models: dict[str, SteeredModel] = {}
        for source in (list(getattr(self._settings, "models", None) or []), self._load_store()):
            for raw in source:
                try:
                    item = SteeredModel.from_dict(raw)
                    models[item.name] = item
                except (TypeError, ValueError) as exc:
                    logger.warning("Ignored steered model %r: %s", raw, exc)
        self._models = models
        # A plain model (no direction) was listed as '<name>:steered' before G:001.0620: that old name still reaches
        # it, so a conversation or a setting that names it keeps working (FEAT-3)
        self._aliases = {steered_name(name): name for name, item in models.items()
                         if not item.direction and steered_name(name) not in models}

    def _resolve(self, name: str) -> str:
        """The registered name of a model name (an old '<name>:steered' of a plain model gives '<name>')."""
        return name if name in self._models else self._aliases.get(name, name)

    def models(self) -> list[SteeredModel]:
        return list(self._models.values())

    def get(self, name: str) -> SteeredModel | None:
        return self._models.get(self._resolve(name))

    def handles(self, model: str, messages: list[dict] | None = None) -> bool:
        """Cheap synchronous check used by OllamaClient: only registered steered models (and their old names)."""
        return self._resolve(model) in self._models

    def folder(self, path: str, refresh: bool = False) -> ModelFolder:
        """config.json & co. of the model folder (cached); raises ModelFolderError."""
        if refresh or path not in self._folders:
            try:
                self._folders[path] = read_model_folder(path)
            except ModelFolderError as exc:
                self._folders[path] = str(exc)
        cached = self._folders[path]
        if isinstance(cached, str):
            raise ModelFolderError(cached)
        return cached

    def validate(self, item: SteeredModel) -> ModelFolder:
        """Model folder readable, direction file of the right shape and layers in range, else a clear ValueError."""
        try:
            folder = self.folder(item.path, refresh=True)
        except ModelFolderError as exc:
            raise ValueError(msg("Invalid model folder: {error}", error=exc)) from exc
        if item.direction:
            try:
                check_size(os.path.expanduser(item.direction), folder.n_layers, folder.hidden)
            except DirectionFileError as exc:
                raise ValueError(msg("Invalid direction file: {error}", error=exc)) from exc
        try:
            parse_layers(item.layers, folder.n_layers)
        except LayerSpecError as exc:
            raise ValueError(msg("Invalid layers: {error}", error=exc)) from exc
        return folder

    def _write_store(self, models: list[dict]) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        from engine.core.atomic_write import atomic_write

        atomic_write(self._store_file, json.dumps({"models": models}, indent=1))      # never half-written

    async def save_model(self, data: dict, previous_name: str | None = None) -> SteeredModel:
        item = SteeredModel.from_dict(data)
        self.validate(item)
        previous = self._resolve(previous_name) if previous_name else None
        stored = [m for m in self._load_store() if _stored_name(m) not in {item.name, previous_name, previous}]
        self._write_store(stored + [item.to_dict()])
        if self._worker_model in {item.name, previous_name, previous}:
            async with self._generation_lock, self._lock:     # after the answer being written, if any
                await self._stop_worker()                     # the next answer loads the new configuration
        self._live.pop(item.name, None)
        self._reload_models()
        return self._models[item.name]

    async def delete_model(self, name: str) -> bool:
        name = self._resolve(name)
        stored = self._load_store()
        kept = [m for m in stored if _stored_name(m) != name]
        if len(kept) == len(stored):
            return False
        self._write_store(kept)
        if self._worker_model == name:
            async with self._generation_lock, self._lock:
                await self._stop_worker()
        self._live.pop(name, None)
        self._reload_models()
        return True

    def model_infos(self) -> list:
        """ModelInfo entries for the model registry (source "steered"); unreadable folders are left out."""
        from engine.llm.catalogue.model_registry import ModelInfo
        infos = []
        for item in self._models.values():
            try:
                folder = self.folder(item.path)
            except ModelFolderError:
                continue
            capabilities = (["tools"] if folder.has_tools else []) + (["thinking"] if folder.has_thinking else [])
            context = min(item.max_context, folder.context_length) if folder.context_length else item.max_context
            infos.append(ModelInfo(
                name=item.name, source="steered", capabilities=capabilities, context_length=context,
                size_bytes=folder.weight_bytes, family=folder.model_type or None,
                parameter_size=f"{folder.parameter_count() / 1e9:.1f}B",     # by dtype, not always bf16 (review 2026-10-29)
                quantization=item.quantization if item.quantization != "none" else (folder.torch_dtype or None)))
        return infos

    def list_directions(self) -> list[dict]:
        """The direction files (.f32, .npy, .safetensors) of the directions folder (+ the builder's metadata)."""
        folder = self.directions_dir
        files = sorted(f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in SUFFIXES) if folder.is_dir() else []
        return [{"path": str(f), "name": f.name, "size": f.stat().st_size, "metadata": read_metadata(f)} for f in files]

    # ------------------------------------------------------------------ #
    # Live scale (chat toolbar slider, like ds4's /steer F)
    # ------------------------------------------------------------------ #

    def scales(self, name: str) -> dict:
        name = self._resolve(name)
        item = self._models.get(name)
        if not item:
            return {}
        live = self._live.get(name, {})
        return {"ffn": live.get("ffn", item.ffn_scale), "attn": live.get("attn", item.attn_scale),
                "default_ffn": item.ffn_scale, "default_attn": item.attn_scale, "steered": bool(item.direction)}

    async def set_live_scale(self, name: str, ffn: float | None = None, attn: float | None = None,
                             reset: bool = False) -> dict:
        """New scale for the model: applied from the next token of a running answer, and to the next answers."""
        name = self._resolve(name)
        if name not in self._models:
            raise KeyError(name)
        if reset:
            self._live.pop(name, None)
        else:
            live = self._live.setdefault(name, {})
            for key, value in (("ffn", ffn), ("attn", attn)):
                if value is not None:
                    live[key] = max(-SCALE_LIMIT, min(SCALE_LIMIT, float(value)))
        current = self.scales(name)
        worker = self._worker
        if worker and worker.alive and self._worker_model == name and self._active:
            try:
                async with httpx.AsyncClient(timeout=5) as client:
                    await client.post(f"{worker.base_url}/steer", headers=worker.headers,
                                      json={"ffn": current["ffn"], "attn": current["attn"]})
            except httpx.HTTPError as exc:
                logger.warning("Live steering update not delivered: %s", exc)
        return current
