"""The FabMachineTool tool."""

from __future__ import annotations


from engine.domains.framework.operation_specs import obj
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.engineering.fabrication.tools.common import _json, _output, _session


class FabMachineTool(DomainTool):
    name = "fab_machine"
    group = "general"
    read_only = True
    owner_only = True
    description = ("Read a printer declared with fab_workshop over its HTTP API (OctoPrint, Moonraker / Klipper, "
                   "PrusaLink): status (state, temperatures, file, progress, elapsed and remaining time) or snapshot "
                   "(one JPEG from the machine's camera saved to the chat's outputs, e.g. for a failure check with "
                   "analyze_image). Nothing on the machine is changed; to start / pause / cancel use "
                   "fab_machine_control. Needs the machine's controller and address declared, and the httpx library "
                   "(availability: doctor / capability discovery); an address on the home network is used directly, "
                   "any other only after the user's online consent; the API key comes from CarlEgid's secrets "
                   "(fab_workshop action=machine_key). GRBL / LinuxCNC / Bambu machines are not reachable here.")
    input_schema = {"type": "object", "properties": {
        "machine": {"type": "string", "description": "Name of the machine declared with fab_workshop"},
        "action": {"type": "string", "enum": ["status", "snapshot"], "default": "status",
                   "description": "What to read"}},
        "required": ["machine"]}
    operation_key = "action"
    operations = {"status": OperationSpec("State, temperatures, file, progress, time left", obj()),
                  "snapshot": OperationSpec("One camera picture saved as <machine>_camera.jpg in the outputs", obj())}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError

        action = str(arguments.get("action") or "status")
        client, refusal = await _session(context, str(arguments.get("machine") or ""), f"read the {action} of a machine")
        if client is None:
            return ToolResult.failure(refusal)
        try:
            async with client:
                if action == "snapshot":
                    data = await client.snapshot()
                    target = _output(context, f"{client.connection.name}_camera", ".jpg")
                    target.write_bytes(data)
                    return ToolResult(_json({"machine": client.connection.name, "snapshot": str(target),
                                             "next": "analyze_image on it with a LOCAL vision model: spaghetti, "
                                                     "detached part, blob, layer shift"}), files=[target])
                status = await client.status()
        except FabricationError as exc:
            return ToolResult.failure(str(exc))
        status["machine"] = client.connection.name
        return ToolResult(_json(status))
