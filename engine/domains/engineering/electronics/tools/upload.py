"""The ElecUploadTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    _AsyncElecTool,
    _fqbn,
    _hardware_refusal,
    _json,
    _path,
    compile_sketch,
    electronics_settings,
)
from engine.domains.engineering.electronics.tools.tool_specs import UPLOAD_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_upload
# --------------------------------------------------------------------------- #

class ElecUploadTool(_AsyncElecTool):
    name = "elx_upload"
    group = "computer"
    outward = True            # always asks (permission_manager always_ask): full access / "always allow" do not apply
    path_scope = "file_read"
    description = (
        "WRITE TO A REAL BOARD, only when the user asked for it now (user_asked): upload (compile a sketch with "
        "arduino-cli, then upload it with verification; a platformio.ini project with PlatformIO), bootloader (burn "
        "the bootloader with a programmer: erases the program and sets the fuses), micropython_copy (copy a file "
        "to a MicroPython board with mpremote), esp_flash (write a firmware image to an ESP board's flash with "
        "esptool). Every call is confirmed by the user in a dialog, runs only in a chat turn with the user present "
        "and only while electronics.board_writes is on; the compile runs in the task sandbox, the writing programs on "
        "this computer outside it (they need the USB / serial port); all are used when installed (availability: doctor / capability "
        "discovery). Returns whether it worked, the program's output and a hint on common failures (port "
        "permissions, sync errors, ESP boot mode). Compile and fix first with elx_build; read the board afterwards "
        "with elx_serial.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(UPLOAD_SPECS), "description": "What to write to the board"},
        "path": {"type": "string", "description": "upload: .ino, its folder or a PlatformIO project; "
                                                  "micropython_copy: the file to copy; esp_flash: the firmware image"},
        "board": {"type": "string", "description": "upload / bootloader: board key (uno, esp32...) or FQBN; "
                                                   "omitted: electronics.default_board"},
        "fqbn": {"type": "string", "description": "upload / bootloader: explicit FQBN, over board"},
        "port": {"type": "string", "description": "Serial port of the board: /dev/ttyUSB0, /dev/ttyACM0, COM3..."},
        "programmer": {"type": "string", "description": "bootloader: arduino-cli programmer id (usbasp, "
                                                        "arduinoasisp, avrispmkii...)"},
        "remote_name": {"type": "string", "description": "micropython_copy: file name on the board (main.py, "
                                                         "lib/sensor.py); omitted: the source file's name"},
        "address": {"type": "string", "pattern": "^(0x[0-9a-fA-F]{1,8})?$", "default": "0x0",
                    "description": "esp_flash: flash address in hex (0x0 for ESP32-S3 / C3 / ESP8266, 0x1000 for "
                                   "ESP32); '' = 0x0"},
        "chip": {"type": "string",
                 "enum": ["auto", "esp32", "esp32s2", "esp32s3", "esp32c3", "esp32c6", "esp8266", ""],
                 "default": "auto", "description": "esp_flash: the chip ('' = auto)"},
        "user_asked": {"type": "boolean", "description": "true only if the user explicitly asked for this action"}},
        "required": ["action", "port", "user_asked"]}
    operations = UPLOAD_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                  open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                    # even with an "auto" policy

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "")
        port = str(arguments.get("port") or "")
        if action == "bootloader":
            return msg("BURN THE BOOTLOADER of the board on {port} with the programmer {programmer}: it erases the "
                       "program and sets the fuses. A wrong board choice can make the chip unusable without a "
                       "programmer.", port=port, programmer=str(arguments.get("programmer") or ""))
        if action == "esp_flash":
            return msg("WRITE A FIRMWARE IMAGE to the flash of the board on {port}: {path} at {address}.",
                       port=port, path=str(arguments.get("path") or ""), address=str(arguments.get("address") or "0x0"))
        return msg("WRITE TO A REAL BOARD: {action} {path} to the board on {port}.", action=action,
                   path=str(arguments.get("path") or ""), port=port)

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, arduino

        refusal = _hardware_refusal(arguments, context)
        if refusal:
            return ToolResult.failure(refusal)
        action = str(arguments.get("action") or "")
        port = arduino.valid_port(str(arguments.get("port") or ""))
        settings = electronics_settings(context)
        timeout = float(settings.process_timeout_s)
        if action == "upload":
            path = _path(arguments, context, folder_ok=True)
            project = arduino.is_platformio(path)
            if project is not None:
                pio, problem = _common_module._program(context, "platformio")
                if not pio:
                    raise ElectronicsError(problem)
                await context.status(msg("Uploading to the board on {port}", port=port))
                code, output = await _common_module._host(context, arduino.platformio_command(pio, project, "upload", port), timeout)
                return self._report(action, port, code, output)
            built, _files = await compile_sketch(arguments, context)
            if not built.get("ok"):
                return ToolResult(_json({"uploaded": False, "reason": "the sketch does not compile", **built}),
                                  ok=False)
            cli, problem = _common_module._program(context, "arduino_cli", settings.arduino_cli)
            await context.status(msg("Uploading to the board on {port}", port=port))
            code, output = await _common_module._host(context, arduino.upload_command(cli, Path(built["sketch_folder"]),
                                                                       built["fqbn"], port, Path(built["build_path"])),
                                       timeout)
            return self._report(action, port, code, output, {"program_bytes": built.get("program_bytes")})
        if action == "bootloader":
            cli, problem = _common_module._program(context, "arduino_cli", settings.arduino_cli)
            if not cli:
                raise ElectronicsError(problem)
            fqbn, _board_map = _fqbn(arguments, context)
            command = arduino.bootloader_command(cli, fqbn, port, str(arguments.get("programmer") or ""))
            code, output = await _common_module._host(context, command, timeout)
            return self._report(action, port, code, output)
        if action == "micropython_copy":
            path = _path(arguments, context)
            tool, problem = _common_module._program(context, "mpremote")
            if not tool:
                raise ElectronicsError(problem)
            command = arduino.mpremote_copy_command(tool, port, path, str(arguments.get("remote_name") or path.name))
            code, output = await _common_module._host(context, command, 120)
            return self._report(action, port, code, output)
        if action == "esp_flash":
            path = _path(arguments, context)
            tool, problem = _common_module._program(context, "esptool")
            if not tool:
                raise ElectronicsError(problem)
            command = arduino.esptool_flash_command(tool, port, path, str(arguments.get("address") or "0x0"),
                                                    str(arguments.get("chip") or "auto"))
            code, output = await _common_module._host(context, command, timeout)
            return self._report(action, port, code, output)
        raise ElectronicsError("action: upload, bootloader, micropython_copy, esp_flash")

    @staticmethod
    def _report(action: str, port: str, code: int, output: str, extra: dict | None = None) -> ToolResult:
        result = {"action": action, "port": port, "done": code == 0, "output": truncate(output.strip(), 3000),
                  **(extra or {})}
        if code != 0:
            lowered = output.lower()
            if "permission denied" in lowered or "access is denied" in lowered:
                from engine.domains.engineering.electronics.serial_port import permission_help
                result["hint"] = permission_help(port)
            elif "not in sync" in lowered or "programmer is not responding" in lowered:
                result["hint"] = ("the board did not answer: check the port and the board / processor option "
                                  "(old Nano clones: cpu=atmega328old), close serial monitors, try the reset button")
            elif "failed to connect" in lowered:
                result["hint"] = "ESP boards: hold BOOT while the upload starts"
        return ToolResult(_json(result), ok=code == 0)
