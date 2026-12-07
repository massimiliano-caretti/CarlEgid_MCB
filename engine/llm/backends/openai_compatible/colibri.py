"""
C1a (docs/research/2026-12-07-colibri-compared.md): a colibrì server (`coli serve`) on THIS computer as one more local
backend, OFF by default (remote_models.colibri, engine/core/settings/models.py ColibriSettings).

colibrì speaks the OpenAI protocol (/v1/chat/completions, /v1/models; GET /health at the server's root), so it is an
endpoint of the OpenAI-compatible backend named "colibri": its models are listed as "<model>@colibri". What sets it
apart from the owner's endpoints and the panel's providers:

  - loopback only: an address that is not 127.0.0.0/8, ::1 or localhost is refused (logged, nothing listed), so it
    never becomes a remote provider by mistake; the address is the setting's, never the secret store's;
  - no key by default; with `api_key_env` set (colibrì reads COLI_API_KEY), the key is read from that environment
    variable (else from the secret store, data/secrets/remote_model_colibri) and sent as "Authorization: Bearer";
  - health first: before its model list is read, GET <server>/health with a short timeout; a server that is not
    running lists nothing and logs one line when its state changes (no error at every refresh);
  - tool calls on (colibrì supports them on most engines); never the automatic router, never a user connected from
    the network; the confidential-chat dialog is not asked (nothing leaves this computer, remote_gate.py);
  - its own GPU / RAM: colibrì loads and holds the model itself, and CarlEgid cannot unload it. What CarlEgid does:
      * every request takes the GPU coordinator's shared use (as llama-server does), so a ComfyUI generation (images,
        video, music) waits for a colibrì answer to end and a colibrì request waits behind a queued generation;
      * at the start of a turn on a colibrì model a background GPU job (a fine-tuning run) is asked to give the VRAM
        back and an idle llama-server of another model is stopped (engine/llm/residency/chat_priority.py), as for
        any local chat model.
    What it cannot do: know how much memory colibrì holds. The residency policy counts a colibrì model as taking
    no memory, so Ollama or llama-server may still load a model beside it (a side call on another model, a
    delegation). The owner must not run a colibrì model and a llama-server / Ollama model on the GPU at the same
    time: pick colibrì for the chat, or stop `coli serve` before using the GPU models.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from contextlib import nullcontext
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from engine.llm.backends.openai_compatible.endpoints import OPENAI, Endpoint

logger = logging.getLogger(__name__)

NAME = "colibri"
LABEL = "colibrì"
DEFAULT_URL = "http://127.0.0.1:8000/v1"
HEALTH_TIMEOUT_S = 2.0
_refused: set[str] = set()                       # addresses already logged as refused (one warning each)


def settings_of(section: Any) -> Any:
    """remote_models.colibri as its settings object (a dict or None in a stand-in: read the same; absent = off)."""
    from engine.core.settings.models import colibri_settings

    return colibri_settings(getattr(section, NAME, None) if section is not None else None)


def switched_on(section: Any) -> bool:
    return bool(getattr(settings_of(section), "enabled", False))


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


def colibri_endpoints(section: Any) -> dict[str, Endpoint]:
    """{"colibri": its endpoint} when remote_models.colibri.enabled and its address is loopback; else {}."""
    if not switched_on(section):
        return {}
    config = settings_of(section)
    url = str(getattr(config, "url", "") or DEFAULT_URL).strip().rstrip("/")
    problem = loopback_problem(url)
    if problem:
        if url not in _refused:
            _refused.add(url)
            logger.warning("remote_models.colibri refused: %s (colibrì is used only on this computer)", problem)
        return {}
    return {NAME: Endpoint(name=NAME, base_url=url, provider=OPENAI, router=False, network_users=False, tools=True,
                           vision=False, owner_only=False, local_gpu=True,
                           context_window=int(getattr(config, "context_window", 0) or 0),
                           timeout_s=float(getattr(config, "timeout_s", 0) or 600),
                           api_key_env=str(getattr(config, "api_key_env", "") or "").strip())}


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
        logger.debug("colibrì health not read: %s", exc)
        return False
    return response.status_code == 200


def gpu_use(entry: Endpoint, ollama: Any):
    """The GPU coordinator's shared use for a request to a local_gpu endpoint (a generation waits for it), else a
    no-op context."""
    gpu = getattr(ollama, "gpu", None) if entry.local_gpu else None
    shared = getattr(gpu, "shared", None)
    return shared() if callable(shared) else nullcontext()


__all__ = ["DEFAULT_URL", "HEALTH_TIMEOUT_S", "LABEL", "NAME", "colibri_endpoints", "env_key", "gpu_use", "healthy",
           "health_url", "loopback_problem", "settings_of", "switched_on"]
