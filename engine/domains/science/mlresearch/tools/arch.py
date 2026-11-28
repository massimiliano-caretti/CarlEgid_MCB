"""The MlArchTool tool."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import ERRORS, _args, _existing, _nested, _result


# --------------------------------------------------------------------------- #
# ml_arch
# --------------------------------------------------------------------------- #

def _description(args: dict, context: ToolContext) -> dict:
    if isinstance(args.get("description"), dict):
        return args["description"]
    if args.get("path"):
        path = _existing(args["path"], context, "description")
        text = path.read_text(encoding="utf-8")
        return json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)
    raise ValueError("give the model description (description object, or path of a .json / .yaml file)")


class MlArchTool(DomainTool):
    name = "ml_arch"
    group = "science"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("path",)
    description = (
        "Architecture arithmetic of a model description, computed by CarlEgid's code (deterministic layer-by-layer "
        "formulas, no framework needed): analyse (output shapes, parameters, MACs and FLOPs = 2 x MACs, activation "
        "elements, receptive field of conv / pool stacks), scaling (FLOPs and activations at several sequence "
        "lengths, fitted exponents), complexity_fit (measured costs vs sizes on log-log axes: exponent with its 95% "
        "CI, checked against a claimed exponent). The description: args.description {input: [C, H, W] | [features] "
        "| {seq_len, dim}, layers: [{type, ...}]} or a .json / .yaml file in path. GPU memory of a run: ml_budget; "
        "real weight files: ml_inspect. Each operation's arguments: find_tools 'ml_arch <operation>'. Read-only.")
    operations = specs.ARCH_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_arch", extra={
        "path": {"type": "string", "description": "A .json / .yaml model description file (analyse, scaling)"}})
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("path",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Architecture analysis: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import architecture

        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        if arguments.get("path") and not args.get("path"):
            args["path"] = arguments["path"]
        try:
            if operation == "analyse":
                data = architecture.analyse(_description(args, context), args.get("seq_len"))
            elif operation == "scaling":
                data = architecture.sequence_scaling(_description(args, context), args.get("lengths") or ())
            elif operation == "complexity_fit":
                claimed = args.get("claimed")
                data = architecture.complexity_fit(args["sizes"], args["costs"],
                                                   claimed=float(claimed) if claimed is not None else None)
            else:
                return ToolResult.failure("operation: analyse, scaling or complexity_fit")
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        except yaml.YAMLError as exc:
            return ToolResult.failure(f"invalid description file: {exc}")
        return _result(f"ml_arch {operation}", data)
