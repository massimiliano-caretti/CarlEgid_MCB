"""The ElecInspectTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import _ElecTool, _json, _path
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_inspect
# --------------------------------------------------------------------------- #

class ElecInspectTool(_ElecTool):
    name = "elx_inspect"
    group = "documents"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = (
        "Read electronics files offline, by CarlEgid's code (the source is not changed): firmware images (.hex / "
        ".ihx / .uf2 / .elf / .axf / .bin: checks, sizes, target), logic-analyser captures (.vcd / sigrok .sr: "
        "channels and edges summarised, an SVG step chart of up to 6 channels written to the chat's outputs, and "
        "optional decoding of uart, i2c or spi from the channels you map), SimulIDE circuits (.sim1 / .simu: the "
        "components). Returns JSON. Other protocols: sigrok-cli / PulseView. Record a capture with elx_instrument; "
        "simulate circuits with elx_spice.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "Firmware image, capture (.vcd / .sr) or SimulIDE circuit"},
        "decode": {"type": "string", "enum": ["uart", "i2c", "spi", ""],
                   "description": "Captures: protocol to decode ('' = none)"},
        "channels": {"type": "object", "description": "Captures: the capture's channel name for each signal",
                     "properties": {
                         "rx": {"type": "string", "description": "uart: the RX / TX line"},
                         "sda": {"type": "string", "description": "i2c: data"},
                         "scl": {"type": "string", "description": "i2c: clock"},
                         "sck": {"type": "string", "description": "spi: clock"},
                         "mosi": {"type": "string", "description": "spi: MOSI (optional)"},
                         "miso": {"type": "string", "description": "spi: MISO (optional)"},
                         "cs": {"type": "string", "description": "spi: chip select (optional)"}}},
        "baud": {"type": "number", "description": "uart: baud rate (omitted: estimated from the shortest pulse)"},
        "mode": {"type": "integer", "enum": [0, 1, 2, 3], "default": 0, "description": "spi: mode (CPOL, CPHA)"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, firmware, logic, plot

        path = _path(arguments, context)
        suffix = path.suffix.lower()
        if suffix in (".hex", ".ihx", ".uf2", ".elf", ".axf", ".bin"):
            return ToolResult(_json(firmware.inspect(path)))
        if suffix in (".sim1", ".simu"):
            return ToolResult(_json(simulide_circuit(path)))
        capture = logic.read_capture(path)
        result = logic.summary(capture)
        files = []
        decode = str(arguments.get("decode") or "")
        channels = dict(arguments.get("channels") or {})
        if decode == "uart":
            result["decoded"] = logic.decode_uart(capture, channels.get("rx", ""), arguments.get("baud"))
        elif decode == "i2c":
            result["decoded"] = logic.decode_i2c(capture, channels.get("sda", ""), channels.get("scl", ""))
        elif decode == "spi":
            result["decoded"] = logic.decode_spi(capture, channels.get("sck", ""), channels.get("mosi", ""),
                                                 channels.get("miso", ""), channels.get("cs", ""),
                                                 int(arguments.get("mode") or 0))
        elif decode:
            raise ElectronicsError("decode: uart, i2c or spi (other protocols: sigrok-cli / PulseView)")
        shown = [name for name in (channels.values() or capture["channels"]) if name in capture["channels"]][:6] or \
            list(capture["channels"])[:6]
        times = sorted({t for name in shown for t, _ in capture["channels"][name]})[:3000]
        if len(times) >= 2:
            import bisect
            series = []
            for offset, name in enumerate(shown):
                points = capture["channels"][name]
                stamps = [t for t, _ in points]
                series.append((name, [points[max(bisect.bisect_right(stamps, t) - 1, 0)][1] + offset * 1.5
                                      for t in times]))
            svg = plot.line_chart(times, series, title=path.name, x_label="time (s)", y_label="level", step=True)
            target = _common_module._output(context, f"{path.stem}_capture", ".svg")
            target.write_text(svg, encoding="utf-8")
            files.append(target)
        return ToolResult(_json(result), files=files)


def simulide_circuit(path: Path) -> dict:
    """A SimulIDE circuit (XML): its components with their main properties."""
    from engine.domains.engineering.electronics import ElectronicsError
    from engine.formats.fritzing.xmlsafe import FritzingError, parse

    try:
        root = parse(path.read_bytes(), "SimulIDE circuit")      # entities / DTDs refused (hostile XML)
    except FritzingError as exc:
        raise ElectronicsError(f"{path.name} is not a readable SimulIDE circuit: {exc}") from exc
    skipped = {"itemtype", "type", "objectName", "x", "y", "rotation", "hflip", "vflip", "labelx", "labely",
               "labelrot", "valLabelx", "valLabely", "valLabRot", "Show_id", "Show_Val", "mainComp"}
    items, wires = [], 0
    for element in root.iter():
        kind = element.attrs.get("itemtype") or element.attrs.get("type")
        if kind == "Connector":
            wires += 1
        if not kind or kind in ("Connector", "Node"):
            continue
        keep = [(k, v) for k, v in element.attrs.items() if k not in skipped and len(v) < 60][:6]
        items.append({"type": kind, "id": element.attrs.get("id") or element.attrs.get("objectName", ""), **dict(keep)})
    return {"file": path.name, "components": items[:200], "wires": wires,
            "note": "open it in SimulIDE to run the simulation (the circuit and the Arduino sketch together)"}
