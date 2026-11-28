"""The ElecInstrumentTool tool."""

from __future__ import annotations

import asyncio

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import _AsyncElecTool, _hardware_refusal, _json
from engine.domains.engineering.electronics.tools.tool_specs import INSTRUMENT_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_instrument
# --------------------------------------------------------------------------- #

class ElecInstrumentTool(_AsyncElecTool):
    name = "elx_instrument"
    group = "computer"
    outward = True
    description = (
        "Bench instruments connected to this computer: resources (the VISA instruments found, via pyvisa), scpi "
        "(send SCPI commands to a multimeter / oscilloscope / power supply and read the answers: raw SCPI or the "
        "names identify, dc_voltage, ac_voltage, dc_current, resistance, frequency, errors), capture (record a "
        "logic-analyser capture with sigrok-cli into a .sr file in the chat's outputs, with its summary). scpi and "
        "capture are confirmed by the user in a dialog, need user_asked, run only in a chat turn with the user "
        "present and only while electronics.board_writes is on: a command can switch an output on. pyvisa and "
        "sigrok-cli are used when installed (availability: doctor / capability discovery); the capture runs on "
        "this computer, outside the sandbox (it needs the USB device). Decode a capture (UART / I2C / SPI) with "
        "elx_inspect; serial-port boards use elx_serial.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(INSTRUMENT_SPECS), "description": "What to do"},
        "resource": {"type": "string", "description": "scpi: the VISA resource (from resources), e.g. "
                                                      "USB0::0x1AB1::0x0588::DS1ED1::INSTR or TCPIP::192.168.1.5::INSTR"},
        "commands": {"type": "array", "items": {"type": "string"},
                     "description": "scpi: SCPI commands (a query ends in ?) or names: identify, dc_voltage, "
                                    "ac_voltage, dc_current, resistance, frequency, errors"},
        "driver": {"type": "string", "description": "capture: sigrok driver, e.g. fx2lafw"},
        "samplerate": {"type": "string", "pattern": "^(\\d+[kmgKMG]?)?$", "default": "1m",
                       "description": "capture: sample rate, e.g. 1m, 24m ('' = 1m)"},
        "samples": {"type": "integer", "minimum": 0, "maximum": 100000000, "default": 1000000,
                    "description": "capture: number of samples (0 = 1000000)"},
        "channels": {"type": "string", "description": "capture: channels, e.g. D0,D1 (omitted: the driver's)"},
        "user_asked": {"type": "boolean", "description": "scpi / capture: true only if the user explicitly asked"}},
        "required": ["action"]}
    operations = INSTRUMENT_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") in ("scpi", "capture")

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "scpi":
            return msg("SEND COMMANDS to the instrument {resource}: {commands}",
                       resource=str(arguments.get("resource") or ""),
                       commands="; ".join(str(c) for c in arguments.get("commands") or []))   # whole (D65)
        if arguments.get("action") == "capture":
            return msg("RUN A CAPTURE on the logic analyser ({driver}).", driver=str(arguments.get("driver") or ""))
        return msg("List the instruments connected")

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        import re

        from engine.domains.engineering.electronics import ElectronicsError, instruments, logic

        action = str(arguments.get("action") or "")
        if action == "resources":
            problem = _common_module._require(context, ["pyvisa"])
            if problem:
                return ToolResult.failure(problem)
            return ToolResult(_json({"resources": await asyncio.to_thread(instruments.resources)}))
        refusal = _hardware_refusal(arguments, context)
        if refusal:
            return ToolResult.failure(refusal)
        if action == "scpi":
            problem = _common_module._require(context, ["pyvisa"])
            if problem:
                return ToolResult.failure(problem)
            commands = [instruments.COMMON.get(str(c), str(c)) for c in arguments.get("commands") or []]
            if not commands:
                raise ElectronicsError("commands: SCPI commands or names (" + ", ".join(instruments.COMMON) + ")")
            rows = await asyncio.to_thread(instruments.exchange, str(arguments.get("resource") or ""), commands)
            report = _json({"resource": arguments.get("resource"), "exchange": rows})
            if any("error" in row for row in rows):     # a VISA error is a failure, never a success (review 2026-10-29)
                return ToolResult.failure("the SCPI exchange failed: " + report)
            return ToolResult(report)
        if action == "capture":
            sigrok, problem = _common_module._program(context, "sigrok_cli")
            if not sigrok:
                raise ElectronicsError(problem)
            driver = str(arguments.get("driver") or "")
            rate = str(arguments.get("samplerate") or "1m")
            samples = int(arguments.get("samples") or 1_000_000)
            channels = str(arguments.get("channels") or "")
            if not re.fullmatch(r"[\w:=.,-]{1,80}", driver) or not re.fullmatch(r"\d+[kmgKMG]?", rate) or \
                    not 1 <= samples <= 100_000_000 or (channels and not re.fullmatch(r"[\w,]{1,80}", channels)):
                raise ElectronicsError("driver (e.g. fx2lafw), samplerate (1m), samples (1..1e8), channels (D0,D1)")
            target = _common_module._output(context, "capture", ".sr")
            command = [sigrok, "-d", driver, "--config", f"samplerate={rate}", "--samples", str(samples),
                       "-o", str(target)] + (["--channels", channels] if channels else [])
            code, output = await _common_module._host(context, command, 120)
            if code != 0 or not target.is_file():
                return ToolResult.failure("sigrok-cli capture failed: " + truncate(output.strip(), 2000))
            return ToolResult(_json({"capture": str(target), **logic.summary(logic.read_sr(target))}), files=[target])
        raise ElectronicsError("action: resources, scpi, capture")
