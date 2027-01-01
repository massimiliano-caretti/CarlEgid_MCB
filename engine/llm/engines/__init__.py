"""
The engine selector (engines.selector, off by default): which program serves a chat model's weights.

For each chat model a user chooses "auto" or a manual engine:

  ollama     Ollama (the default path of every Ollama model)
  llamacpp   CarlEgid's own llama-server (engine/llm/backends/llamacpp/): it reads an Ollama model's blob or a GGUF of
             llamacpp.local_models
  colibri    a colibrì server on this computer (remote_models.colibri): it serves a `coli import` of a GGUF
  vllm       a vLLM server on this computer (remote_models.vllm): it serves Hugging Face folders, never a GGUF
  strata     a Strata server on this computer (remote_models.strata): it serves a run config (strata-<model>.json)
             whose model file is a GGUF (the owner's own, read where it is) or a Strata pack (.strata)

The same weights can be served by several engines only when they read the SAME file (identity.py): Ollama, llama.cpp,
colibrì and Strata all read GGUF, so an Ollama model, a GGUF of the models folder, its colibrì import and a Strata run
config of it are one model when their files match; vLLM reads other files and is never offered as "the same model"
(another quantisation is another model). Two exceptions are declared by the owner:
  - a GGUF of llamacpp.local_models with `same_as: <ollama model>`, another file of that model with the same
    quantisation and a speculative draft (its MTP head), is that model's llama.cpp engine (identity.twin_problem,
    registry.twin), measured and proposed like any other;
  - a Strata pack named in remote_models.strata.same_as (`{<Strata model>: <model>}`) is that model's Strata engine,
    although it is another file in another quantisation (identity.pack_note, registry.pack): its option, measures and
    proposals say so in plain words, so a change of quality never passes for a change of speed.

  identity.py      the weights of a model (its GGUF, size, quick fingerprint) and which models of the other engines
                   share them
  registry.py      the engines (installed, switched on, running, VRAM, the process CarlEgid owns) and, for a model,
                   the engines that can serve it with the reason when one cannot (cheap, lazy: nothing at start-up)
  lifecycle.py     starts and stops colibrì / vLLM / Strata, ONLY the processes CarlEgid started itself
                   (data/engines/owned.json); a Strata of its own gives the GPU back with POST /unload first
  ollama_owners.py which models Ollama holds are CarlEgid's own (the only ones it unloads) and which another
                   program's (never unloaded: the calibration waits, a colibrì / vLLM start is refused)
  cache_retention.py  the prompt-cache retention each engine can honor as configured (A63-08): a /v1 client's
                   opt-in checked against it, never changing residency or the engine (off by default)
  preferences.py   the per-user choice of each model (data/engine_preferences.json, versioned, migrated in place)
  routing.py       a chat turn's engine: a manual choice is honoured (the engine started when needed, else the turn
                   goes on the default path with a status event); "auto" asks choose_engine, which is today's choice
                   unless the calibration covers the model
  turn_route.py    the turn's choice as a context variable, read by the llama.cpp backend (no import at start-up),
                   and the turn's attribution every request records (RT-3: engine requested and used, fallback)
  model_states.py  configured / startable / loaded / ready (RT-3): a server model its stopped server alone would list
                   is started for the turn, never refused
  readiness.py     a server CarlEgid started is ready only once it proves it: its weights, tool calls, one real answer
  calibration.py   block E2: while the GPU is free, a short benchmark of each engine of the same weights
                   (calibration_driver.py: repeated, cold apart from warm, medians and p95, each answer's outcome
                   told by calibration_probe.py), stored in data/engine_calibration.json (calibration_store.py: a
                   failed attempt never replaces the last valid measure); a clearly
                   faster engine becomes a proposal the owner accepts or dismisses (proposals.py), and only an
                   accepted one is used by "auto" (engines.calibration, the system job "Engine calibration")
  total_time.py    RT-6 (engines.total_time_selector, off by default): "auto" on the turn's total time per engine
                   (queue, release, load, prompt, generation, likely restarts) with hysteresis and a minimum
                   residency; total_time_select.py gathers its inputs (capabilities, the GPU's holder, health),
                   turn_workload.py the turn's size and kind, engine_health.py the recent failures (decaying)
  native_suspend.py  RT-8 (engines.native_suspend, off by default): the GPU given back by each engine's cheapest native
                   action by measured costs (suspend_adapters.py: llama-server's sleep, Strata's unload, or a stop;
                   vLLM is only stopped; suspend_costs.py: the measured actions and wakes,
                   data/engines/native_suspend.json)
  throughput.py    RT-9 (engines.llamacpp_router, adaptive_parallel, drafter_per_task, param_autocalibration, off by
                   default): llama.cpp's router mode (llamacpp/router_host.py; router_compare.py is RT-10's comparison),
                   slots from the measured headroom (adaptive_slots.py), the drafter by net gain per kind
                   (speeds/drafter_net.py), the last good options of a bounded search (param_space.py, param_tuner.py,
                   calibration_params.py: run only when invoked with the GPU free)
  load_profile.py  RT-5: every start of a server CarlEgid runs measured from the page cache to its first request
                   (load_probe.py reads the OS, load_causes.py names the causes, load_watching.py for lifecycle.py);
                   page_cache_warm.py keeps the cold-loaded GGUFs in the page cache while idle (off by default)

This package imports nothing heavy: the llama.cpp backend reads turn_route only once a route was bound.
"""

from __future__ import annotations

AUTO = "auto"
OLLAMA, LLAMACPP, COLIBRI, VLLM, STRATA = "ollama", "llamacpp", "colibri", "vllm", "strata"
ENGINES = (OLLAMA, LLAMACPP, COLIBRI, VLLM, STRATA)
CHOICES = (AUTO, *ENGINES)
LABELS = {OLLAMA: "Ollama", LLAMACPP: "llama.cpp", COLIBRI: "colibrì", VLLM: "vLLM", STRATA: "Strata"}
SERVERS = (COLIBRI, VLLM, STRATA)   # the engines CarlEgid may start and stop as processes of its own (lifecycle.py)
UNLOADABLE = (STRATA,)              # ... and those that give the GPU back without stopping (POST /unload)
# The ONE alias map of an engine's identity. The live metrics and the call meter name an engine as the program that
# answered (engine/llm/backends/call_metering.ENGINE_NAMES: "llama-server" for CarlEgid's llama-server, "ollama" or
# "" for Ollama); the selector, its preferences, the calibration and the trials name it as above. Every comparison
# of an engine named elsewhere goes through canonical(), never a string compare of the two spellings.
METER_NAMES = {OLLAMA: "ollama", LLAMACPP: "llama-server"}     # the selector's name -> the live metrics' name
_ALIASES = {**{meter: engine for engine, meter in METER_NAMES.items()}, "": OLLAMA, "llama_server": LLAMACPP,
            "llama.cpp": LLAMACPP, "llamacpp-server": LLAMACPP, "colibrì": COLIBRI}


def canonical(name: object) -> str:
    """The selector's name of an engine however it is spelled (case and spaces ignored); an unknown name as given,
    lower-cased (an endpoint's own name, "unknown")."""
    text = str(name or "").strip().lower()
    return _ALIASES.get(text, text)


def meter_name(engine: str) -> str:
    """The live metrics' name of a selector engine (the inverse of canonical for the engines the meter renames)."""
    return METER_NAMES.get(canonical(engine), canonical(engine))



__all__ = ["AUTO", "CHOICES", "COLIBRI", "ENGINES", "LABELS", "LLAMACPP", "METER_NAMES", "OLLAMA", "SERVERS", "STRATA",
           "UNLOADABLE", "VLLM", "canonical", "meter_name"]
