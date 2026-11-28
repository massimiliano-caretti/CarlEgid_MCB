"""The MlInspectTool tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import ERRORS, _args, _existing, _nested, _result


# --------------------------------------------------------------------------- #
# ml_inspect
# --------------------------------------------------------------------------- #

class MlInspectTool(DomainTool):
    name = "ml_inspect"
    group = "science"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True
    path_arguments = ("path",)
    description = (
        "Reads model and log files with CarlEgid's own parsers, without running code from them (nothing written): "
        "file (.safetensors / .gguf / .onnx headers; .pt .pth .ckpt .bin zip checkpoints through a restricted "
        "unpickler that builds no object and flags code references; TensorBoard event files: scalar tags), folder "
        "(a Hugging Face model folder: config, shape, weight files, licence, pickle weights flagged; or a "
        "TensorBoard log folder), licence (the licence of a folder / file / identifier and whether commercial use "
        "or redistribution is allowed, from CarlEgid's licence table; unknown and custom licences: read the terms). "
        "Architecture arithmetic: ml_arch; Hub metadata: ml_hub. Each operation's arguments: find_tools "
        "'ml_inspect <operation>'.")
    operations = specs.INSPECT_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_inspect", extra={
        "path": {"type": "string", "description": "The model / log file or folder"}})
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("path",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Model file inspection: {path}", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        raw = arguments.get("path") or args.get("path")
        try:
            if operation == "file":
                data = await asyncio.to_thread(self._file, _existing(raw, context))
            elif operation == "folder":
                data = await asyncio.to_thread(self._folder, _existing(raw, context, "folder"))
            elif operation == "licence":
                data = await asyncio.to_thread(self._licence, raw, args, context)
            else:
                return ToolResult.failure("operation: file, folder or licence")
        except ERRORS as exc:
            return ToolResult.failure(f"not read: {exc}")
        return _result(f"ml_inspect {operation}", data)

    @staticmethod
    def _file(path: Path) -> dict:
        from engine.domains.science.mlresearch import formats

        data = formats.inspect(path)
        if data.get("format") == "tensorboard":
            data = {k: v for k, v in data.items() if k != "series"}
        if data.get("license"):
            from engine.domains.science.mlresearch.licences import classify

            data["licence_check"] = classify(str(data["license"]))
        return data

    @staticmethod
    def _folder(path: Path) -> dict:
        from engine.domains.science.mlresearch import budget, formats
        from engine.domains.science.mlresearch.datasets import read_licence

        if not path.is_dir():
            raise ValueError(f"{path} is not a folder")
        if (path / "config.json").is_file():
            shape = budget.shape_from_folder(path)
            config = json.loads((path / "config.json").read_text(encoding="utf-8"))
            weights = sorted(p.name for p in path.iterdir() if p.suffix in (".safetensors", ".bin", ".pt", ".pth"))
            pickles = [w for w in weights if not w.endswith(".safetensors")]
            return {"kind": "Hugging Face model folder", "model_type": config.get("model_type"),
                    "architectures": config.get("architectures"), "shape": shape.__dict__,
                    "weight_files": weights[:40], "licence": read_licence(path),
                    **({"pickle_weights": pickles, "note": "pickle weights (.bin / .pt): load them only from a "
                        "trusted source, or use the .safetensors files"} if pickles else {})}
        try:
            data = formats.read_tensorboard(path)
            return {k: v for k, v in data.items() if k != "series"}
        except formats.FormatError:
            return {"kind": "folder", "licence": read_licence(path),
                    "files": sorted(p.name for p in path.iterdir())[:80]}

    @staticmethod
    def _licence(raw: Any, args: dict, context: ToolContext) -> dict:
        from engine.domains.science.mlresearch import formats
        from engine.domains.science.mlresearch.datasets import read_licence
        from engine.domains.science.mlresearch.licences import check_use

        identifier = args.get("id")
        found: dict = {}
        if raw:
            path = _existing(raw, context)
            if path.is_dir():
                found = read_licence(path)
                identifier = identifier or found.get("licence")
            else:
                info = formats.inspect(path)
                identifier = identifier or info.get("license") or (info.get("metadata") or {}).get("license")
                found = {"source": f"{path.name} metadata", "licence": identifier}
        if not identifier:
            return {**found, "class": "unknown", "ok": None,
                    "reason": "no licence found: treat it as all rights reserved until the licence is known"}
        return {**found, **check_use(str(identifier), bool(args.get("commercial")), bool(args.get("redistribute")))}
