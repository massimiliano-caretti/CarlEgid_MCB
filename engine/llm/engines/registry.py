"""
The engines and, for a chat model, the engines that can serve its weights (the engine selector, engines.selector).

EngineSelector is made at the first use (selector_of: GET /api/engines, a model's engine options, a turn with the
selector on) and kept on the services: nothing is probed or imported at the engine's start.

  engines()            each engine: installed, switched on, running, its VRAM when known, the process CarlEgid owns
                       (GET /api/engines; this is the only place that asks Ollama / the servers / nvidia-smi)
  options(model)       for one model, each engine: available or why not, and the name it serves these weights as
                       ("target"): an Ollama model and llama.cpp read the same blob; a GGUF of llamacpp.local_models,
                       an Ollama model, a colibrì import and a Strata run config are the same model only when
                       identity.same_weights says so; vLLM serves Hugging Face folders, never the same file as a GGUF
                       model. An option that reads another file of the model says so ("other_file")
  twin(model)          the GGUF of llamacpp.local_models declared `same_as` an Ollama model (identity.twin_problem):
                       that model's llama.cpp engine instead of its blob, e.g. the same model with its MTP head
  pack(model)          the Strata run config declared another file of the model (remote_models.strata.same_as, e.g.
                       a Strata pack in another quantisation): that model's Strata engine, said so in plain words
  today(model)         the engine today's code uses for it (llama.cpp when its backend handles the model)

The stable mapping (RT-3): a model's name (the logical one the user picks) <-> each engine's runtime id ("target",
e.g. "Inkling-2-Mini-UD-IQ2_XXS@colibri" for the local GGUF "inkling-iq2") <-> the identity of the weights that engine
reads ("weights": the same token for the same bytes, another one for a twin or a pack). A turn's route carries it
(routing.Route) and every request records it (turn_route.attribution, the live metrics' records).

With integrations.openai_api.prompt_cache_retention on, each row of engines() also lists the prompt-cache retentions
that engine can honor as configured (cache_retention.supported, A63-08).
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import asdict, dataclass
from typing import Any

from engine.core.service_views import ModelAccess
from engine.llm.engines import COLIBRI, ENGINES, LABELS, LLAMACPP, OLLAMA, SERVERS, STRATA, VLLM
from engine.llm.engines import cache_retention, identity
from engine.llm.engines.lifecycle import EngineLifecycle
from engine.llm.engines.preferences import EnginePreferences

logger = logging.getLogger(__name__)

MB = 1024 * 1024
WEIGHTS_TTL_S = 300.0                    # an Ollama model's blob path is read again after this long
EXTRA_BYTES = 2 * 1024 ** 3              # an Ollama model's listed size: its GGUF plus at most this (projector...)


@dataclass
class EngineOption:
    engine: str
    label: str
    available: bool
    reason: str = ""                     # why it is not available ("" = available)
    target: str = ""                     # the model name these weights have on that engine
    running: bool | None = None          # colibrì / vLLM / Strata: the server answers now (None = not asked)
    startable: bool = False              # colibrì / vLLM / Strata: CarlEgid can start it with these weights
    other_file: str = ""                 # it reads another file of the model (a twin, a Strata pack): what differs,
                                         # in plain words ("" = the same weights)
    weights: str = ""                    # the identity of the file it reads (identity.token / folder_token; "" = not
                                         # read: an Ollama model on Ollama in a turn, where nothing decides on it)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _option(engine: str, target: str = "", reason: str = "", **extra) -> EngineOption:
    return EngineOption(engine=engine, label=LABELS[engine], available=bool(target) and not reason, reason=reason,
                        target=target if not reason else "", **extra)


class EngineSelector:
    def __init__(self, services: ModelAccess):
        self._services = services
        data_dir = services.settings.paths.data_dir
        self.preferences = EnginePreferences(data_dir)
        self.lifecycle = EngineLifecycle(data_dir, lambda: services.settings, ollama=getattr(services, "ollama", None),
                                         llamacpp=lambda: getattr(services, "llamacpp", None))
        self._weights: dict[str, tuple[float, identity.Weights | None]] = {}
        self._twin_refused: set[tuple[str, str, str]] = set()    # (twin, model, why): logged once
        self.calibrator: Any = None      # calibration.Calibrator, made by calibrator_of at its first use (block E2)
        self._coordinator: Any = None    # RT-2: coordinator.RuntimeCoordinator while engines.runtime_coordinator is on
        if getattr(getattr(services.settings, "engines", None), "runtime_coordinator", False):
            from engine.llm.engines.coordinator import coordinator_of

            coordinator_of(self)         # attached before the first start, the first turn or the calibration

    async def shutdown(self) -> None:
        """The engine stops: a calibration run stops (it cleans up), then the colibrì / vLLM / Strata servers CarlEgid
        started stop too (never another program's)."""
        if self.calibrator is not None:
            await self.calibrator.shutdown()
        await self.lifecycle.shutdown()

    # ------------------------------------------------------------------ settings and parts
    @property
    def on(self) -> bool:
        return bool(getattr(getattr(self._services.settings, "engines", None), "selector", False))

    @property
    def _llamacpp(self) -> Any:
        return getattr(self._services, "llamacpp", None)

    @property
    def _remote(self) -> Any:
        return getattr(self._services, "remote_models", None)

    @staticmethod
    def server_of(model: str) -> str:
        """"colibri" / "vllm" / "strata" for "<id>@colibri" / "<id>@vllm" / "<id>@strata", else ""."""
        from engine.llm.backends.openai_compatible.endpoints import split_name

        parts = split_name(model)
        return parts[1] if parts and parts[1] in SERVERS else ""

    async def kind(self, model: str, info: Any = None) -> str:
        """The engine a model natively belongs to: ollama, llamacpp (a local GGUF), colibri, vllm, strata; "" = none of
        the selector's (a remote provider, a steered or MLX model)."""
        server = self.server_of(model)
        if server:
            return server
        backend = self._llamacpp
        if backend is not None and backend.local_model(model) is not None:
            return LLAMACPP
        info = info if info is not None else await self._services.models.get(model)
        return OLLAMA if info is not None and getattr(info, "source", "") == "ollama" else ""

    def today(self, model: str, kind: str) -> str:
        """The engine today's code serves `model` with (its kind; llama.cpp for an Ollama model it handles)."""
        backend = self._llamacpp
        if kind == OLLAMA and backend is not None and backend.handles(model):
            return LLAMACPP
        return kind

    # ------------------------------------------------------------------ weights
    def _imports(self) -> list[identity.ColibriImport]:
        config = self.lifecycle.config(COLIBRI)
        return identity.colibri_imports(str(config.model_path or ""), str(config.model_id or ""))

    def strata_configs(self) -> list[identity.StrataConfig]:
        config = self.lifecycle.config(STRATA)
        return identity.strata_configs(str(config.model_path or ""), str(config.model_id or ""))

    async def weights(self, model: str, kind: str) -> identity.Weights | None:
        if kind == LLAMACPP:
            local = self._llamacpp.local_model(model)
            return identity.weights_of_file(getattr(local, "gguf", None))
        if kind == COLIBRI:
            wanted = model.rpartition("@")[0]
            return next((item.weights for item in self._imports() if item.model_id == wanted), None)
        if kind == STRATA:
            wanted = model.rpartition("@")[0]
            return next((item.weights for item in self.strata_configs() if item.model_id == wanted), None)
        if kind != OLLAMA:
            return None
        cached = self._weights.get(model)
        if cached and time.monotonic() - cached[0] < WEIGHTS_TTL_S:
            return cached[1]
        found = await identity.ollama_weights(self._services.ollama, model)
        self._weights[model] = (time.monotonic(), found)
        return found

    async def _ollama_twin(self, weights: identity.Weights) -> str:
        """The Ollama model whose blob holds these weights ("" = none); only models of a plausible size are shown."""
        try:
            listed = await self._services.models.list_models()
        except Exception:
            return ""
        for info in listed:
            size = int(getattr(info, "size_bytes", 0) or 0)
            if getattr(info, "source", "") != "ollama" or not weights.size <= size <= weights.size + EXTRA_BYTES:
                continue
            if identity.same_weights(weights, await self.weights(info.name, OLLAMA)):
                return info.name
        return ""

    def _local_twin(self, weights: identity.Weights) -> str:
        backend = self._llamacpp
        for name in getattr(backend, "local_names", None) or []:
            local = backend.local_model(name)
            if local is not None and local.name == name and identity.same_weights(
                    weights, identity.weights_of_file(local.gguf)):
                return name
        return ""

    # ------------------------------------------------------------------ options of a model
    async def options(self, model: str, *, restricted: bool = False, probe: bool = True) -> list[EngineOption]:
        """Every engine for `model`: available (with the name it serves these weights as) or why not."""
        kind = await self.kind(model)
        weights = await self.weights(model, kind) if kind else None
        return [await self._engine_option(engine, model, kind, weights, restricted, probe) for engine in ENGINES]

    async def option(self, model: str, engine: str, *, restricted: bool = False, probe: bool = True) -> EngineOption:
        """One engine's option for `model` (a turn asks only for the engine it needs; the weights only when they
        decide)."""
        kind = await self.kind(model)
        needed = kind and engine != VLLM and not (engine == OLLAMA and kind == OLLAMA)
        weights = await self.weights(model, kind) if needed else None
        return await self._engine_option(engine, model, kind, weights, restricted, probe)

    async def _engine_option(self, engine: str, model: str, kind: str, weights: identity.Weights | None,
                             restricted: bool, probe: bool) -> EngineOption:
        option = await self._bare_option(engine, model, kind, weights, restricted, probe)
        if option.available:
            option.weights = self._weights_token(option, kind, weights)
        return option

    def _weights_token(self, option: EngineOption, kind: str, weights: identity.Weights | None) -> str:
        """The identity of the file `option`'s engine reads: these weights, or the twin's / the pack's own file."""
        if option.engine == VLLM:
            config = self.lifecycle.config(VLLM)
            return identity.folder_token(config.model_path) if kind == VLLM else ""
        if option.other_file and option.engine == LLAMACPP:
            return identity.token(identity.weights_of_file(getattr(self._llamacpp.local_model(option.target), "gguf",
                                                                   None)))
        if option.other_file and option.engine == STRATA:
            wanted = option.target.rpartition("@")[0]
            return identity.token(next((item.weights for item in self.strata_configs() if item.model_id == wanted),
                                       None))
        return identity.token(weights)

    async def _bare_option(self, engine: str, model: str, kind: str, weights: identity.Weights | None,
                           restricted: bool, probe: bool) -> EngineOption:
        if not kind:
            return _option(engine, reason="not a model of Ollama, llama.cpp, colibrì, vLLM or Strata")
        if engine == OLLAMA:
            if kind == OLLAMA:
                return _option(OLLAMA, model)
            twin = await self._ollama_twin(weights) if weights is not None else ""
            return _option(OLLAMA, twin, "" if twin else "no Ollama model has these weights")
        if engine == LLAMACPP:
            return await self._llamacpp_option(model, kind, weights) if kind != OLLAMA or weights is not None else \
                _option(LLAMACPP, reason="the GGUF of this Ollama model is not readable")
        if restricted:
            return _option(engine, reason=f"{LABELS[engine]} is never used by users connected from the network")
        other_file = ""
        if engine == COLIBRI:
            target, reason = self._colibri_target(model, kind, weights)
        elif engine == STRATA:
            target, reason, other_file = self._strata_target(model, kind, weights)
        elif kind == VLLM:
            target, reason = model, ""
        else:
            target, reason = "", ("vLLM serves Hugging Face folders, not this model's GGUF (another file is another "
                                  "model): choose a <name>@vllm model")
        config = self.lifecycle.config(engine)
        if not reason and not config.enabled:
            reason = f"{LABELS[engine]} is off (remote_models.{engine}.enabled)"
        if reason:
            return _option(engine, reason=reason)
        plan = self.lifecycle.plan(engine, target.rpartition("@")[0])
        running = await self.lifecycle.probe.healthy(self.lifecycle.url(engine)) if probe else None
        startable = not isinstance(plan, str) and self._configured_for(engine, target)
        if not running and not startable:
            return _option(engine, reason=f"{LABELS[engine]} is not running and CarlEgid cannot start it: "
                                          f"{plan if isinstance(plan, str) else 'another model is configured'}",
                           running=running)
        return _option(engine, target, running=running, startable=startable, other_file=other_file)

    def _configured_for(self, engine: str, target: str) -> bool:
        """The start command would serve `target` (its model_path is these weights)."""
        wanted = target.rpartition("@")[0]
        if engine == COLIBRI:
            return any(item.model_id == wanted for item in self._imports())
        if engine == STRATA:
            return any(item.model_id == wanted for item in self.strata_configs())
        config = self.lifecycle.config(VLLM)
        return identity.served_id(str(config.model_path or ""), str(config.model_id or "")) == wanted

    async def twin(self, model: str, weights: identity.Weights | None) -> tuple[str, dict[str, Any]]:
        """The llamacpp.local_models GGUF declared `same_as` the Ollama model `model` (its blob `weights`) that stands
        for it on llama.cpp: its name and what a proposal says of it; ("", {}) = none, llama.cpp reads the blob. A
        refused one (identity.twin_problem) is logged once. A model llama.cpp already serves from its blob
        (llamacpp.models: today's engine) keeps it: "llama.cpp" cannot mean two files there."""
        backend = self._llamacpp
        bare = model.removesuffix(":latest")
        declared = [local for name in getattr(backend, "local_names", None) or []
                   if (local := backend.local_model(name)) is not None and local.name == name
                   and getattr(local, "same_as", "") and local.same_as.removesuffix(":latest") == bare]
        if not declared:
            return "", {}
        local, info, twin_info = declared[0], None, None
        twin_weights = identity.weights_of_file(local.gguf)
        if self.today(model, OLLAMA) == LLAMACPP:
            problem = "llama.cpp already serves the model from its own file (llamacpp.models)"
        else:
            info, twin_info = await self._services.models.get(model), await self._services.models.get(local.name)
            problem = identity.twin_problem(info, twin_info, local, weights, twin_weights)
        if problem:
            if (local.name, model, problem) not in self._twin_refused:
                self._twin_refused.add((local.name, model, problem))
                logger.warning("llamacpp.local_models.%s.same_as %s: not used for %s (%s)", local.name, local.same_as,
                               model, problem)
            return "", {}
        text_only = bool(getattr(info, "has_vision", False)) and not getattr(twin_info, "has_vision", False)
        return local.name, {"engine": LLAMACPP, "target": local.name, "file": os.path.basename(local.gguf),
                            "path": getattr(twin_weights, "path", ""), "draft": local.draft_type,
                            "quant": str(getattr(twin_info, "quantization", "") or ""), "text_only": text_only}

    async def _llamacpp_option(self, model: str, kind: str, weights: identity.Weights | None) -> EngineOption:
        backend = self._llamacpp
        if backend is None:
            return _option(LLAMACPP, reason="the llama.cpp backend is not part of this profile")
        if not backend.binary():
            return _option(LLAMACPP, reason="llama-server not found (llamacpp.binary, or on the PATH)")
        if kind == OLLAMA:
            name, twin = await self.twin(model, weights)
            note = "" if not name else (f"llama.cpp reads another file of {model}: {twin['file']} (the same "
                                        f"quantisation, {twin['quant'] or '?'}, with a speculative draft): its answers "
                                        f"may differ slightly.")
            return _option(LLAMACPP, name or model, other_file=note)
        if kind == LLAMACPP:
            return _option(LLAMACPP, model)
        if weights is None:
            return _option(LLAMACPP, reason="the GGUF of this model is not known")
        twin = self._local_twin(weights) or await self._ollama_twin(weights)    # llama.cpp reads an Ollama blob too
        return _option(LLAMACPP, twin, "" if twin else "no GGUF of llamacpp.local_models or Ollama model has these "
                                                       "weights")

    def _colibri_target(self, model: str, kind: str, weights: identity.Weights | None) -> tuple[str, str]:
        if kind == COLIBRI:
            return model, ""
        if weights is None:
            return "", "colibrì serves `coli import` folders of a GGUF; this model's GGUF is not known"
        imports = self._imports()
        for item in imports:
            if identity.same_weights(weights, item.weights):
                return f"{item.model_id}@{COLIBRI}", ""
        if imports:
            return "", "no colibrì import of these weights (another quantisation is another model)"
        return "", "no colibrì import of this model's GGUF (`coli import <gguf>`, then remote_models.colibri.model_path)"

    def _strata_target(self, model: str, kind: str, weights: identity.Weights | None) -> tuple[str, str, str]:
        """(target, why not, what differs) of the Strata option: a run config of the same GGUF, else the one the owner
        declared another file of the model (pack)."""
        if kind == STRATA:
            return model, "", ""
        configs = self.strata_configs()
        for item in configs:
            if item.model_id and not item.pack and identity.same_weights(weights, item.weights):
                return f"{item.model_id}@{STRATA}", "", ""
        found = self.pack(model, configs)
        if found:
            return found["target"], "", found["note"]
        if weights is None:
            return "", "Strata serves run configs of a GGUF; this model's GGUF is not known", ""
        if configs:
            return "", ("no Strata run config of these weights (another quantisation is another model unless "
                        "remote_models.strata.same_as says it is this one)"), ""
        return "", ("no Strata run config of this model's GGUF (`strata launch --model-path <gguf>`, then "
                    "remote_models.strata.model_path)"), ""

    def pack(self, model: str, configs: list[identity.StrataConfig] | None = None) -> dict[str, Any]:
        """The Strata run config the owner declared another file of `model` (remote_models.strata.same_as: {<Strata
        model>: <model>}) and what a proposal says of it; {} = none. Its file must be readable (a refused one is
        logged once)."""
        declared = getattr(self.lifecycle.config(STRATA), "same_as", None) or {}
        bare = model.removesuffix(":latest")
        names = {str(name) for name, other in declared.items() if str(other or "").removesuffix(":latest") == bare}
        if not names:
            return {}
        for item in configs if configs is not None else self.strata_configs():
            if item.model_id not in names:
                continue
            if item.weights is None:
                if (item.model_id, model, "unreadable") not in self._twin_refused:
                    self._twin_refused.add((item.model_id, model, "unreadable"))
                    logger.warning("remote_models.strata.same_as %s: not used for %s (its model file %s is not "
                                   "readable)", item.model_id, model, item.model_file or "is not named")
                continue
            return {"engine": STRATA, "target": f"{item.model_id}@{STRATA}", "file": os.path.basename(item.model_file),
                    "path": item.weights.path, "pack": item.pack, "note": identity.pack_note(model, item)}
        return {}

    # ------------------------------------------------------------------ the engines
    async def engines(self) -> list[dict[str, Any]]:
        """Every engine's state for GET /api/engines (asks Ollama, llama-server, the servers' /health, nvidia-smi)."""
        rows = [await self._ollama_row(), self._llamacpp_row()]
        vram = await self._vram_by_pid()
        for engine in SERVERS:
            rows.append(await self._server_row(engine, vram))
        if cache_retention.enabled(self._services.settings):   # A63-08: what a /v1 opt-in can ask of each engine
            for row in rows:
                row[cache_retention.FIELD] = cache_retention.supported(row["name"], self._services.settings)
        return rows

    async def _ollama_row(self) -> dict[str, Any]:
        ollama = self._services.ollama
        up = bool(await ollama.is_available())
        loaded = []
        if up:
            try:
                loaded = await ollama.loaded_models(max_age=0)
            except Exception:
                loaded = []
        vram = sum(int(item.get("size_vram") or 0) for item in loaded) // MB
        return {"name": OLLAMA, "label": LABELS[OLLAMA], "installed": up, "enabled": True, "running": up,
                "models": [str(item.get("name") or item.get("model")) for item in loaded], "vram_mb": vram if up else None,
                "owned": None, "reason": "" if up else "Ollama does not answer"}

    def _llamacpp_row(self) -> dict[str, Any]:
        backend = self._llamacpp
        server = getattr(backend, "_server", None)
        binary = backend.binary() if backend is not None else None
        running = bool(server is not None and server.alive)
        return {"name": LLAMACPP, "label": LABELS[LLAMACPP], "installed": bool(binary), "enabled": backend is not None,
                "running": running, "models": [server.model] if running else [],
                "vram_mb": (int(server.vram_mb) or None) if running else None,
                "owned": {"pid": server.pid, "model_id": server.model} if running else None,
                "reason": "" if binary else "llama-server not found"}

    async def _server_row(self, engine: str, vram: dict[int, int]) -> dict[str, Any]:
        from engine.llm.backends.openai_compatible.local_server import loopback_problem
        from engine.llm.engines.lifecycle import command_line

        config, url = self.lifecycle.config(engine), self.lifecycle.url(engine)
        try:
            argv, cwd = command_line(str(config.start_command or ""), {})
            installed = not self.lifecycle.missing_program(argv, cwd)
        except (ValueError, IndexError):
            installed = False
        refused = loopback_problem(url)
        running = False if refused else bool(await self.lifecycle.probe.healthy(url))
        models = await self.lifecycle.probe.served(url) if running else []
        owned = self.lifecycle.state(engine)
        used = None
        if owned is not None:
            used = sum(vram.get(pid, 0) for pid in self._process_tree(int(owned["pid"]))) or None
        return {"name": engine, "label": LABELS[engine], "installed": installed or running, "enabled": bool(config.enabled),
                "running": running, "models": models, "vram_mb": used, "owned": owned, "url": url,
                "reason": refused or ("" if config.enabled else f"remote_models.{engine}.enabled is off")}

    @staticmethod
    def _process_tree(pid: int) -> list[int]:
        import psutil

        try:
            root = psutil.Process(pid)
            return [pid, *(child.pid for child in root.children(recursive=True))]
        except (psutil.Error, OSError):
            return [pid]

    @staticmethod
    async def _vram_by_pid() -> dict[int, int]:
        """MB of GPU memory per process (nvidia-smi; {} without it)."""
        from engine.core.platform.os_support import nvidia_smi
        from engine.llm.residency.contention import parse_compute_apps, run_command

        try:
            text = await run_command([nvidia_smi(), "--query-compute-apps=pid,process_name,used_memory",
                                      "--format=csv,noheader,nounits"])
        except Exception:
            return {}
        return {program.pid: program.used_mb for program in parse_compute_apps(text)}


def selector_of(services: ModelAccess) -> EngineSelector:
    """The services' engine selector, made at the first use."""
    found = getattr(services, "engines", None)
    if not isinstance(found, EngineSelector):
        found = EngineSelector(services)
        try:
            services.engines = found
        except AttributeError:                  # a read-only stand-in: a new one each time
            pass
    return found


__all__ = ["EngineOption", "EngineSelector", "selector_of"]
