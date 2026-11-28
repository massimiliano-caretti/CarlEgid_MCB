"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.science.chemistry.tools import _existing, _plain
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are, WITH their units and uncertainties (never add numbers of "
               "your own); round only at the end (uncertainty to 1-2 significant figures, the value to the same "
               "decimal), state the assumptions and say whether the check agrees.")


def _agent():
    from engine.domains.science.physics.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _json(data: Any) -> str:
    return to_json(data, indent=None, default=_plain, separators=(", ", ": "), limit=MAX_RESULT_CHARS)


def _result(title: str, data: Any, files: list[Path] | None = None) -> ToolResult:
    text = f"{title} — computed by CarlEgid.\nResult: {_json(data)}"
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


def _helper_failure(answer: dict) -> ToolResult:
    if answer.get("missing"):
        from engine.domains.framework import dependencies

        module = str(answer["missing"]).split(".")[0]
        dep = next((d for d in _agent().dependencies if d.target.split(".")[0] == module), None)
        if dep is not None:
            return ToolResult.failure(dependencies.missing_message(dep))
    return ToolResult.failure(f"not computed: {answer.get('error') or 'unknown error'}")


ERRORS: tuple[type[Exception], ...] = (ValueError, KeyError, TypeError, ZeroDivisionError, OverflowError, OSError,
                                       IndexError)


# --------------------------------------------------------------------------- #
# phys_analyze
# --------------------------------------------------------------------------- #

HELPER_FORMATS = (".h5", ".hdf5", ".he5", ".hdf", ".nxs", ".nx5", ".nc", ".nc4", ".cdf", ".mat", ".ibw", ".pxp",
                  ".root")


def _is_helper_format(path: Path) -> bool:
    import re

    suffix = path.suffix.lower()
    return suffix in HELPER_FORMATS or bool(re.fullmatch(r"\.s\d+p", suffix))


HELPER_DEPENDENCIES = {".mat": ["scipy"], ".ibw": ["igor2"], ".pxp": ["igor2"], ".root": ["uproot"]}


def _format_dependencies(path: Path) -> list[str]:
    import re

    suffix = path.suffix.lower()
    if re.fullmatch(r"\.s\d+p", suffix):
        return ["scikit_rf"]
    return HELPER_DEPENDENCIES.get(suffix, ["h5py"])


def _table_data(args: dict, context: ToolContext) -> tuple[dict, Any, Any, Any, Any]:
    """(table, x, y, sigma_y, sigma_x) of a file: columns by name or 0-based index (x = 0, y = 1 by default);
    sigma_y / sigma_x are columns, or sigma_y_value / sigma_x_value one number for every point."""
    from engine.domains.science.physics import experiment

    path = _existing(args.get("path"), context)
    keys = ["x", "y", "sigma_y", "sigma_x"]
    defaults = {"x": 0, "y": 1}
    wanted = {k: args.get(k, defaults.get(k)) for k in keys if args.get(k, defaults.get(k)) not in (None, "")}
    table = experiment.read_columns(path, list(wanted.values()))
    values = dict(zip(wanted, table["columns"].values()))
    sy = args.get("sigma_y_value") if args.get("sigma_y_value") is not None else values.get("sigma_y")
    sx = args.get("sigma_x_value") if args.get("sigma_x_value") is not None else values.get("sigma_x")
    return {"file": str(path), "columns": table["header"], "rows": table["rows"]}, values["x"], values["y"], sy, sx
