"""The AgriIdentifyTool tool."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _agent, _options, _require, _result, _with_quarantine


def _model_paths(options, kind: str) -> tuple[Path, Path]:
    model = options.disease_model if kind == "disease" else options.plant_model
    labels = options.disease_labels if kind == "disease" else options.plant_labels
    return Path(os.path.expanduser(str(model))), Path(os.path.expanduser(str(labels)))


SESSION_FACTORY = None          # tests inject a fake onnxruntime session here


class AgriIdentifyTool(DomainTool):
    name = "agri_identify"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = (
        "Identifies a plant species (kind species) or a plant disease / pest damage (kind disease) in a photo with "
        "the user's own offline ONNX classifier (settings agriculture.plant_model / disease_model and their labels "
        "files; uses onnxruntime and Pillow when installed, availability: see doctor / capability discovery): the "
        "top candidates with the model's softmax confidence, and the official-service warning when a candidate is an "
        "EU priority quarantine pest. The photo stays on the computer. Without a classifier it fails and says so; "
        "agri_plantnet is the online alternative (consent)."
    )
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = schemas.IDENTIFY_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, identify

        kind = str(arguments.get("kind") or "species")
        from engine.domains.framework import dependencies

        options = _options(context)
        model, labels = _model_paths(options, kind)
        problem = _require(context, ["onnxruntime", "pillow"])
        if not problem and not model.is_file():          # the model of the settings (the declared path is the default)
            dep = next(d for d in _agent().dependencies if d.key == ("disease_model" if kind == "disease" else
                                                                    "plant_model"))
            problem = dependencies.missing_message(dep)
        if problem:
            return ToolResult.failure(problem + "\nWithout a classifier: describe the photo with analyze_image (a "
                                                "general vision model, NOT an identification) and say so.")
        if not labels.is_file():
            return ToolResult.failure(f"labels file of the {kind} classifier not found: {labels} (setting "
                                      f"agriculture.{'disease' if kind == 'disease' else 'plant'}_labels)")
        image = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not image.is_file():
            return ToolResult.failure(f"photo not found: {image}")
        top_k = max(1, min(20, int(arguments.get("top_k") or options.top_k)))
        try:
            candidates = await asyncio.to_thread(identify.classify, image, model, labels, top_k,
                                                 int(options.model_input_size), session_factory=SESSION_FACTORY)
        except (AgricultureError, OSError, ValueError, RuntimeError) as exc:
            return ToolResult.failure(f"not identified: {exc}")
        candidates, notes = _with_quarantine(candidates, context)
        notes += [f"offline classifier {model.name} ({kind}); confidences are the model's softmax, not certainties",
                  "confirm with an expert (or the regional Plant Protection Service) before acting, above all "
                  "before any treatment"]
        return _result(f"agri identify ({kind})", {"candidates": candidates}, context, notes)
