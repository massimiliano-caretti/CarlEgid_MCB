"""The SpaceReadTool tool."""

from __future__ import annotations

import asyncio
import json


from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.mechanics.main_tools import _clean

from engine.domains.engineering.astronautics.tools.common import MAX_RESULT_CHARS, _errors


# --------------------------------------------------------------------------- #
# space_read / space_write
# --------------------------------------------------------------------------- #

READ_KINDS = ("tle", "omm", "oem", "opm", "eng", "ork", "rkt", "gmat", "capella", "sysml", "czml")


class SpaceReadTool(DomainTool):
    name = "space_read"
    group = "science"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("Reads a file of the field and returns its content parsed: TLE / 3LE (checksums, epoch, "
                   "elements, perigee / apogee), CCSDS OMM (KVN / XML / JSON), OEM ephemerides, OPM states, RASP "
                   ".eng motors (impulse, class), OpenRocket .ork (components, motors, stored simulations), RockSim "
                   ".rkt, GMAT .script (objects, mission sequence), Capella .capella / .aird (element types), SysML "
                   "v2 text, CZML. Reads only; computations on the elements: space_compute.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The file to read"},
        "kind": {"type": "string", "description": "File kind: " + ", ".join(READ_KINDS) + " (another value or none: "
                                                  "from the suffix, else the content)"}}, "required": ["path"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.astronautics.formats import read_any
        from engine.coding.workspace.paths import resolve_code_path

        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("path is required")
        path = resolve_code_path(raw, context)
        if not path.is_file():
            return ToolResult.failure(f"{path} is not a file")
        try:
            data = await asyncio.to_thread(read_any, path, str(arguments.get("kind") or ""))
        except (*_errors(), OSError, json.JSONDecodeError) as exc:
            return ToolResult.failure(f"{path.name} not read: {exc}")
        except Exception as exc:                                  # malformed XML / archives
            return ToolResult.failure(f"{path.name} not read: {type(exc).__name__}: {exc}")
        return ToolResult(f"{path.name} ({data.get('format', '')}):\n" + truncate(
            json.dumps(_clean(data), ensure_ascii=False, indent=1), MAX_RESULT_CHARS))
