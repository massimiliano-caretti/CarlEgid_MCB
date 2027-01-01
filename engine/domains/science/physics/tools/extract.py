"""The PhysExtractTool tool."""

from __future__ import annotations

from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry.tools import _existing, _nested_paths
from engine.domains.science.physics import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.physics.tools.common import (
    ERRORS,
    _format_dependencies,
    _helper_failure,
    _is_helper_format,
    _require,
    _result,
)


# --------------------------------------------------------------------------- #
# phys_extract (writes CSV files)
# --------------------------------------------------------------------------- #

class PhysExtractTool(DomainTool):
    name = "phys_extract"
    group = "science"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    description = (
        "Writes a new CSV in the chat's outputs folder (the source is not changed) through the sandboxed physics "
        "helper: video_track (one object tracked in a video with OpenCV: t, x, y, vx, vy, ax, ay; then fit x(t), "
        "y(t) with phys_analyze fit_file), datasets (named arrays of a .h5 .nxs .nc .mat .ibw .pxp .sNp .root file "
        "as columns). Needs the optional library of the job (availability: doctor / capability discovery). Each "
        "operation's arguments: find_tools 'phys_extract <operation>'."
    )
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": ["video_track", "datasets"], "description": "What to extract"},
        "path": {"type": "string", "description": "The video or data file"},
        "args": {"type": "object", "description": "Other arguments of the operation"}}, "required": ["operation",
                                                                                                      "path"]}
    operations = tool_specs.EXTRACT_SPECS
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested_paths(self, arguments, context, ("path",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Physics: {operation} of {path} into the chat's outputs folder",
                   operation=str(arguments.get("operation") or "").replace("_", " "),
                   path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.physics import PhysicsHelperError, run_helper

        operation = str(arguments.get("operation") or "").strip().lower()
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        try:
            path = _existing(arguments.get("path") or args.get("path"), context)
        except ERRORS as exc:
            return ToolResult.failure(f"not done: {exc}")
        args["path"] = str(path)
        if operation == "video_track":
            problem = _require(context, ["opencv"])
            helper_operation = "video_track"
        elif operation == "datasets":
            if not args.get("datasets"):
                return ToolResult.failure("give datasets: the names listed by phys_analyze data_file")
            problem = _require(context, _format_dependencies(path)) if _is_helper_format(path) else (
                "datasets reads .h5 .hdf5 .nxs .nc .mat .ibw .pxp .sNp .root files")
            helper_operation = "read_data"
        else:
            return ToolResult.failure("operation: video_track or datasets")
        if problem:
            return ToolResult.failure(problem)
        await context.status(msg("Physics: {operation}", operation=operation.replace("_", " ")))
        try:
            answer = await run_helper(context, helper_operation, args, [path.parent])
        except PhysicsHelperError as exc:
            return ToolResult.failure(f"not done: {exc}")
        if not answer.get("ok"):
            return _helper_failure(answer)
        files = [Path(f) for f in answer.get("files") or []]
        return _result(f"physics {operation}", {**(answer.get("result") or {}), "notes": answer.get("notes")}, files)
