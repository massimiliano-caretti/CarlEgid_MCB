"""
Ollama's limit of loaded models as the Ollama server really uses it (review 2026-10-29).

OLLAMA_MAX_LOADED_MODELS is a variable of the Ollama SERVER's environment: CarlEgid's own environment (the previous
reading) usually does not have it, or has a value the service never saw. In this order, without any I/O on the event
loop beyond one small file read:

  0. the setting ollama.max_loaded_models when it is a positive integer (a remote or containerised Ollama, whose
     environment CarlEgid cannot see); empty / null = the detection below;
  1. the systemd override written by scripts/install/ollama_tuning.sh (memory_planner/policy.OLLAMA_OVERRIDE_FILE);
  2. the environment the tuning check detected (ollama_tuning: /proc/<ollama pid>/environ when readable, the systemd
     unit, launchctl, the Windows user variables), run by the start-up warm-up and cached;
  3. CarlEgid's environment (a server started from the same shell);
  4. Ollama's default (3 per GPU).
"""

from __future__ import annotations

import os
import re

# Ollama's default limit of loaded models (per GPU) when OLLAMA_MAX_LOADED_MODELS is not visible
DEFAULT_MAX_LOADED_MODELS = 3
VARIABLE = "OLLAMA_MAX_LOADED_MODELS"


def _positive(raw) -> int | None:
    text = str(raw or "").strip()
    return int(text) if text.isdigit() and int(text) > 0 else None


def _override_value() -> int | None:
    from engine.llm.residency.memory_planner.policy import OLLAMA_OVERRIDE_FILE
    try:
        match = re.search(VARIABLE + r"=(\d+)", OLLAMA_OVERRIDE_FILE.read_text())
    except OSError:
        return None
    return _positive(match.group(1)) if match else None


def _detected_value() -> int | None:
    from engine.llm.residency import ollama_tuning
    cache = ollama_tuning._cache
    environment = (cache[1].get("environment") or {}) if cache else {}
    return _positive(environment.get(VARIABLE))


SOURCE_SETTING, SOURCE_DETECTED, SOURCE_DEFAULT = "setting", "detected", "default"


def configured_limit(value) -> int | None:
    """ollama.max_loaded_models as a limit: a positive integer, None for empty / null / anything else (detection)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    return _positive(value)


def max_loaded_limit(setting=None) -> tuple[int, str]:
    """(limit, source): source "setting" (ollama.max_loaded_models), "detected" (Ollama's environment as the server
    uses it) or "default" (nothing visible: Ollama's default of 3)."""
    configured = configured_limit(setting)
    if configured:
        return configured, SOURCE_SETTING
    detected = _override_value() or _detected_value() or _positive(os.environ.get(VARIABLE))
    return (detected, SOURCE_DETECTED) if detected else (DEFAULT_MAX_LOADED_MODELS, SOURCE_DEFAULT)


def max_loaded_models(setting=None) -> int:
    """The number of models Ollama keeps loaded at once (module docstring for the sources). setting: the value of
    ollama.max_loaded_models (None / empty = detected)."""
    return max_loaded_limit(setting)[0]
