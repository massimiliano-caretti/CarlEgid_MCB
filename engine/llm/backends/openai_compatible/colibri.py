"""
C1a (docs/research/2026-12-07-colibri-compared.md): a colibrì server (`coli serve`) on THIS computer as one more local
backend, OFF by default (remote_models.colibri, engine/core/settings/models.py ColibriSettings).

colibrì is one of the local servers of local_server.py (its docstring says what CarlEgid does with one: loopback
only, health first, tools on, never the router or network users, no confidential-chat dialog, the GPU coordinator's
shared use, chat priority). What is colibrì's own:

  - API on port 8000 by default (`coli serve`); its key, when it was started with one, is in COLI_API_KEY
    (remote_models.colibri.api_key_env: COLI_API_KEY);
  - experts streamed from disk can be slow: 600 s between two streamed pieces by default;
  - it holds its model in the GPU and RAM itself: the owner must not run a colibrì model and a llama-server / Ollama
    model on the GPU at the same time (pick colibrì for the chat, or stop `coli serve` before using the GPU models).

This module keeps colibrì's names for its callers and tests; the code is local_server.py's.
"""

from __future__ import annotations

from typing import Any

from engine.llm.backends.openai_compatible.endpoints import Endpoint
from engine.llm.backends.openai_compatible.local_server import (COLIBRI, HEALTH_TIMEOUT_S, env_key, gpu_use, health_url,
                                                                healthy, loopback_problem, server_endpoints)
from engine.llm.backends.openai_compatible.local_server import settings_of as _settings_of
from engine.llm.backends.openai_compatible.local_server import switched_on as _switched_on

SERVER = COLIBRI
NAME = COLIBRI.name
LABEL = COLIBRI.label
DEFAULT_URL = COLIBRI.default_url


def settings_of(section: Any) -> Any:
    """remote_models.colibri as its settings object (a dict or None in a stand-in: read the same; absent = off)."""
    return _settings_of(COLIBRI, section)


def switched_on(section: Any) -> bool:
    return _switched_on(COLIBRI, section)


def colibri_endpoints(section: Any) -> dict[str, Endpoint]:
    """{"colibri": its endpoint} when remote_models.colibri.enabled and its address is loopback; else {}."""
    return server_endpoints(COLIBRI, section)


__all__ = ["DEFAULT_URL", "HEALTH_TIMEOUT_S", "LABEL", "NAME", "SERVER", "colibri_endpoints", "env_key", "gpu_use",
           "healthy", "health_url", "loopback_problem", "settings_of", "switched_on"]
