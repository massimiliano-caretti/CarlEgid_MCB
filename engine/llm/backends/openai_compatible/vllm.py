"""
A vLLM server (`vllm serve`) on THIS computer as one more local backend, OFF by default (remote_models.vllm,
engine/core/settings/models.py VllmSettings), with the same guarantees as colibrì: it is one of the local servers of
local_server.py (loopback only, health first, tools on, never the router or network users, no confidential-chat
dialog, the GPU coordinator's shared use, chat priority). Its models are listed as "<model>@vllm" (the model name is
vLLM's --served-model-name). What is vLLM's own:

  - API on port 8787 by default here (vLLM's own default, 8000, is colibrì's); GET /health at the server's root;
  - its key, when it was started with --api-key or VLLM_API_KEY: remote_models.vllm.api_key_env names the variable;
  - the context window: its model list reports max_model_len (read like any listed context), else
    remote_models.vllm.context_window, else ollama.num_ctx;
  - images: remote_models.vllm.vision (false by default) sends them as image_url parts, for a multimodal model;
  - its VRAM: vLLM reserves its share of the GPU (--gpu-memory-utilization) when it STARTS and keeps it until it
    stops, whether it answers or not. On an 8 GB card it cannot run beside an Ollama or llama-server model: start
    vLLM for a vLLM chat, stop it (Ctrl+C) before going back to the other models.

CarlEgid does not install vLLM; it starts and stops it only with the engine selector on (engines.selector,
engine/llm/engines/lifecycle.py; docs/CLIENTS.md has the command tested on this machine).
"""

from __future__ import annotations

from typing import Any

from engine.llm.backends.openai_compatible.endpoints import Endpoint
from engine.llm.backends.openai_compatible.local_server import VLLM, server_endpoints
from engine.llm.backends.openai_compatible.local_server import settings_of as _settings_of
from engine.llm.backends.openai_compatible.local_server import switched_on as _switched_on

SERVER = VLLM
NAME = VLLM.name
LABEL = VLLM.label
DEFAULT_URL = VLLM.default_url


def settings_of(section: Any) -> Any:
    """remote_models.vllm as its settings object (absent = off)."""
    return _settings_of(VLLM, section)


def switched_on(section: Any) -> bool:
    return _switched_on(VLLM, section)


def vllm_endpoints(section: Any) -> dict[str, Endpoint]:
    """{"vllm": its endpoint} when remote_models.vllm.enabled and its address is loopback; else {}."""
    return server_endpoints(VLLM, section)


__all__ = ["DEFAULT_URL", "LABEL", "NAME", "SERVER", "settings_of", "switched_on", "vllm_endpoints"]
