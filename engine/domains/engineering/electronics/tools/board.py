"""The ElecBoardTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    _AsyncElecTool,
    _board,
    _json,
    _path,
    _target,
    electronics_settings,
)
from engine.domains.engineering.electronics.tools.tool_specs import BOARD_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_board
# --------------------------------------------------------------------------- #

class ElecBoardTool(_AsyncElecTool):
    name = "elx_board"
    group = "documents"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = (
        "Arduino-family boards from CarlEgid's built-in pin maps: boards (the boards with a map), info (pin map: PWM / "
        "ADC / I2C / SPI / UART pins, voltage, pin current, special pins), check_sketch (a sketch's pins, PWM, ADC, "
        "buses and libraries checked against the board), port (pin mapping and notes to move a sketch to to_board), "
        "detect (serial ports plugged in, plus arduino-cli board list when arduino-cli is installed; availability: "
        "doctor / capability discovery). board: a key (uno, nano, mega, esp32, esp8266, pico...) or an FQBN; when "
        "omitted, electronics.default_board. An FQBN without a pin map is still compilable (elx_build) but cannot be "
        "pin-checked. Returns JSON; reads the sketch, writes nothing. To compile use elx_build; to upload, "
        "elx_upload.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(BOARD_SPECS), "description": "What to do"},
        "board": {"type": "string", "description": "Board key (uno, esp32, pico...) or FQBN (arduino:avr:uno); "
                                                   "omitted: electronics.default_board"},
        "to_board": {"type": "string", "description": "port: the target board (key or FQBN with a pin map)"},
        "path": {"type": "string", "description": "check_sketch / port: the sketch file (.ino / .cpp)"}},
        "required": ["action"]}
    operations = BOARD_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, boards, sketch_check

        action = str(arguments.get("action") or "")
        if action == "boards":
            return ToolResult(_json({"boards": boards.listing(), "note": "any other board works by its FQBN for "
                                     "compiling; pin checks need one of these maps"}))
        if action == "info":
            text, board = _target(arguments.get("board"), context)
            if board is None:                        # a compilable FQBN without a pin map: what is known, no guess
                return ToolResult(_json({"fqbn": text, "compilable": True, "pin_map_available": False,
                                         "boards_with_pin_map": [b["key"] for b in boards.listing()],
                                         "note": "no pin map for this board: elx_build compiles it by its FQBN; "
                                                 "pins, voltage and pin current come from its datasheet"}))
            return ToolResult(_json({**board.to_dict(), "compilable": True, "pin_map_available": True}))
        if action in ("check_sketch", "port"):
            path = _path(arguments, context)
            code = path.read_text(encoding="utf-8", errors="replace")
            board = _board(arguments.get("board"), context)
            if action == "check_sketch":
                return ToolResult(_json(sketch_check.check(code, board)))
            return ToolResult(_json(sketch_check.port(code, board, _board(arguments.get("to_board"), context))))
        if action == "detect":
            return await self._detect(context)
        raise ElectronicsError("action: boards, info, check_sketch, port, detect")

    async def _detect(self, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import arduino, boards, serial_port

        result: dict = {"serial_ports": await asyncio.to_thread(serial_port.list_ports)}
        cli, problem = _common_module._program(context, "arduino_cli", electronics_settings(context).arduino_cli)
        if cli:
            code, output = await _common_module._host(context, arduino.board_list_command(cli), 30)
            if code == 0:
                found = arduino.parse_board_list(output)
                for item in found:
                    for match in item["boards"]:
                        known = boards.by_fqbn(match["fqbn"])
                        if known:
                            match["pin_map"] = known.key
                result["arduino_cli"] = found
            else:
                result["arduino_cli_error"] = truncate(output.strip(), 800)
        else:
            result["arduino_cli"] = problem
        if not result["serial_ports"]:
            result["hint"] = ("no serial port found: check the USB cable (a charge-only cable has no data lines) and "
                              "the driver (CH340 / CP210x on clones)")
        return ToolResult(_json(result))
