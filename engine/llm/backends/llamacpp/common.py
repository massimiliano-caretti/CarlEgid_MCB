"""Errors and constants shared by the llama.cpp backend modules."""

from __future__ import annotations

import logging
import re

from engine.llm.backends.interruptions import BackendInterrupted, OllamaError  # noqa: F401 (re-exported)

logger = logging.getLogger("engine.llm.backends.llamacpp")

MB = 1024 * 1024
DOCS_URL = "https://github.com/ggml-org/llama.cpp/blob/master/docs/install.md"


class BackendUnavailable(RuntimeError):
    """
    The backend cannot serve this call: the caller falls back to Ollama. max_context: the largest num_ctx Ollama
    can serve for the model (its native context when the call was YaRN-extended), None = no limit from here.
    """

    max_context: int | None = None


class ModelIncompatible(BackendUnavailable):
    """This llama-server cannot read the model file (e.g. metadata written by Ollama's own converter): not retried."""


# What llama-server prints when the GGUF itself cannot be read (not a memory or start-up problem)
LOAD_ERROR = re.compile(r"error loading model[^\n]*", re.IGNORECASE)


class GpuOutOfMemory(BackendUnavailable):
    """
    llama-server ran out of GPU memory (at its start or on a request): retried once with fewer layers (gpu_fit.py).
    failed_mb: the allocation that failed, as llama.cpp printed it (0 = not printed).
    """

    server = None                     # the failed LlamaServerProcess (stopped), set by the start

    def __init__(self, message: str, failed_mb: int = 0):
        super().__init__(message)
        self.failed_mb = int(failed_mb)


class BackendBusy(BackendUnavailable):
    """Transient: the server is serving another request (not a failure of the model or of its YaRN extension)."""


class LocalModelUnavailable(OllamaError):
    """A local model (llamacpp.local_models) cannot be served: Ollama does not have it, so the call fails clearly."""
