"""Helpers shared by the tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from engine.tools.framework.base import ToolResult, truncate
from engine.domains.engineering.mechanics.main_tools import _clean, _flags
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own); round only at the end, "
               "give the units, the method and its assumptions, the margins, and say whether the check agrees. "
               "These are design-study results, not flight-qualified analyses.")


def _errors() -> tuple[type[Exception], ...]:
    from engine.domains.engineering.astronautics import AstronauticsError
    from engine.domains.engineering.mechanics.units import UnitError

    return (AstronauticsError, UnitError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError,
            OverflowError, np.linalg.LinAlgError)


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None) -> ToolResult:
    clean = _clean(data)
    text = f"{title} — computed by CarlEgid."
    if inputs:
        text += "\nInputs understood (SI): " + "; ".join(inputs)
    text += "\nResult: " + truncate(json.dumps(clean, ensure_ascii=False, separators=(", ", ": ")), MAX_RESULT_CHARS)
    flags = list(dict.fromkeys(_flags(clean)))
    if flags:
        text += "\nATTENTION: " + " | ".join(flags)
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


def _settings(services: SettingsView):
    from engine.core.settings import AstronauticsSettings

    return getattr(services.settings, "astronautics", None) or AstronauticsSettings()
