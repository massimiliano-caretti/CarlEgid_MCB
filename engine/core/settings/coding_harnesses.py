"""Settings of the coding harnesses CarlEgid can hand a coding task to (engine/coding/harnesses): pi, OpenCode, Hermes."""

from __future__ import annotations

from dataclasses import dataclass, field


def _default_models() -> dict[str, str]:
    # Each harness runs the model adapter trained inside it (the harness-hub RL LoRA adapters)
    return {"pi": "qwen3.8:27b-pi", "opencode": "qwen3.8:27b-opencode", "hermes": "qwen3.8:27b-hermes"}


@dataclass
class CodingHarnessesSettings:
    """
    delegate_to_harness: an external coding agent (pi, OpenCode, Hermes Agent) runs one task in the chat's project,
    sandboxed like run_shell, against a local model through CarlEgid's /v1. OFF by default (the owner's check first).
    """
    enabled: bool = False
    default: str = "opencode"                  # the harness of harness="auto": pi | opencode | hermes
    # The OpenAI-compatible endpoint the harness calls; "" = CarlEgid's own /v1 (server.engine_host:engine_port)
    base_url: str = ""
    models: dict[str, str] = field(default_factory=_default_models)    # harness -> model alias
    binaries: dict[str, str] = field(default_factory=dict)            # harness -> program path ("" / missing = PATH)
    timeout_s: int = 1800                      # one delegated task is stopped after this many seconds
    max_steps: int = 100                       # the step budget the harness is given where it takes one
    diff_chars: int = 12000                    # the diff shown in the chat is cut here (the full one stays in git)
