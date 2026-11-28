"""The ElecBuildTool tool."""

from __future__ import annotations

import sys
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    _AsyncElecTool,
    _board,
    _json,
    _path,
    compile_sketch,
    electronics_settings,
)
from engine.domains.engineering.electronics.tools.tool_specs import BUILD_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


SIMAVR_MCU = {"uno": "atmega328p", "nano": "atmega328p", "pro_mini": "atmega328p", "mega": "atmega2560",
              "leonardo": "atmega32u4", "micro": "atmega32u4"}
# Runs a program for at most N seconds and prints what it wrote (a simulator never ends by itself)
_TIMED_RUN = ("import subprocess, sys\n"
              "seconds = float(sys.argv[1])\n"
              "try:\n"
              "    out = subprocess.run(sys.argv[2:], capture_output=True, timeout=seconds).stdout\n"
              "except subprocess.TimeoutExpired as exc:\n"
              "    out = exc.stdout or b''\n"
              "sys.stdout.write(out.decode('utf-8', 'replace'))\n")


class ElecBuildTool(_AsyncElecTool):
    name = "elx_build"
    group = "documents"
    path_scope = "file_read"
    description = (
        "Build or simulate Arduino code without touching a board. compile: a sketch (.ino or its folder; a .ino "
        "outside a sketch folder is copied into one in the chat's outputs) with arduino-cli for a board / FQBN, or "
        "a platformio.ini project with PlatformIO (which builds into the project's own .pio folder); "
        "returns errors with file and line, program and RAM size, the images built and, for boards with a pin map, "
        "a pin check: fix the code and compile again until it builds. simulate: run an AVR build (.elf / .hex; Uno, "
        "Nano, Pro Mini, Mega, Leonardo, Micro) in simavr for some seconds (at most 60) and return its serial output "
        "plus a log file; the MCU only, no sensors or wiring. arduino-cli, PlatformIO and simavr are used when "
        "installed (availability: doctor / capability discovery); they run in the task sandbox with the network "
        "off, so missing cores / libraries are installed with elx_packages. Build folders and logs are new files in "
        "the chat's outputs. To upload to a board use elx_upload.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(BUILD_SPECS), "description": "compile or simulate"},
        "path": {"type": "string", "description": "compile: .ino, its folder or a PlatformIO project folder; "
                                                  "simulate: the .elf / .hex (or the build folder holding it)"},
        "board": {"type": "string", "description": "Board key (uno, esp32...) or FQBN; omitted: "
                                                   "electronics.default_board. simulate: an AVR board"},
        "fqbn": {"type": "string", "description": "compile: explicit FQBN (vendor:arch:board[:options]), over board"},
        "environment": {"type": "string", "description": "compile, PlatformIO: the [env:NAME] to build"},
        "seconds": {"type": "number",
                    "description": "simulate: run time in seconds (omitted: electronics.simulation_seconds; capped "
                                   "at 60)"}},
        "required": ["action", "path"]}
    operations = BUILD_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError

        action = str(arguments.get("action") or "")
        if action == "compile":
            result, files = await compile_sketch(arguments, context)
            return ToolResult(_json(result), files=files, ok=bool(result.get("ok")))
        if action == "simulate":
            return await self._simulate(arguments, context)
        raise ElectronicsError("action: compile or simulate")

    async def _simulate(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, serial_port

        path = _path(arguments, context, folder_ok=True)
        if path.is_dir():
            path = next(iter(sorted(path.glob("*.elf")) + sorted(path.glob("*.hex"))), path)
        if path.suffix.lower() not in (".elf", ".hex"):
            raise ElectronicsError("simulate needs the build of the sketch (.elf or .hex: compile first, the image is "
                                   "in its build_path)")
        board = _board(arguments.get("board"), context)
        mcu = SIMAVR_MCU.get(board.key)
        if mcu is None:
            raise ElectronicsError(f"simavr simulates AVR boards (Uno, Nano, Mega, Leonardo); for the {board.name} "
                                   "use SimulIDE or Wokwi")
        simavr, problem = _common_module._program(context, "simavr", electronics_settings(context).simavr)
        if not simavr:
            raise ElectronicsError(problem)
        seconds = min(float(arguments.get("seconds") or electronics_settings(context).simulation_seconds), 60.0)
        await context.status(msg("Simulating the sketch without a board"))
        command = [sys.executable, "-I", "-c", _TIMED_RUN, str(seconds), simavr, "-m", mcu, "-f", "16000000",
                   str(path)]
        run = await _common_module._sandboxed(context, command, [path.parent, Path(simavr).resolve().parent.parent], [],
                               seconds + 30, f"simavr {path.name}")
        text = run.output
        log = _common_module._output(context, f"{path.stem}_simavr", ".log")
        log.write_text(text, encoding="utf-8")
        result = {"simulator": "simavr", "mcu": mcu, "seconds": seconds, "serial_output": truncate(text, 8000),
                  "log": str(log), "numbers": serial_port.numbers(text)["stats"],
                  "note": "simavr runs the MCU only: sensors, displays and wiring are not simulated (SimulIDE does "
                          "circuits)"}
        return ToolResult(_json(result), files=[log])
