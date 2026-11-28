"""
Tools of the "electronics" domain agent (engine/domains/engineering/electronics/agent.py): practical electronics with
Arduino-family boards, circuits, PCBs and bench instruments. Every value, size, simulation result, decode and check
is computed by engine/domains/engineering/electronics (or by a free program the user installed), never by the model.

  elx_compute     exact calculations: Ohm's law, dividers, LED resistors, filters, op-amps, regulators, batteries,
                   wires, 555, LiPo, solar, E series, colour bands, capacitor / SMD codes (read only; also a
                   keyword-only main-loop tool)
  elx_board       pin maps of the boards, sketch checks against a board, porting, boards plugged in (read only)
  elx_build       compile a sketch (arduino-cli / PlatformIO) and fix it until it builds; simulate an AVR sketch
                   with simavr when no board is connected
  elx_packages    board cores and libraries: list / search / install (downloads: the user's online OK, and the
                   install itself is confirmed)
  elx_upload      upload / burn bootloader / copy to a MicroPython board / flash an ESP image: ALWAYS confirmed by
                   the user, call by call, only in a turn where the user is present
  elx_serial      serial ports: list, baud detection, read (log + chart); send only after the user's confirmation
  elx_spice       SPICE netlists checked and simulated with ngspice (also from a KiCad schematic), raw files of
                   ngspice / LTspice, LTspice .asc schematics; charts (time / Bode)
  elx_review      schematic review of a KiCad / Fritzing netlist, with the power budget (read only)
  elx_datasheet   absolute maximum ratings and pin tables from a datasheet PDF, checked against the circuit
  elx_pcb         kicad-cli ERC / DRC / Gerber / drill / placement / STEP / render / BOM, a fab package, the fab
                   rule check, an enclosure for 3D printing
  elx_inspect     firmware files (HEX / UF2 / ELF / BIN), logic captures (VCD / sigrok .sr) with UART / I2C / SPI
                   decoding, SimulIDE circuits (read only)
  elx_instrument  SCPI instruments (pyvisa) and logic-analyser captures (sigrok-cli): every command confirmed
  elx_bench       the user's parts inventory and project notebooks; optional online price / stock lookup

Reads never change the source; writes go to the chat's outputs folder with names that replace nothing; build and
simulation programs run in the task sandbox with the network off; only the confirmed hardware actions run on the
host (they need the USB / serial devices).
"""

from __future__ import annotations

# Split by responsibility into: common, bench, board, build, compute, datasheet, inspect, instrument, packages, pcb,
# review, serial, spice, upload, catalog. Every name of the old module stays importable from here: its imports, then
# its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.engineering.electronics.tools.common": (
        "MAX_RESULT_CHARS", "_AsyncElecTool", "_ElecTool", "_agent", "_board", "_fqbn", "_hardware_refusal", "_json",
        "_output_dir", "_outputs", "_path", "_write_svg", "arduino_dirs", "compile_sketch", "electronics_settings",
        "kicad_dirs", "_host", "_output", "_program", "_require", "_sandboxed",
    ),
    "engine.domains.engineering.electronics.tools.bench": ("ElecBenchTool",),
    "engine.domains.engineering.electronics.tools.board": ("ElecBoardTool",),
    "engine.domains.engineering.electronics.tools.build": ("ElecBuildTool", "SIMAVR_MCU", "_TIMED_RUN"),
    "engine.domains.engineering.electronics.tools.compute": ("ElecComputeTool", "VALUE_ACTIONS"),
    "engine.domains.engineering.electronics.tools.datasheet": ("ElecDatasheetTool",),
    "engine.domains.engineering.electronics.tools.inspect": ("ElecInspectTool", "simulide_circuit"),
    "engine.domains.engineering.electronics.tools.instrument": ("ElecInstrumentTool",),
    "engine.domains.engineering.electronics.tools.packages": ("ElecPackagesTool",),
    "engine.domains.engineering.electronics.tools.pcb": ("ElecPcbTool",),
    "engine.domains.engineering.electronics.tools.review": ("ElecReviewTool",),
    "engine.domains.engineering.electronics.tools.serial": ("ElecSerialTool",),
    "engine.domains.engineering.electronics.tools.spice": ("ElecSpiceTool",),
    "engine.domains.engineering.electronics.tools.upload": ("ElecUploadTool",),
    "engine.domains.engineering.electronics.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "os", "sys", "zipfile"))
