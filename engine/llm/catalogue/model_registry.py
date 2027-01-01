"""
Registry of the available language models.

It merges two sources:
  1. the models already present in Ollama (ready to use);
  2. the .gguf files in the models folder (paths.models_dir) not yet imported into Ollama
     (shown as "importable": with one click they are registered in Ollama).

For every model it exposes the capabilities (vision, tools, thinking) and the context
length, used by the agents to decide how to behave.

With Ollama off, the models that do not need it (a GGUF served by CarlEgid's llama-server, a remote endpoint, MLX) are
listed all the same; Ollama's come back by themselves when it answers again. With none of those, or for a name only
Ollama could know, the error says that Ollama does not answer.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

from engine.core.i18n import msg
from engine.llm.backends.ollama_client import OllamaClient
from engine.llm.catalogue import gguf_import
from engine.llm.catalogue.gguf_import import build_modelfile
from engine.llm.catalogue.ollama_template_copies import is_copy
from engine.core.platform import spawn

logger = logging.getLogger(__name__)

# /api/show calls made together while refreshing the list (one per model)
SHOW_CONCURRENCY = 4
# A name not found is looked up again (full refresh) at most this often
MISSING_RECHECK_S = 60
# A model pulled or removed outside CarlEgid (ollama pull / rm) shows up without a restart (else a new model is missing
# from the list): the names are compared with Ollama's when the person opens the model list (check=True) and once a day;
# every other caller gets the list as it is, with no request
LIST_RECHECK_S = 86400
# While Ollama does not answer, its models are looked for again at most this often
OLLAMA_RETRY_S = 20
# `ollama create` hashes and copies the whole GGUF: the time limit grows with the file, sized for a slow disk
# (a laptop HDD or a USB drive) so a healthy import is never cut, while a stuck one does not wait forever
IMPORT_BASE_S = 300.0
IMPORT_SLOWEST_BYTES_PER_S = 20 * 1024 * 1024
# A plain GGUF served by CarlEgid's llama-server without Ollama (llamacpp.local_models): a local model like Ollama's
LLAMACPP_SOURCE = "llamacpp"
# UNS-27: an MLX folder served by CarlEgid's mlx_lm.server on Apple silicon (engine/llm/loaders/mlx.py) is local too; a
# Hugging Face folder still to convert ("convertible", engine/llm/loaders/folders.py) is offered, not installed
LOCAL_SOURCES = ("ollama", LLAMACPP_SOURCE, "mlx")
NOT_INSTALLED = ("importable", "convertible")


def runs_locally(info) -> bool:
    """An installed model served on this computer (Ollama, or a llamacpp.local_models GGUF)."""
    return getattr(info, "source", "ollama") in LOCAL_SOURCES


def import_timeout_s(size_bytes: int) -> float:
    """Generous limit for importing a GGUF of this size (base + the file read twice at the slowest disk speed)."""
    return IMPORT_BASE_S + 2 * max(0, size_bytes) / IMPORT_SLOWEST_BYTES_PER_S


@dataclass
class ModelInfo:
    name: str
    source: str = "ollama"                    # ollama | importable | steered | remote | llamacpp | mlx | convertible
    capabilities: list[str] = field(default_factory=list)
    context_length: int | None = None
    size_bytes: int | None = None
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    gguf_path: str | None = None              # only for importable models
    architecture: str | None = None           # general.architecture of /api/show
    prompt_family: str | None = None          # prompt / tool-call family (engine/llm/catalogue/model_families.py)
    stop_sequences: list[str] = field(default_factory=list)   # the model's own stops (Modelfile parameters)
    template_audit: str | None = None         # native tool-call format in the template? (model_families.audit_template)
    whole_cache: bool = False                 # hybrid / recurrent layers: any change re-reads the WHOLE prompt (kv_cache)
    provider: str | None = None               # the backend of a non-Ollama model, e.g. "openai_compatible" (a remote one)
    stays_local: bool = False                 # a "remote" model served on THIS computer (colibrì, vLLM: loopback only,
                                              # local_server.py): its chat never leaves the computer
    # UNS-13 (engine/llm/catalogue/model_traits.py): "adapter" / an adapter's key = a fine-tuned model (None = not);
    # the sampling its own Modelfile sets (the chat family defaults never replace it)
    fine_tuned: str | None = None
    sampling_defaults: dict[str, Any] = field(default_factory=dict)

    @property
    def has_vision(self) -> bool:
        return "vision" in self.capabilities

    @property
    def has_tools(self) -> bool:
        return "tools" in self.capabilities

    @property
    def has_thinking(self) -> bool:
        return "thinking" in self.capabilities

    @property
    def embedding_only(self) -> bool:
        """It only makes embeddings (bge-m3, nomic-embed-text): it serves the memory, nobody chats with it. Ollama's
        capabilities say so; without them (an older Ollama) only an "embed" in the name does."""
        return "embed" in self.name or ("embedding" in self.capabilities and "completion" not in self.capabilities)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.update(vision=self.has_vision, tools=self.has_tools, thinking=self.has_thinking)
        return data


# ---------------------------------------------------------------------------
# Utilities for local GGUF models
# ---------------------------------------------------------------------------

def ollama_name_for_gguf(gguf_path: Path, by_file: bool = False) -> str:
    """Ollama name derived from the folder of the GGUF (e.g. Qwen3-8B-Q4_K_M -> qwen3-8b-q4_k_m:local), from the file
    when the folder holds several models (two quantisations must not share one name)."""
    base = gguf_path.parent.name if gguf_path.parent.name and not by_file else gguf_path.stem
    return re.sub(r"[^a-z0-9._-]+", "-", base.lower()).strip("-") + ":local"


def _real(path: str | Path) -> str:
    """One spelling per file (~, links): what compares a served GGUF with a scanned one."""
    return str(Path(path).expanduser().resolve())


class ModelRegistry:
    """Keeps the information on the models in a cache and handles the import of GGUF files."""

    def __init__(self, client: OllamaClient, models_dir: Path):
        self._template_warned: set[str] = set()
        self._client = client
        self._models_dir = models_dir
        self._cache: dict[str, ModelInfo] = {}
        self._lock = asyncio.Lock()
        self._last_refresh = 0.0                  # monotonic time of the last complete refresh
        self._last_checked = time.monotonic()     # last comparison of the names with Ollama's (list_models)
        self._ollama_off = False                  # the last refresh found no Ollama: only the other models are listed
        # Callables returning extra ModelInfo entries (e.g. steered models, engine/llm/activation_steering): not from Ollama
        self.extra_sources: list = []
        # Async callables awaited at every refresh before the extra sources are read (a remote endpoint's model list)
        self.refresh_hooks: list = []

    # ------------------------------------------------------------------ #
    # Reading
    # ------------------------------------------------------------------ #

    async def refresh(self) -> list[ModelInfo]:
        """Reads the models again from Ollama and from the models folder."""
        async with self._lock:
            cache: dict[str, ModelInfo] = {}
            limit = asyncio.Semaphore(SHOW_CONCURRENCY)

            async def describe(entry: dict) -> ModelInfo:
                async with limit:
                    return await self._describe_ollama_model(entry)

            # the owner's chat template copies are asked for in place of their base, never listed on their own
            try:
                entries = await self._client.list_models()
            except httpx.TransportError:
                await self._run_hooks()
                if not self._keep_without_ollama():
                    raise
                return list(self._cache.values())
            listed = [entry for entry in entries if not is_copy(entry.get("name") or entry.get("model"))]
            for info in await asyncio.gather(*(describe(entry) for entry in listed)):
                cache[info.name] = info
            await self._run_hooks()
            extra = self._extra_models()
            served = {_real(info.gguf_path) for info in extra if info.gguf_path}
            for info in await asyncio.to_thread(self._scan_local_gguf, set(cache)):   # it reads every file's header
                if _real(info.gguf_path) not in served:  # a GGUF CarlEgid already serves itself (llamacpp.local_models) is
                    cache[info.name] = info       # never offered for import into Ollama: a second 28 GB copy
            for info in extra:
                cache.setdefault(info.name, info)
            self._cache = cache
            self._ollama_off = False
            self._last_refresh = time.monotonic()
            return list(cache.values())

    async def _run_hooks(self) -> None:
        for hook in self.refresh_hooks:
            try:
                await hook()
            except Exception as exc:              # an optional source must never break the list
                logger.warning("Model list hook failed: %s", exc)

    def _keep_without_ollama(self) -> bool:
        """Ollama does not answer: what is known of it stays, the models that do not need it are read again. False when
        there is none of those (the caller says that Ollama does not answer)."""
        extra = self._extra_models()
        if all(info.source in NOT_INSTALLED for info in extra):
            return False
        cache = {name: info for name, info in self._cache.items() if info.source in ("ollama", "importable")}
        for info in extra:
            cache.setdefault(info.name, info)
        if not self._ollama_off:
            logger.warning("Ollama does not answer: only the models that do not need it are available")
        self._cache, self._ollama_off, self._last_checked = cache, True, time.monotonic()
        return True

    def _extra_models(self) -> list[ModelInfo]:
        found = []
        for source in self.extra_sources:
            try:
                found += source()
            except Exception as exc:              # an optional source must never break the list
                logger.warning("Extra model source failed: %s", exc)
        return found

    def sync_extra(self) -> None:
        """Re-reads only the extra sources into the cache (no Ollama call), e.g. after a steered model is added."""
        if not self._cache:
            return                                # the first list_models() does a full refresh anyway
        cache = {name: info for name, info in self._cache.items() if info.source in ("ollama", "importable")}
        for info in self._extra_models():
            cache.setdefault(info.name, info)
        self._cache = cache

    def known_names(self) -> set[str] | None:
        """The installed models already listed (no call: None before the first list)."""
        return {name for name, info in self._cache.items() if info.source not in NOT_INSTALLED} if self._cache else None

    async def list_models(self, check: bool = False) -> list[ModelInfo]:
        if not self._cache and self._lock.locked():
            async with self._lock:
                pass
        if not self._cache:
            await self.refresh()
        elif self._recheck_due(check) and not self._lock.locked():
            self._last_checked = time.monotonic()
            try:                                  # names only (one /api/tags); details only when they changed
                names = {str(entry.get("name") or entry.get("model")) for entry in await self._client.list_models()}
                names = {name for name in names if not is_copy(name)}
            except Exception:
                names = None
            cached = {name for name, info in self._cache.items() if info.source == "ollama"}
            if names is not None and (self._ollama_off or names != cached):
                await self.refresh()
        return list(self._cache.values())

    def _recheck_due(self, check: bool) -> bool:
        waited = time.monotonic() - self._last_checked
        return waited >= OLLAMA_RETRY_S if self._ollama_off else check or waited >= LIST_RECHECK_S

    async def get(self, name: str) -> ModelInfo | None:
        if name not in self._cache and self._lock.locked():
            async with self._lock:                # a refresh is running (e.g. at start-up): wait for it instead of repeating it
                pass
        # An unknown name triggers a refresh (model just pulled), but not on every call for a name that does not exist
        if name not in self._cache and (not self._cache or time.monotonic() - self._last_refresh >= MISSING_RECHECK_S):
            await self.refresh()
        if name not in self._cache and self._ollama_off:
            await self._client.list_models()      # "Ollama does not answer", never "no such model"
            await self.refresh()                  # it does again
        return self._cache.get(name)

    async def first_with(self, capability: str, preferred: str | None = None) -> ModelInfo | None:
        """Ready model with a given capability (preferring the one indicated)."""
        models = [m for m in await self.list_models() if m.source == "ollama" and capability in m.capabilities]
        for model in models:
            if model.name == preferred:
                return model
        return models[0] if models else None

    async def _describe_ollama_model(self, entry: dict) -> ModelInfo:
        name = entry.get("name") or entry.get("model")
        details = entry.get("details") or {}
        info = ModelInfo(
            name=name,
            size_bytes=entry.get("size"),
            family=details.get("family"),
            parameter_size=details.get("parameter_size"),
            quantization=details.get("quantization_level"),
        )
        try:
            shown = await self._client.show_model(name)
            from engine.llm.catalogue.model_cutoff import note_model_metadata
            note_model_metadata(name, shown)          # the knowledge cutoff its metadata states (cutoff rule)
            info.capabilities = shown.get("capabilities") or []
            model_info = shown.get("model_info") or {}
            for key, value in model_info.items():
                if key.endswith(".context_length"):
                    info.context_length = int(value)
                    break
            note_context = getattr(self._client, "note_model_context", None)
            if note_context is not None:               # the client caps num_ctx at it (engine/llm/context/call_context.py)
                note_context(name, info.context_length)
            from engine.llm.catalogue.model_families import AUDIT_NOT_NATIVE, audit_template, detect_family, stops_from_parameters
            info.architecture = str(model_info.get("general.architecture") or "") or None
            from engine.llm.context.kv_cache import rereads_whole_prompt
            info.whole_cache = rereads_whole_prompt(model_info)
            info.prompt_family = detect_family(name, info.family, info.architecture, shown.get("template"))
            info.stop_sequences = stops_from_parameters(shown.get("parameters"))
            from engine.llm.catalogue.model_traits import fine_tuned_of_modelfile, sampling_of_parameters
            info.fine_tuned = fine_tuned_of_modelfile(shown.get("modelfile"))
            info.sampling_defaults = sampling_of_parameters(shown.get("parameters"))
            # Template audit at load time: the family's native tool-call format in the template (log + model list)
            info.template_audit = audit_template(info.prompt_family, shown.get("template"), info.capabilities,
                                                 shown.get("modelfile"))
            if info.template_audit == AUDIT_NOT_NATIVE and name not in self._template_warned:
                self._template_warned.add(name)            # once per model: the details are read again and again
                logger.warning("Template of %s (%s family) has the tools capability but not the family's native "
                               "tool-call format: calls may come as text (recovered by the repair formats)",
                               name, info.prompt_family)
        except Exception as exc:  # a broken model must not block the list
            logger.warning("Could not read the details of %s: %s", name, exc)
        return info

    def _scan_local_gguf(self, known_names: set[str]) -> list[ModelInfo]:
        """The model GGUFs of the models folder not yet in Ollama: a projector, an adapter or a draft is no model, and
        a folder that names a model Ollama already has (its tag file or Modelfile) is not offered again."""
        if not self._models_dir.exists():
            return []
        folders: dict[Path, list[Path]] = {}
        for gguf in sorted(self._models_dir.glob("*/*.gguf")):
            if gguf_import.is_model(gguf):
                folders.setdefault(gguf.parent, []).append(gguf)
        found = []
        for folder, models in folders.items():
            if gguf_import.known_to_ollama(folder, known_names):
                continue
            for gguf in models:
                name = ollama_name_for_gguf(gguf, by_file=len(models) > 1)
                if name not in known_names:
                    found.append(ModelInfo(name=name, source="importable", gguf_path=str(gguf),
                                           size_bytes=gguf.stat().st_size))
        return found

    # ------------------------------------------------------------------ #
    # Import of a local GGUF into Ollama
    # ------------------------------------------------------------------ #

    async def import_gguf(self, name: str) -> ModelInfo:
        info = await self.get(name)
        if not info or info.source != "importable" or not info.gguf_path:
            raise ValueError(msg("Importable model not found: {name}", name=name))
        ollama_cli = shutil.which("ollama")
        if not ollama_cli:
            raise RuntimeError(msg("Command 'ollama' not found in the PATH"))

        gguf = Path(info.gguf_path)
        text = build_modelfile(gguf, gguf_import.projector_for(gguf))
        try:                                      # beside the GGUF: the snap CLI has its own private /tmp
            modelfile = gguf_import.write_modelfile(gguf.parent, text)
        except OSError as exc:
            raise RuntimeError(msg("Import failed: {output}", output=f"cannot write the Modelfile: {exc}")) from exc
        try:
            process = await spawn.start(
                ollama_cli, "create", name, "-f", str(modelfile),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
            try:
                gguf_size = gguf.stat().st_size
            except OSError:
                gguf_size = info.size_bytes or 0
            timeout_s = import_timeout_s(gguf_size)
            try:
                output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout_s)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise RuntimeError(msg("Import failed: {output}",
                                       output=f"ollama create did not finish in {timeout_s:.0f} s")) from None
            except asyncio.CancelledError:                # request abandoned: no orphan `ollama create`
                if process.returncode is None:
                    process.kill()
                raise
        finally:
            gguf_import.remove_modelfile(modelfile)       # no stray file in the owner's models folder
        if process.returncode != 0:
            raise RuntimeError(msg("Import failed: {output}", output=output.decode(errors="replace")[-800:]))
        logger.info("Model imported into Ollama: %s", name)
        await self.refresh()
        return self._cache[name]
