"""
The "electronics" domain agent (Practical Electronics, the user's "elettronica pratica"): Arduino-family boards,
ESP32 / ESP8266 / RP2040 / Teensy / STM32, MicroPython, circuits and their calculations, SPICE simulation, schematic
review, datasheets, KiCad PCBs, Fritzing sketches, logic captures, bench instruments, parts inventory and project
notebooks.

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the field (Arduino, ESP32, breadboard,
resistenza per LED, saldatore, oscilloscopio, KiCad, Gerber, ngspice...), its file formats (.ino, .fzz, .kicad_sch,
platformio.ini, .cir, .uf2, .vcd...) or "@electronics". Golden rule: values, simulation results, sizes, decodes and
checks are computed by engine/domains/engineering/electronics (or by the free programs the user installed), never by the model.

Moved here from the main loop: the Fritzing and KiCad tools (create_fritzing, edit_fritzing, create_kicad_schematic,
edit_kicad) are this agent's tools for the deep work; they keep their keyword offering in the main loop, and
inspect_file / the upload describers keep describing .fzz / KiCad / Gerber files there, so nothing the user does
today changes. DXF stays shared (mechanical drawings, enclosures). Enclosures are printed with the Digital
Fabrication agent's tools (fab_model check, fab_compute fits), reused here, not duplicated.
A board or device is written (upload, bootloader, serial send, instrument command) only by the tools that ask the
user every time. One computation stays in the main loop as a keyword-only tool (elx_compute).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency, OnlineService
from engine.domains.engineering.electronics.tools import AGENT_TOOLS, ElecComputeTool  # noqa: F401  (main_tools: the .md)
from engine.domains.engineering.fabrication.tools import FabComputeTool, FabModelTool

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
EXTRA_DIRS = " (then add its folder to tools.extra_program_dirs if the command is not on the PATH)"

ARDUINO_INDEX = OnlineService(
    "arduino_index", "Arduino package index (downloads.arduino.cc and the boards-manager URLs of the cores)",
    "search and download board cores and libraries for arduino-cli", consent=True,
    note="downloads once; compiling and uploading then work offline")
PARTS_SERVICE = OnlineService(
    "parts_prices", "Parts price / stock search (web)", "prices and availability of electronic parts",
    consent=True, note="only when electronics.parts_lookup is on; results are links to the shops' pages")
DATASHEET_SITES = OnlineService(
    "datasheets", "Datasheet and documentation pages", "manufacturer datasheets, pinouts, library docs",
    consent=False, note="public pages read with web_search / fetch_webpage; always cite the link")

AGENT = load_agent(
    Path(__file__).with_name("electronics.md"),
    agent_tools=AGENT_TOOLS + (FabModelTool, FabComputeTool),
    dependencies=(
        Dependency("arduino_cli", "arduino-cli", PROGRAM, "arduino-cli",
                   "board detection, compile, upload, cores and libraries for every Arduino family", "GPL-3.0",
                   {"linux": "curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | "
                             "BINDIR=~/.local/bin sh" + EXTRA_DIRS,
                    "windows": "winget install ArduinoSA.CLI" + EXTRA_DIRS,
                    "macos": "brew install arduino-cli"},
                   url="https://arduino.github.io/arduino-cli/"),
        Dependency("platformio", "PlatformIO Core", PROGRAM, "pio|platformio",
                   "build / upload of platformio.ini projects (ESP-IDF, STM32, many boards)", "Apache-2.0",
                   {"any": "pipx install platformio (or python -m pip install platformio)"},
                   url="https://platformio.org/install/cli"),
        Dependency("ngspice", "ngspice", PROGRAM, "ngspice|ngspice_con",
                   "SPICE simulation (transient, AC, DC, operating point)", "BSD-3-Clause",
                   {"linux": "sudo apt install ngspice",
                    "windows": "download ngspice-*_64.7z from https://ngspice.sourceforge.io/download.html and use "
                               "Spice64\\bin\\ngspice_con.exe" + EXTRA_DIRS,
                    "macos": "brew install ngspice"},
                   url="https://ngspice.sourceforge.io"),
        Dependency("kicad_cli", "KiCad (kicad-cli)", PROGRAM, "kicad-cli",
                   "ERC / DRC, Gerber / drill / placement / STEP export, 3D render, SPICE netlists", "GPL-3.0+",
                   {"linux": "sudo apt install kicad (KiCad 8+: the kicad PPA or flatpak)",
                    "windows": "winget install KiCad.KiCad" + EXTRA_DIRS,
                    "macos": "brew install --cask kicad (kicad-cli is in KiCad.app/Contents/MacOS)" + EXTRA_DIRS},
                   url="https://www.kicad.org/download/"),
        Dependency("simavr", "simavr", PROGRAM, "simavr", "AVR sketches (Uno, Nano, Mega) simulated without a "
                   "board, serial output read", "GPL-3.0",
                   {"linux": "sudo apt install simavr", "macos": "brew tap osx-cross/avr && brew install simavr"},
                   url="https://github.com/buserror/simavr", oses=("linux", "macos")),
        Dependency("simulide", "SimulIDE", PROGRAM, "simulide|SimulIDE",
                   "circuit + Arduino simulation with a GUI (the best free option on Windows, where simavr is not "
                   "available)", "AGPL-3.0 (older releases GPL-3.0)",
                   {"any": "download it from https://simulide.com/p/downloads/" + EXTRA_DIRS},
                   url="https://simulide.com"),
        Dependency("sigrok_cli", "sigrok-cli", PROGRAM, "sigrok-cli",
                   "captures from USB logic analysers, decoders for many protocols", "GPL-3.0+",
                   {"linux": "sudo apt install sigrok-cli",
                    "windows": "download the sigrok-cli installer from https://sigrok.org/wiki/Downloads",
                    "macos": "see https://sigrok.org/wiki/Mac_OS_X (Homebrew tap or build)"},
                   url="https://sigrok.org"),
        Dependency("pyserial", "pyserial", ENGINE, "serial", "serial monitor: ports, read, send", "BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="pyserial")}, url="https://pyserial.readthedocs.io"),
        Dependency("pyvisa", "PyVISA + pyvisa-py", ENGINE, "pyvisa", "SCPI multimeters, oscilloscopes, supplies over "
                   "USB / LAN", "MIT", {"any": ENGINE_PIP.format(name="pyvisa pyvisa-py")},
                   url="https://pyvisa.readthedocs.io"),
        Dependency("mpremote", "mpremote", PROGRAM, "mpremote", "MicroPython boards: copy files, run scripts", "MIT",
                   {"any": "pipx install mpremote (or python -m pip install mpremote)"},
                   url="https://docs.micropython.org/en/latest/reference/mpremote.html"),
        Dependency("esptool", "esptool", PROGRAM, "esptool|esptool.py", "ESP32 / ESP8266 firmware images (MicroPython "
                   "firmware, factory images)", "GPL-2.0+",
                   {"any": "pipx install esptool (or python -m pip install esptool)"},
                   url="https://github.com/espressif/esptool"),
    ),
    online=(ARDUINO_INDEX, PARTS_SERVICE, DATASHEET_SITES),
)
