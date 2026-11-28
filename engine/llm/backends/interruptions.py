"""
Errors every model backend may raise and the agent loop handles, kept out of any one backend's package so the loop
imports no backend (a minimal engine never loads llama.cpp: tests/unit/app/test_features.py).
"""

from __future__ import annotations


class BackendInterrupted(RuntimeError):
    """
    The backend stopped in the middle of an answer (live 2026-10-24 00:03: llama-server closed the connection mid-
    stream and the turn ended with no answer). The step can be asked again: the agent loop withdraws the partial
    answer, pauses the backend for the model (cooldown_until) and repeats the call once, which then goes to Ollama.
    """

    def __init__(self, model: str, message: str):
        super().__init__(message)
        self.model = model


class OllamaError(RuntimeError):
    """Error returned by the Ollama server."""


class ModelTimeoutError(OllamaError):
    """No data within the read timeout (the chat loop retries it, engine/agents/loop/model_stall.py)."""


__all__ = ["BackendInterrupted", "ModelTimeoutError", "OllamaError"]
