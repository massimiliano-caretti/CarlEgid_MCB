"""Helpers shared by the tools."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any


from engine.domains.framework.spec import OnlineService
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.core.service_views import ModelAccess, SettingsView


MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these values as they are (never add numbers of your own), with the seeds / runs they come "
               "from; say plainly when a difference is NOT significant and what could not be computed.")
HF_DOWNLOAD = OnlineService("huggingface_download", "Hugging Face Hub (downloads)",
                            "downloading model weights or datasets the user asked for", consent=True,
                            note="large files; licence shown first; pickle checkpoints are never downloaded")
ARXIV = OnlineService("arxiv", "arXiv", "papers of the field, through the science_db tool (source=arxiv)",
                      consent=False, note="public; the search terms are sent")


def _agent():
    from engine.domains.science.mlresearch.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    problem = dependencies.require(_agent(), keys, services.settings)
    return problem + _elsewhere(context) if problem and "torch" in keys else problem


def _settings(context: ToolContext):
    from engine.domains.science.mlresearch import ml_settings

    services: SettingsView = context.services
    return ml_settings(services.settings)


def _plain(value: Any) -> Any:
    try:
        import numpy as np

        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, np.ndarray):
            return value.tolist()
    except ImportError:                                               # pragma: no cover
        pass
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


def _args(arguments: dict) -> dict:
    return arguments.get("args") if isinstance(arguments.get("args"), dict) else {}


def _nested(tool: Tool, arguments: dict, context: ToolContext, keys: tuple[str, ...]) -> list[Path]:
    """Every path of the call, also inside "args" and lists (the permission checks see every file read)."""
    found: list[Path] = []
    args = _args(arguments)
    for key in keys:
        for value in (arguments.get(key), args.get(key)):
            values = value if isinstance(value, list) else list(value.values()) if isinstance(value, dict) else [value]
            for item in values:
                path = _path(item, context) if isinstance(item, str) else None
                if path is not None and path not in found:
                    found.append(path)
    return found


ERRORS: tuple[type[Exception], ...] = (ValueError, TypeError, KeyError, ZeroDivisionError, OverflowError, OSError,
                                       IndexError)


def _outputs(context: ToolContext) -> Path:
    folder = context.workspace / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _elsewhere(context: ToolContext | None) -> str:
    from engine.domains.science.mlresearch import torch_elsewhere

    services: SettingsView = context.services
    found = torch_elsewhere(services.settings) if context is not None else ""
    return (f". PyTorch IS installed in {found}: tell the user they can set mlresearch.python to it"
            if found else "")


def _helper_failure(answer: dict, context: ToolContext | None = None) -> ToolResult:
    if answer.get("missing"):
        from engine.domains.framework import dependencies

        module = str(answer["missing"]).split(".")[0]
        dep = next((d for d in _agent().dependencies if d.target.split(".")[0] == module), None)
        if dep is not None:
            return ToolResult.failure(dependencies.missing_message(dep) + " (in the training Python, "
                                      "mlresearch.python)" + _elsewhere(context))
    return ToolResult.failure(f"not computed: {answer.get('error') or 'unknown error'}")


# --------------------------------------------------------------------------- #
# ml_budget / ml_free_vram
# --------------------------------------------------------------------------- #

async def measured_vram(context: ToolContext) -> dict:
    """Free / total VRAM (nvidia-smi) and the Ollama models holding it (their VRAM share)."""
    from engine.llm.residency.gpu_memory import query_gpu_memory

    memory = await query_gpu_memory()
    loaded = []
    try:
        services: ModelAccess = context.services
        for model in await services.ollama.list_running():
            loaded.append({"model": model.get("name") or model.get("model"),
                           "vram_mb": round(float(model.get("size_vram") or 0) / 2**20)})
    except Exception:                                                 # Ollama not reachable: nothing loaded known
        pass
    return {"measured": memory.available, "free_mb": memory.free_mb, "total_mb": memory.total_mb,
            "used_mb": memory.used_mb, "ollama_models": loaded,
            "ollama_vram_mb": sum(m["vram_mb"] for m in loaded)}


# --------------------------------------------------------------------------- #
# ml_runs / ml_log
# --------------------------------------------------------------------------- #

def _store(args: dict, context: ToolContext) -> Path:
    from engine.domains.science.mlresearch import registry

    project = _path(args.get("project"), context) or context.code_root
    return registry.store_of(project, str(_settings(context).registry_dir or registry.STORE))


def _chart(series: list[dict], metric: str, folder: Path, log_y: bool = False) -> Path:
    from engine.domains.science.chemistry.plots import chart

    lines = []
    for item in series:
        y = [math.log10(v) if log_y and v > 0 else (float("nan") if log_y else v) for v in item["y"]]
        lines.append({"x": item["x"], "y": y, "label": item["label"], "style": "line"})
    return chart(lines, folder, f"{metric}_curves", title=metric, xlabel="step",
                 ylabel=f"log10 {metric}" if log_y else metric)
