"""
A user's OpenAI-compatible endpoint as a main chat model (remote_models: off by default; backend.py says how it plugs
in, endpoints.py how the models are named, wire.py the wire format, errors.py the failures; local_server.py a model
server on this computer: colibri.py, vllm.py, strata.py).
"""
# ruff: noqa: F401

from __future__ import annotations

from engine.llm.backends.openai_compatible.backend import OpenAICompatibleBackend, attach_remote_models
from engine.llm.backends.openai_compatible.endpoints import (PROVIDER, REMOTE_SOURCE, Endpoint, model_name,
                                                             split_name)
from engine.llm.backends.openai_compatible.errors import RemoteModelError


def is_remote(info) -> bool:
    """A ModelInfo (or anything with `source`) of a remote model."""
    return getattr(info, "source", "") == REMOTE_SOURCE
