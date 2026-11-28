"""The ElecSerialTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    _AsyncElecTool,
    _hardware_refusal,
    _json,
    _write_svg,
    electronics_settings,
)
from engine.domains.engineering.electronics.tools.tool_specs import SERIAL_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_serial
# --------------------------------------------------------------------------- #

class ElecSerialTool(_AsyncElecTool):
    name = "elx_serial"
    group = "computer"
    description = (
        "Serial monitor for a board on a USB / serial port: ports (list the ports with their USB ids), detect_baud "
        "(try the common baud rates, keep the one giving readable text), read (read the port for some seconds: the "
        "text, a .log file and an SVG chart of the numbers in the chat's outputs), send (write one line of text and "
        "read the answer for 2 s: only when the user asked (user_asked), confirmed in a dialog every time, in a chat "
        "turn with the user present, and only while electronics.board_writes is on). Opening a port restarts many "
        "boards, so read and detect_baud are confirmed too (electronics.serial_read_confirm). Uses pyserial when "
        "installed (availability: doctor / capability discovery). Close other serial monitors first. To upload a "
        "sketch use elx_upload; for VISA / SCPI instruments, elx_instrument.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(SERIAL_SPECS), "description": "What to do"},
        "port": {"type": "string", "description": "Serial port: /dev/ttyUSB0, /dev/ttyACM0, /dev/cu.usbmodem..., COM3"},
        "baud": {"type": "integer", "description": "Baud rate. read: omitted = detected (9600 when unclear); send: "
                                                   "omitted = 9600"},
        "seconds": {"type": "number", "default": 5,
                    "description": "read: seconds to read (capped by electronics.serial_max_seconds)"},
        "text": {"type": "string", "maxLength": 1000, "description": "send: one line (a newline is appended)"},
        "user_asked": {"type": "boolean", "description": "send: true only if the user explicitly asked for it"}},
        "required": ["action"]}
    operations = SERIAL_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=True)

    @staticmethod
    def _opens_port(arguments: dict, context: ToolContext) -> bool:
        """
        A call that OPENS a serial port: send, and (electronics.serial_read_confirm, on by default) read and
        detect_baud too, because opening the port resets many boards (Arduino Uno / Nano / Mega: DTR restarts the
        sketch). Listing the ports opens nothing.
        """
        action = arguments.get("action")
        if action == "send":
            return True
        return action in ("read", "detect_baud") and bool(getattr(electronics_settings(context), "serial_read_confirm",
                                                                      True))

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return self._opens_port(arguments, context)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # a real board: every send asks, even with full access, and so does every read that opens (resets) it
        return self._opens_port(arguments, context)

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "send":
            # the whole text, never cut: the dialog shows it in a scrollable block
            return msg("SEND to the board on {port}: {text}", port=str(arguments.get("port") or ""),
                       text=str(arguments.get("text") or ""))
        if arguments.get("action") in ("read", "detect_baud"):
            return msg("OPEN the serial port {port} to read it ({action}): many boards restart when it is opened",
                       port=str(arguments.get("port") or ""), action=str(arguments.get("action")))
        return msg("Serial monitor: {action} {port}", action=str(arguments.get("action") or ""),
                   port=str(arguments.get("port") or ""))

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, arduino, plot, serial_port

        action = str(arguments.get("action") or "")
        if action == "ports":
            return ToolResult(_json({"ports": await asyncio.to_thread(serial_port.list_ports)}))
        problem = _common_module._require(context, ["pyserial"])
        if problem:
            return ToolResult.failure(problem)
        port = arduino.valid_port(str(arguments.get("port") or ""))
        settings = electronics_settings(context)
        if action == "detect_baud":
            return ToolResult(_json(await asyncio.to_thread(serial_port.detect_baud, port)))
        baud = int(arguments.get("baud") or 0)
        if action == "read":
            if not baud:
                baud = (await asyncio.to_thread(serial_port.detect_baud, port))["baud"] or 9600
            seconds = min(float(arguments.get("seconds") or 5), float(settings.serial_max_seconds))
            await context.status(msg("Reading the serial port {port}", port=port))
            data = await asyncio.to_thread(serial_port.read, port, baud, seconds, int(settings.serial_max_bytes))
            log = _common_module._output(context, f"serial_{Path(port).name}", ".log")
            log.write_text(data["text"], encoding="utf-8")
            files = [log]
            found = serial_port.numbers(data["text"])
            chart = [(name, values) for name, values in found["series"].items() if len(values) >= 2]
            if chart:
                length = min(len(values) for _n, values in chart)
                svg = plot.line_chart(list(range(length)), [(n, v[:length]) for n, v in chart],
                                      title=f"{port} at {baud} baud", x_label="line", y_label="value")
                files.append(_write_svg(context, f"serial_{Path(port).name}_chart", svg))
            data["text"] = truncate(data["text"], 8000)
            data["log"] = str(log)
            data["numbers"] = found["stats"]
            return ToolResult(_json(data), files=files)
        if action == "send":
            refusal = _hardware_refusal(arguments, context)
            if refusal:
                return ToolResult.failure(refusal)
            text = str(arguments.get("text") or "")
            if not text or len(text) > 1000:
                raise ElectronicsError("text: what to send (one line, at most 1000 characters)")
            return ToolResult(_json(await asyncio.to_thread(serial_port.send, port, baud or 9600, text)))
        raise ElectronicsError("action: ports, detect_baud, read, send")
