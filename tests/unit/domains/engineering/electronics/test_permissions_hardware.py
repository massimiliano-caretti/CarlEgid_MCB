"""
Decision D64: hardware actions ALWAYS ask, even with full access, "always allow" or an "auto" policy: serial send
(elx_serial), PTZ moves (camera_ptz), Blink arming (blink_arm), the computer's audio output (system_volume changes),
Home Assistant control (ha_control). Tool.always_confirm(arguments) is the per-call hook the agent loop honours (the
outward tools keep asking through it). D65: those dialogs carry the WHOLE command text (serial text, SCPI commands).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.security.permissions.permission_manager import ALLOW_ALWAYS
from engine.tools.framework.base import Tool, ToolContext, ToolResult


def _context(services, conversation="d64-chat"):
    return ToolContext(conversation_id=conversation, model_name="m", services=services, emit=None, interactive=True)


def test_hardware_tools_always_confirm_their_actions(services):
    from engine.domains.everyday.cameras.tools import BlinkArmTool, CameraPtzTool
    from engine.domains.everyday.homeassistant.tools import HAControlTool, HAStateTool
    from engine.domains.engineering.electronics.tools import ElecInstrumentTool, ElecSerialTool, ElecUploadTool
    from engine.domains.engineering.fabrication.tools import FabMachineControlTool
    from engine.tools.desktop.volume import SystemVolumeTool

    context = _context(services)
    serial = ElecSerialTool()
    assert serial.always_confirm({"action": "send", "port": "/dev/ttyUSB0", "text": "M1"}, context)
    assert serial.always_confirm({"action": "read", "port": "/dev/ttyUSB0"}, context)     # opening resets the board
    assert not serial.always_confirm({"action": "ports"}, context)
    assert CameraPtzTool().always_confirm({"camera": "garden", "pan": 0.5}, context)
    assert BlinkArmTool().always_confirm({"target": "system", "armed": True}, context)
    volume = SystemVolumeTool()
    for action in ("set", "up", "down", "mute", "unmute"):
        assert volume.always_confirm({"action": action, "value": "30"}, context)
    assert not volume.always_confirm({"action": "status"}, context)
    assert HAControlTool().always_confirm({"service": "light.turn_on"}, context)
    assert not HAStateTool().always_confirm({"names": ["front door"]}, context)
    # the outward tools keep asking through the same hook
    for outward in (ElecUploadTool(), ElecInstrumentTool(), FabMachineControlTool()):
        assert outward.always_confirm({}, context)


def test_loop_asks_every_time_even_with_full_access_and_always_allow(services):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript

    ran, seen = [], []

    class Board(Tool):
        name = "d64_board"
        description = "A board."

        def always_confirm(self, arguments, context):
            return arguments.get("action") == "send"

        async def run(self, arguments, context):
            ran.append(arguments)
            return ToolResult("done")

    async def emit(event):
        seen.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], ALLOW_ALWAYS)

    async def prompt():
        return "system"

    conversation = "d64-loop"
    services.tools.register(Board())
    services.permissions.set_policy("d64_board", "auto")
    services.permissions.set_full_access(conversation, True)

    def run_call(arguments):
        context = ToolContext(conversation_id=conversation, model_name="m", services=services, emit=emit)
        model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)
        loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("d64_board")]),
                         EphemeralTranscript("task", 4096), context, prompt)
        return asyncio.run(loop._run_tool_safely({"id": "1", "name": "d64_board", "arguments": arguments}))

    result, _ = run_call({"action": "read"})
    assert result.ok and not seen                         # a read: auto + full access, no dialog
    for _ in range(2):
        result, _ = run_call({"action": "send", "text": "M3 S1000"})
        assert result.ok
    requests = [e for e in seen if e.type == "permission_request"]
    assert len(requests) == 2                             # asked twice: neither full access nor "always allow" applied
    assert len(ran) == 3


def test_d65_hardware_dialogs_show_the_whole_command():
    from engine.domains.engineering.electronics.tools import ElecInstrumentTool, ElecSerialTool

    text = "G1 X10 Y10 F1500\n" * 40 + "END-OF-PAYLOAD"
    summary = ElecSerialTool().permission_summary({"action": "send", "port": "/dev/ttyACM0", "text": text})
    assert text in summary and summary.endswith("END-OF-PAYLOAD")
    commands = [f"SOUR:VOLT {index}.0" for index in range(60)] + ["OUTP ON"]
    summary = ElecInstrumentTool().permission_summary({"action": "scpi", "resource": "USB0::1", "commands": commands})
    assert "; ".join(commands) in summary and summary.endswith("OUTP ON")
