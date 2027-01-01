"""
Serving the local GGUF models of llamacpp.local_models (a mixin of LlamaCppBackend, backend.py; local_models.py says
what they are): their names, their header read as an /api/show answer, their entries in the model list, their own
draft, and the adapter each request selects (the GPU plan of a dense one: local_gpu.py).
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from engine.llm.backends.llamacpp.common import LocalModelUnavailable, logger
from engine.llm.backends.llamacpp.gguf_header import as_show
from engine.llm.backends.llamacpp.local_models import (DFLASH_FAMILY, LOCAL_SOURCE, LocalModel, draft_args,
                                                       local_aliases, lora_selection, parse_local_models)
from engine.llm.backends.llamacpp.server_args import speculation_args

REQUEST, GLOBAL = "request", "global"          # how a request selects its adapter (server.lora_mode)


class LocalServingMixin:
    def _init_local(self) -> None:
        self._local_models = parse_local_models(getattr(self._settings, "local_models", None))
        self._aliases = local_aliases(self._local_models)
        self._local_shows: dict[str, tuple[tuple, dict]] = {}     # model -> ((path, size, mtime), /api/show-like)
        self._draft_shows: dict[str, tuple[tuple, dict]] = {}     # model -> (its DFlash drafter's key, model_info)
        self._adapter_lock = asyncio.Lock()                       # global mode: one adapter choice at a time

    # --------------------------------------------------------------------------- #
    # Names
    # --------------------------------------------------------------------------- #

    def local_model(self, model: str) -> LocalModel | None:
        alias = self._aliases.get(model)
        return alias.model if alias is not None else None

    def served_name(self, model: str) -> str:
        """The model a name is served as: the local model of an alias, any other name unchanged."""
        local = self.local_model(model)
        return local.name if local is not None else model

    @property
    def local_names(self) -> list[str]:
        return list(self._aliases)

    # --------------------------------------------------------------------------- #
    # Header, profile and model list
    # --------------------------------------------------------------------------- #

    @staticmethod
    def _file_key(path: str) -> tuple | None:
        try:
            stat = os.stat(path)
        except OSError:
            return None
        return (path, stat.st_size, stat.st_mtime) if os.access(path, os.R_OK) else None

    async def load_local_headers(self) -> None:
        """Reads the header of every readable local GGUF not read yet (a refresh hook of the model registry)."""
        for model in self._local_models.values():
            key = self._file_key(model.gguf)
            if key is None:
                self._local_shows.pop(model.name, None)
                continue
            if self._local_shows.get(model.name, ((),))[0] != key:
                try:
                    self._local_shows[model.name] = (key, await asyncio.to_thread(as_show, model.gguf, model.thinking))
                except (OSError, ValueError) as exc:
                    logger.warning("Header of %s (%s) not readable: %s", model.name, model.gguf, exc)
                    self._local_shows.pop(model.name, None)
            await self._load_draft_header(model)

    async def _load_draft_header(self, model: LocalModel) -> None:
        """A DFlash-family drafter's header (its trained block size gives its default n_max), read once per file."""
        key = self._file_key(model.draft_path) if model.draft_path and model.draft_type in DFLASH_FAMILY else None
        if key is None:
            self._draft_shows.pop(model.name, None)
        elif self._draft_shows.get(model.name, ((),))[0] != key:
            try:
                shown = await asyncio.to_thread(as_show, model.draft_path, True)
                self._draft_shows[model.name] = (key, dict(shown.get("model_info") or {}))
            except (OSError, ValueError) as exc:
                logger.warning("Header of the drafter of %s (%s) not readable: %s", model.name, model.draft_path, exc)
                self._draft_shows.pop(model.name, None)

    def local_show(self, model: str) -> dict | None:
        """The /api/show-like answer of a local model or alias, None for any other name (OllamaClient.local_show)."""
        local = self.local_model(model)
        found = self._local_shows.get(local.name) if local is not None else None
        return found[1] if found else None

    async def _local_shown(self, local: LocalModel) -> dict:
        if local.name not in self._local_shows:
            await self.load_local_headers()
        shown = self.local_show(local.name)
        if shown is None:
            raise LocalModelUnavailable(f"{local.name}: its GGUF {local.gguf} is not a readable file")
        return shown

    def local_model_infos(self) -> list:
        """A ModelInfo per alias of every local model whose header was read (an extra source of the model registry)."""
        from engine.llm.catalogue.model_families import detect_family
        from engine.llm.catalogue.model_registry import ModelInfo
        from engine.llm.context.kv_cache import rereads_whole_prompt
        from engine.llm.backends.llamacpp.switches import projector
        from engine.llm.catalogue.model_traits import quantization_of_gguf

        infos = []
        for name, alias in self._aliases.items():
            shown = self.local_show(name)
            if shown is None:
                continue
            info = shown["model_info"]
            architecture = str(info.get("general.architecture") or "") or None
            context = next((int(v) for k, v in info.items() if k.endswith(".context_length")), None)
            infos.append(ModelInfo(
                name=name, source=LOCAL_SOURCE, provider=LOCAL_SOURCE, capabilities=list(shown["capabilities"]) + (
                    ["vision"] if projector(self._settings, alias.model) else []),      # its mmproj, vision on
                context_length=context, size_bytes=self._local_shows[alias.model.name][0][1], family=architecture,
                architecture=architecture, prompt_family=detect_family(name, architecture, architecture,
                                                                       shown.get("template")),
                whole_cache=rereads_whole_prompt(info), gguf_path=alias.model.gguf,
                quantization=quantization_of_gguf(info), fine_tuned=alias.adapter or None))
            note = getattr(self._ollama, "note_model_context", None)
            if note is not None:
                note(name, context)                   # the client refuses a prompt that cannot fit
        return infos

    def _configured_context(self, model: str) -> int:
        local = self.local_model(model)
        return (local.context if local is not None else 0) or int(getattr(self._settings, "context", 0) or 0)

    # --------------------------------------------------------------------------- #
    # Start: the model's own draft (its GPU layers: local_gpu.py)
    # --------------------------------------------------------------------------- #

    def _local_speculation(self, local: LocalModel, features) -> list[str]:
        """The model's own draft (a file, or its MTP head checked in the header read); without one, prompt-lookup
        n-grams only (llamacpp.draft_model is another model's)."""
        mode = str(getattr(self._settings, "speculative", "auto") or "auto")
        if mode.lower() in ("off", "false", "0", "no"):
            return []
        draft_max = int(getattr(self._settings, "draft_max", 0) or 0)
        shown, drafted = self._local_shows.get(local.name), self._draft_shows.get(local.name)
        own = draft_args(local, features, int(getattr(self._settings, "parallel", 1) or 1),
                         shown[1].get("model_info") if shown else None, draft_max, drafted[1] if drafted else None)
        return own or speculation_args(features, mode, None, draft_max)

    # --------------------------------------------------------------------------- #
    # Adapter of a request
    # --------------------------------------------------------------------------- #

    @asynccontextmanager
    async def adapter_scope(self, model: str, base_url: str) -> AsyncIterator[dict[str, Any]]:
        """
        The fields the request to `base_url` carries for the alias's adapter: {"lora": [...]} (per request), or {}
        after POST /lora-adapters when this server refused the field (global mode: held for the whole request).
        """
        alias, server = self._aliases.get(model), self._server
        if alias is None or not alias.model.adapters or not getattr(server, "adapters_loaded", False):
            yield {}
        elif getattr(server, "lora_mode", REQUEST) == REQUEST:
            yield {"lora": lora_selection(alias)}
        else:
            async with self._adapter_lock:
                selection = lora_selection(alias)
                if getattr(server, "applied_lora", None) != selection:
                    async with self._client() as client:
                        answer = await client.post(f"{base_url}/lora-adapters", json=selection)
                    if answer.status_code != 200:
                        raise LocalModelUnavailable(f"llama-server refused the adapter of {model}: {answer.text[:200]}")
                    server.applied_lora = selection
                yield {}

    def lora_refused(self, model: str, status: int, body: str) -> bool:
        """A 400 about the "lora" field: this server selects adapters globally from now on (True = send again)."""
        server = self._server
        if status != 400 or "lora" not in body.lower() or model not in self._aliases or server is None \
                or getattr(server, "lora_mode", REQUEST) != REQUEST:
            return False
        server.lora_mode = GLOBAL
        logger.warning("llama-server refused the per-request adapter field: adapters selected with POST /lora-adapters")
        return True

    @asynccontextmanager
    async def local_session(self, model: str, messages: list | None = None, tools: list | None = None,
                            max_tokens: int = 0) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """(base URL, adapter fields) of a ready server for a local alias, held for a raw request (compat API)."""
        served = self.served_name(model)
        need = self._need(served, messages or [], tools, None, {"num_predict": max_tokens} if max_tokens else None)
        async with self._ollama.gpu.shared():
            base_url = await self._acquire(model, None, need)
            try:
                async with self.adapter_scope(model, base_url) as fields:
                    yield base_url, fields
            finally:
                self._release()

    def local_status(self) -> list[dict]:
        server = self._server
        return [{"name": model.name, "gguf": model.gguf, "readable": self._file_key(model.gguf) is not None,
                 "aliases": [name for name, alias in self._aliases.items() if alias.model is model],
                 "adapters": {key: os.access(path, os.R_OK) for key, path in model.adapters.items()},
                 "default_adapter": model.default_adapter, "draft": model.draft_type or None,
                 "thinking": model.thinking, "mmproj": model.mmproj or None,
                 "running": bool(server and server.alive and server.model == model.name),
                 "projector": bool(getattr(server, "projector", False)) if server and server.model == model.name else None,
                 "gpu_layers": getattr(server, "gpu_layers", None) if server and server.model == model.name else None}
                for model in self._local_models.values()]
