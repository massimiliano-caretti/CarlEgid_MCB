"""
A model server on THIS computer as one more local backend: colibrì (remote_models.colibri, colibri.py), vLLM
(remote_models.vllm, vllm.py) and Strata (remote_models.strata, strata.py), each OFF by default
(engine/core/settings/models.py LOCAL_SERVER_SETTINGS).

Each speaks the OpenAI protocol (/v1/chat/completions, /v1/models; GET /health at the server's root), so each is an
endpoint of the OpenAI-compatible backend named after it: its models are listed as "<model>@<name>". What sets them
apart from the owner's endpoints (remote_models.endpoints) and the panel's providers:

  - loopback only: an address that is not 127.0.0.0/8, ::1 or localhost is refused (logged once, nothing listed), so
    it never becomes a remote provider by mistake; the address is the setting's, never the secret store's;
  - no key by default; with `api_key_env` set, the key is read from that environment variable (else from the secret
    store, data/secrets/remote_model_<name>) and sent as "Authorization: Bearer";
  - health first: before its model list is read, GET <server>/health with a short timeout; a server that is not
    running lists nothing and logs one line when its state changes (no error at every refresh);
  - tool calls on; never the automatic router, never a user connected from the network; the confidential-chat
    dialog is not asked (nothing leaves this computer, engine/agents/loop/remote_gate.py);
  - the turn's reasoning choice reaches it as it reaches an Ollama model: its models are listed with the "thinking"
    capability, so the agent loop decides `think` per request (effort, adaptive thinking), and each server gets it in
    the fields it reads (LocalServer.reasoning, wire.reasoning_fields); a request without a choice sends none;
  - its own GPU / RAM (Endpoint.local_gpu): the server loads and holds the model itself, and CarlEgid cannot unload
    it (Strata can: POST /unload, used only on a Strata CarlEgid started, engine/llm/engines/lifecycle.py). What
    CarlEgid does:
      * every request takes the GPU coordinator's shared use (as llama-server does), so a ComfyUI generation (images,
        video, music) waits for its answer to end and its request waits behind a queued generation;
      * at the start of a turn on its model a background GPU job (a fine-tuning run) is asked to give the VRAM back
        and an idle llama-server of another model is stopped (engine/llm/residency/chat_priority.py), as for any
        local chat model.
    What it cannot do: know how much memory the server holds. The residency policy counts its model as taking no
    memory, so Ollama or llama-server may still load a model beside it (a side call on another model, a delegation).
    The owner must not run such a model and a llama-server / Ollama model on the GPU at the same time.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from engine.llm.backends.openai_compatible.endpoints import (EFFORT_FIELD, EFFORT_LEVEL, OPENAI, TEMPLATE_SWITCH,
                                                             Endpoint)

logger = logging.getLogger(__name__)

HEALTH_TIMEOUT_S = 2.0
_refused: set[tuple[str, str]] = set()           # (server, address) already logged as refused (one warning each)


@dataclass(frozen=True)
class LocalServer:
    """One kind of model server the owner starts on this computer."""
    name: str                     # endpoint name and settings key: models "<model>@<name>", remote_models.<name>
    label: str                    # what the panel and the messages call it
    default_url: str              # its OpenAI-compatible base when the setting leaves the address empty
    start_command: str            # named when it does not answer ("start it with `...`")
    reasoning: str = ""           # how it takes the turn's reasoning choice (endpoints.EFFORT_FIELD / TEMPLATE_SWITCH,
                                  # wire.reasoning_fields); "" = nothing sent, the server's own default


# The reasoning fields each server reads (read in their code, 2026-12-08):
#   colibrì  its API reasons only when asked (`reasoning_effort` other than none / off, or `enable_thinking: true`),
#            except the families whose template thinks by default (Qwen3.8, Muse, GLM-5.3, MiMo, LFM3, Qwen4).
#            On: `reasoning_effort` low / medium / high (every family accepts these three; "none" is refused by
#            Mistral-Large-4); off: `enable_thinking: false` (the lowest effort where a family cannot switch off).
#   vLLM     a Qwen3-style template thinks by default; `chat_template_kwargs.enable_thinking` switches it (a template
#            without the variable ignores it), as CarlEgid's own llama-server is asked. No `reasoning_effort`: a
#            Mistral tokenizer refuses it before v15. A Mistral tokenizer (--tokenizer-mode mistral) refuses any
#            chat_template_kwargs: serve such a model with the HF tokenizer.
#   Strata   `reasoning_effort` none / low / medium / high (its server's own field, every model family it serves).
COLIBRI = LocalServer(name="colibri", label="colibrì", default_url="http://127.0.0.1:8000/v1",
                      start_command="coli serve", reasoning=EFFORT_FIELD)
VLLM = LocalServer(name="vllm", label="vLLM", default_url="http://127.0.0.1:8787/v1", start_command="vllm serve",
                   reasoning=TEMPLATE_SWITCH)
STRATA = LocalServer(name="strata", label="Strata", default_url="http://127.0.0.1:8797/v1",
                     start_command="strata serve --profile <run config> --offline", reasoning=EFFORT_LEVEL)
SERVERS: dict[str, LocalServer] = {server.name: server for server in (COLIBRI, VLLM, STRATA)}


def settings_of(server: LocalServer, section: Any) -> Any:
    """remote_models.<name> as its settings object (a dict or None in a stand-in: read the same; absent = off)."""
    from engine.core.settings.models import local_server_settings

    return local_server_settings(server.name, getattr(section, server.name, None) if section is not None else None)


def switched_on(server: LocalServer, section: Any) -> bool:
    return bool(getattr(settings_of(server, section), "enabled", False))


def url_of(server: LocalServer, config: Any) -> str:
    """The configured address, else the server's default; no trailing slash."""
    return str(getattr(config, "url", "") or server.default_url).strip().rstrip("/")


def loopback_problem(url: str) -> str:
    """"" when `url` is http(s) to this computer's loopback, else why it is refused."""
    try:
        parts = urlsplit(str(url or "").strip())
        host = parts.hostname or ""
    except ValueError as exc:
        return f"not an address: {exc}"
    if parts.scheme not in ("http", "https") or not host:
        return "not an http(s) address"
    if host.lower() == "localhost":
        return ""
    try:
        if ipaddress.ip_address(host).is_loopback:
            return ""
    except ValueError:
        pass
    return f"{host} is not this computer's loopback (127.0.0.1, ::1 or localhost)"


def server_endpoints(server: LocalServer, section: Any) -> dict[str, Endpoint]:
    """{name: its endpoint} when remote_models.<name>.enabled and its address is loopback; else {}."""
    if not switched_on(server, section):
        return {}
    config = settings_of(server, section)
    url = url_of(server, config)
    problem = loopback_problem(url)
    if problem:
        if (server.name, url) not in _refused:
            _refused.add((server.name, url))
            logger.warning("remote_models.%s refused: %s (%s is used only on this computer)", server.name, problem,
                           server.label)
        return {}
    return {server.name: Endpoint(name=server.name, base_url=url, provider=OPENAI, router=False, network_users=False,
                                  tools=True, vision=bool(getattr(config, "vision", False)), owner_only=False,
                                  local_gpu=True, context_window=int(getattr(config, "context_window", 0) or 0),
                                  timeout_s=float(getattr(config, "timeout_s", 0) or 600),
                                  api_key_env=str(getattr(config, "api_key_env", "") or "").strip(),
                                  reasoning=server.reasoning)}


def local_server_endpoints(section: Any) -> dict[str, Endpoint]:
    """The endpoints of every local server switched on (colibrì, vLLM, Strata)."""
    found: dict[str, Endpoint] = {}
    for server in SERVERS.values():
        found.update(server_endpoints(server, section))
    return found


def server_of(name: str) -> LocalServer:
    """The server an endpoint name stands for (an unknown name: a server of that name, started by hand)."""
    return SERVERS.get(name) or LocalServer(name=name, label=name, default_url="", start_command=name)


def env_key(entry: Endpoint) -> str:
    """The key in the environment variable named by api_key_env ("" when unset or not named)."""
    return os.environ.get(entry.api_key_env, "").strip() if entry.api_key_env else ""


def health_url(base_url: str) -> str:
    """GET /health sits at the server's root: http://127.0.0.1:8000/v1 -> http://127.0.0.1:8000/health."""
    parts = urlsplit(base_url.rstrip("/"))
    path = parts.path[:-3] if parts.path.endswith("/v1") else parts.path
    return urlunsplit((parts.scheme, parts.netloc, f"{path.rstrip('/')}/health", "", ""))


async def healthy(client: httpx.AsyncClient, base_url: str) -> bool:
    """The server answers GET /health with 200 within HEALTH_TIMEOUT_S. Never raises."""
    try:
        response = await client.get(health_url(base_url), timeout=HEALTH_TIMEOUT_S)
    except (httpx.HTTPError, OSError) as exc:
        logger.debug("Local server health not read at %s: %s", base_url, exc)
        return False
    return response.status_code == 200


def gpu_use(entry: Endpoint, ollama: Any):
    """The GPU coordinator's shared use for a request to a local_gpu endpoint (a generation waits for it), else a
    no-op context."""
    gpu = getattr(ollama, "gpu", None) if entry.local_gpu else None
    shared = getattr(gpu, "shared", None)
    if not callable(shared):
        return nullcontext()
    from engine.llm.residency.gpu_coordinator import shared_use      # counted per server with the runtime coordinator

    return shared_use(gpu, entry.name)


__all__ = ["COLIBRI", "HEALTH_TIMEOUT_S", "LocalServer", "SERVERS", "STRATA", "VLLM", "env_key", "gpu_use",
           "health_url", "healthy", "local_server_endpoints", "loopback_problem", "server_endpoints", "server_of",
           "settings_of", "switched_on", "url_of"]
