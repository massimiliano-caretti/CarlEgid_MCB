"""The PhysConstantTool tool."""

from __future__ import annotations



from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.physics.tools.common import _result


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

class PhysConstantTool(DomainTool):
    name = "phys_constant"
    group = "science"
    read_only = True
    description = ("Physical constants from CarlEgid's table of the CODATA 2022 recommended values (value, standard "
                   "uncertainty, unit), offline, without delegating.")
    input_schema = {"type": "object", "properties": {
        "names": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                  "description": "Names or symbols (the first 40 are read), e.g. 'Planck constant', 'h', 'k_B', 'electron mass'"}},
        "required": ["names"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.physics.constants import constants

        names = arguments.get("names") or []
        if isinstance(names, str):
            names = [names]
        names = [str(n) for n in names[:40] if str(n).strip()]
        if not names:
            return ToolResult.failure("give at least one constant name")
        return _result("CODATA constants", constants(names))
