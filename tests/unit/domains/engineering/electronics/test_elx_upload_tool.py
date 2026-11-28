"""
engine/domains/engineering/electronics/tools/upload.py (L5.3c): elx_upload on a light tool context, with the board
writing programs faked at their boundary (which programs the dependency probe finds, the host process run, the
sandboxed compile): the refusals (board writes off, the user did not ask, no person present, a bad port), the
command line of every action (arduino-cli upload with verification, PlatformIO, bootloader, mpremote, esptool), the
"not installed" answers, the hints on common failures, and the permission text of each action. No board, no port.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.core.settings import ElectronicsSettings
from engine.domains.engineering.electronics.tools import common, upload
from engine.domains.engineering.electronics.tools.upload import ElecUploadTool
from engine.tools.framework.base import ToolContext

PORT = "/dev/ttyUSB0"


def _context(tmp_path, interactive=True, **electronics):
    async def emit(event):
        return None

    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data", workspace_dir=tmp_path / "ws"),
                               electronics=ElectronicsSettings(**electronics),
                               agent=SimpleNamespace(max_tool_output_chars=50_000, python_executable=""))
    return ToolContext(conversation_id="chat1", model_name="test", services=SimpleNamespace(settings=settings),
                       emit=emit, interactive=interactive)


@pytest.fixture
def board(monkeypatch):
    """Installed programs (by dependency target) and the host run's answer; records every command."""
    from engine.domains.framework import dependencies

    state = {"installed": {"arduino-cli", "pio|platformio", "mpremote", "esptool|esptool.py"}, "answer": (0, "ok"),
             "commands": [], "built": None}
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program",
                        lambda target: f"/usr/bin/{target.split('|')[0]}" if target in state["installed"] else "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")

    async def host(context, command, timeout_s):
        state["commands"].append((command, timeout_s))
        return state["answer"]

    async def compile_sketch(arguments, context):
        return state["built"], []

    monkeypatch.setattr(common, "_host", host)
    monkeypatch.setattr(upload, "compile_sketch", compile_sketch)
    yield state
    dependencies.clear_cache()


def run(context, **arguments):
    return asyncio.run(ElecUploadTool().run({"port": PORT, "user_asked": True, **arguments}, context))


def test_refusals_before_anything_is_written(tmp_path, board):
    assert "electronics.board_writes: false" in run(_context(tmp_path, board_writes=False), action="upload").output
    assert "only when the user explicitly asks" in run(_context(tmp_path), action="upload", user_asked=False).output
    assert "with the user present" in run(_context(tmp_path, interactive=False), action="upload").output
    assert "is not a serial port" in run(_context(tmp_path), action="esp_flash", port="/etc/passwd").output
    assert "action: upload, bootloader" in run(_context(tmp_path), action="erase").output
    assert board["commands"] == []
    assert ElecUploadTool().requires_confirmation({}, _context(tmp_path)) is True


def test_upload_compiles_then_writes_with_verification(tmp_path, board):
    sketch = tmp_path / "blink" / "blink.ino"
    sketch.parent.mkdir()
    sketch.write_text("void setup(){}\nvoid loop(){}\n")
    build = tmp_path / "build"
    board["built"] = {"ok": True, "fqbn": "arduino:avr:uno", "sketch_folder": str(sketch.parent),
                      "build_path": str(build), "program_bytes": 924}
    board["answer"] = (0, "avrdude: 924 bytes of flash verified\n")
    result = run(_context(tmp_path), action="upload", path=str(sketch))
    data = json.loads(result.output)
    assert result.ok and data == {"action": "upload", "port": PORT, "done": True,
                                  "output": "avrdude: 924 bytes of flash verified", "program_bytes": 924}
    command, timeout = board["commands"][0]
    assert command == ["/usr/bin/arduino-cli", "upload", "-p", PORT, "--fqbn", "arduino:avr:uno", "--input-dir",
                       str(build), "--verify", str(sketch.parent)]
    assert timeout == 600


def test_a_sketch_that_does_not_compile_is_never_uploaded(tmp_path, board):
    sketch = tmp_path / "bad.ino"
    sketch.write_text("void setup( {}\n")
    board["built"] = {"ok": False, "errors": ["bad.ino:1: expected ')'"]}
    result = run(_context(tmp_path), action="upload", path=str(sketch))
    data = json.loads(result.output)
    assert not result.ok and data["uploaded"] is False and data["reason"] == "the sketch does not compile"
    assert data["errors"] == ["bad.ino:1: expected ')'"] and board["commands"] == []


def test_platformio_projects_upload_with_pio(tmp_path, board):
    project = tmp_path / "station"
    (project / "src").mkdir(parents=True)
    (project / "platformio.ini").write_text("[env:esp32dev]\n")
    result = run(_context(tmp_path), action="upload", path=str(project / "src"))
    assert result.ok and board["commands"][0][0] == ["/usr/bin/pio", "run", "-d", str(project), "-t", "upload",
                                                     "--upload-port", PORT]
    board["installed"].discard("pio|platformio")
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    missing = run(_context(tmp_path), action="upload", path=str(project))
    assert not missing.ok and "PlatformIO Core is not installed" in missing.output and len(board["commands"]) == 1


def test_bootloader_needs_arduino_cli_a_board_and_a_programmer(tmp_path, board):
    context = _context(tmp_path)
    result = run(context, action="bootloader", board="uno", programmer="usbasp")
    assert result.ok and board["commands"][0][0] == ["/usr/bin/arduino-cli", "burn-bootloader", "-b",
                                                     "arduino:avr:uno", "-P", "usbasp", "-p", PORT]
    assert "programmer:" in run(context, action="bootloader", board="uno", programmer="rm -rf").output
    assert "give the board" in run(context, action="bootloader", programmer="usbasp").output
    board["installed"].discard("arduino-cli")
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    assert "arduino-cli is not installed" in run(context, action="bootloader", fqbn="arduino:avr:nano",
                                                  programmer="usbasp").output


def test_micropython_copy_and_esp_flash(tmp_path, board):
    script = tmp_path / "sensor.py"
    script.write_text("print('hi')\n")
    image = tmp_path / "firmware.bin"
    image.write_bytes(b"\xe9" * 64)
    context = _context(tmp_path)
    assert run(context, action="micropython_copy", path=str(script), remote_name="lib/sensor.py").ok
    assert board["commands"][0] == (["/usr/bin/mpremote", "connect", PORT, "cp", str(script), ":lib/sensor.py"], 120)
    assert run(context, action="micropython_copy", path=str(script)).ok
    assert board["commands"][1][0][-1] == ":sensor.py"
    assert run(context, action="esp_flash", path=str(image), address="0x1000", chip="esp32").ok
    assert board["commands"][2][0] == ["/usr/bin/esptool", "--chip", "esp32", "--port", PORT, "write_flash",
                                       "0x1000", str(image)]
    assert run(context, action="esp_flash", path=str(image), address="", chip="").ok
    assert board["commands"][3][0][2] == "auto" and board["commands"][3][0][-2] == "0x0"
    assert "does not exist" in run(context, action="esp_flash", path=str(tmp_path / "none.bin")).output


def test_missing_mpremote_and_esptool(tmp_path, board):
    from engine.domains.framework import dependencies

    board["installed"] = set()
    dependencies.clear_cache()
    script = tmp_path / "main.py"
    script.write_text("")
    context = _context(tmp_path)
    assert "mpremote is not installed" in run(context, action="micropython_copy", path=str(script)).output
    assert "esptool is not installed" in run(context, action="esp_flash", path=str(script)).output


@pytest.mark.parametrize("output, hint", [
    ("avrdude: ser_open(): can't open device \"/dev/ttyUSB0\": Permission denied", "/dev/ttyUSB0"),
    ("avrdude: stk500_getsync() attempt 10 of 10: not in sync: resp=0x00", "cpu=atmega328old"),
    ("A fatal error occurred: Failed to connect to ESP32: No serial data received.", "hold BOOT"),
    ("something else went wrong", None),
])
def test_failures_come_with_a_hint(tmp_path, board, output, hint):
    image = tmp_path / "firmware.bin"
    image.write_bytes(b"\xe9")
    board["answer"] = (2, output)
    result = run(_context(tmp_path), action="esp_flash", path=str(image))
    data = json.loads(result.output)
    assert not result.ok and data["done"] is False and data["output"] == output
    assert (hint in data["hint"]) if hint else "hint" not in data


def test_permission_texts_name_what_is_written():
    tool = ElecUploadTool()
    assert "BURN THE BOOTLOADER" in tool.permission_summary({"action": "bootloader", "port": PORT,
                                                             "programmer": "usbasp"})
    flash = tool.permission_summary({"action": "esp_flash", "port": PORT, "path": "fw.bin"})
    assert "WRITE A FIRMWARE IMAGE" in flash and "fw.bin at 0x0" in flash
    assert "WRITE TO A REAL BOARD: upload blink.ino" in tool.permission_summary({"action": "upload", "port": PORT,
                                                                                 "path": "blink.ino"})
