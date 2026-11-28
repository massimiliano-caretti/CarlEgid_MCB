"""
The model CarlEgid's own llama-server serves counts as resident (engine/llm/residency/residency.py).

The residency policy reads what Ollama has loaded (/api/ps) to decide whether an auxiliary model fits beside the model
of the turn, must wait for idle, or runs on the resident model. A model served by llama-server (engine/llm/backends/
llamacpp) is not in that list. Found live: during a coding turn on qwen3-coder:30b through llama-server no model was
"resident", so the side calls on qwen3.5:4b (title, memory extraction, localization picks, knowledge summary) ran at
once, and a 4B that did not fit beside the idle server took its VRAM between two steps (llamacpp.yield_to_ollama,
backend_yield.py): the next step started the server again and read the whole prompt cold.

The running server is reported like an /api/ps entry (LlamaCppBackend.served_model: name, size = size_vram = the VRAM
measured at its start, its context) and the usual decisions follow: an auxiliary model that does not fit in the free
VRAM beside it is deferred until idle, as `residency.defer_side_calls` keeps side calls off an active chat's model;
one that fits runs at once; the server's model is the resident one when a job may use it, with the server's context
as its num_ctx (the server keeps a request whose need fits its context). No backend, or no server: nothing changes.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def served_entries(backend) -> list[dict]:
    """/api/ps-like entries of the model the backend serves ([] without a backend, a server, or when it cannot tell)."""
    served = getattr(backend, "served_model", None)
    if served is None:
        return []
    try:
        entry = served()
    except Exception as exc:                          # a help for the decision: never its failure
        logger.debug("llama-server model not counted as resident: %s", exc)
        return []
    return [entry] if entry else []
