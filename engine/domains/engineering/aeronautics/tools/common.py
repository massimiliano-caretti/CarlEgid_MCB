"""Helpers shared by the tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.engineering.mechanics.main_tools import _clean, _flags
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own); give the units, the "
               "assumptions and the margins, and say whether the check agrees. Results are for study and design, "
               "NOT for real flight decisions: the aircraft's official manuals and data, and the authorities, rule.")


def _agent():
    from engine.domains.engineering.aeronautics.agent import AGENT

    return AGENT


def _settings(context: ToolContext):
    from engine.domains.engineering.aeronautics import aeronautics_settings

    services: SettingsView = context.services
    return aeronautics_settings(services.settings)


def _errors() -> tuple[type[Exception], ...]:
    from engine.domains.engineering.aeronautics import AeroError
    from engine.domains.science.physics.experiment import FitError

    return (AeroError, FitError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, OverflowError,
            np.linalg.LinAlgError)


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None,
            notes: list[str] | None = None) -> ToolResult:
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
    if notes:
        text += "\nNotes:\n" + "\n".join(f"- {n}" for n in notes)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


def _outputs(context: ToolContext) -> Path:
    folder = context.workspace / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --------------------------------------------------------------------------- #
# aero_file
# --------------------------------------------------------------------------- #

TEXT_LIMIT = 20 * 1024 * 1024


def _read_text(path: Path) -> str:
    from engine.domains.engineering.aeronautics import AeroError

    check_size(path, TEXT_LIMIT, AeroError, "{name} is larger than {mb} MB")
    return path.read_text(encoding="utf-8", errors="replace")


def _track_points(path: Path, kind: str, context: ToolContext) -> list[dict]:
    from engine.domains.engineering.aeronautics import AeroError, logs, navigation

    if kind == "igc":
        fixes = navigation.read_igc(_read_text(path))["_fixes"]
        source = "gnss_alt" if all(f["pressure_alt"] == 0 for f in fixes) else "pressure_alt"
        return [{"lat": f["lat"], "lon": f["lon"], "alt": f[source], "t": f["t"]} for f in fixes]
    if kind in ("ulog", "dataflash"):
        options = _settings(context)
        log = logs.read_log(path, int(options.max_log_rows), int(options.max_log_mb) * 1024 * 1024)
        return [{"lat": p["lat"], "lon": p["lon"], "alt": p["alt"], "t": p["time_s"]} for p in logs.track(log)]
    raise AeroError(f"no track in a {kind} file (IGC, .ulg or .bin)")
