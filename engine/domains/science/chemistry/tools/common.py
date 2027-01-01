"""Helpers shared by the tools."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never round them into different facts or add numbers of "
               "your own); round only at the end with the significant figures the data allow, state the assumptions "
               "and say whether the check agrees.")


def _agent():
    from engine.domains.science.chemistry.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _nested_paths(tool: Tool, arguments: dict, context: ToolContext, keys: tuple[str, ...]) -> list[Path]:
    """The paths of the call, also those given inside "args" (the permission checks see every file read)."""
    args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
    paths = []
    for key in keys:
        for value in (arguments.get(key), args.get(key)):
            path = _path(value, context) if isinstance(value, str) else None
            if path is not None and path not in paths:
                paths.append(path)
    return paths


def _plain(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _json(data: Any) -> str:
    return to_json(data, indent=None, default=_plain, separators=(", ", ": "), limit=MAX_RESULT_CHARS)


def _result(title: str, data: Any, files: list[Path] | None = None) -> ToolResult:
    text = f"{title} — computed by CarlEgid.\nResult: {_json(data)}"
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


def _path(raw: Any, context: ToolContext) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    text = str(raw or "").strip()
    return resolve_code_path(text, context) if text else None


def _existing(raw: Any, context: ToolContext, what: str = "file") -> Path:
    path = _path(raw, context)
    if path is None:
        raise ValueError(f"give the {what} path")
    if not path.exists():
        raise ValueError(f"{path} does not exist")
    return path


def _call(function: Callable, args: dict) -> Any:
    """function(**args) with a clear message when the arguments do not fit its signature."""
    signature = inspect.signature(function)
    try:
        signature.bind(**args)
    except TypeError as exc:
        accepted = ", ".join(name for name in signature.parameters)
        raise ValueError(f"arguments do not fit ({exc}); accepted: {accepted}") from None
    return function(**args)


# TypeError too: a wrong argument type from the model (None, a list for a number) is a clear refusal, not a crash
ERRORS: tuple[type[Exception], ...] = (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError, OSError)


# --------------------------------------------------------------------------- #
# chem_analyze
# --------------------------------------------------------------------------- #

def chemistry_settings(context: ToolContext):
    from engine.core.settings import ChemistrySettings

    services: SettingsView = context.services
    return getattr(services.settings, "chemistry", None) or ChemistrySettings()


# --------------------------------------------------------------------------- #
# Structures: RDKit, OPSIN, OSRA, Open Babel
# --------------------------------------------------------------------------- #

def _helper_failure(answer: dict) -> ToolResult:
    if answer.get("missing"):
        from engine.domains.framework import dependencies

        module = str(answer["missing"]).split(".")[0]
        dep = next((d for d in _agent().dependencies if d.target == module), None)
        if dep is not None:
            return ToolResult.failure(dependencies.missing_message(dep))
    return ToolResult.failure(f"not computed: {answer.get('error') or 'unknown error'}")


def _molecule_files(args: dict, context: ToolContext) -> list[Path]:
    path = args.get("file")
    if not path:
        return []
    resolved = _existing(path, context)
    args["file"] = str(resolved)
    return [resolved]
