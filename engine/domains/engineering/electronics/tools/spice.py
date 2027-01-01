"""The ElecSpiceTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    _AsyncElecTool,
    _json,
    _path,
    _write_svg,
    electronics_settings,
    kicad_dirs,
)
from engine.domains.engineering.electronics.tools.tool_specs import SPICE_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_spice
# --------------------------------------------------------------------------- #

class ElecSpiceTool(_AsyncElecTool):
    name = "elx_spice"
    group = "documents"
    path_scope = "file_read"
    description = (
        "SPICE circuits: check (parse a netlist given as path or text: nodes, ground, elements, analyses, problems), "
        "simulate (run it in ngspice: transient / AC / DC / operating point...; per-vector summaries computed by "
        "CarlEgid's code and SVG charts, time or Bode with phase), read_raw (summaries and charts of an ngspice / "
        "LTspice .raw file), read_asc (components of an LTspice .asc schematic), from_kicad (a .kicad_sch exported "
        "to a SPICE netlist with kicad-cli; simulated too when analysis is given). ngspice and kicad-cli are used "
        "when installed (availability: doctor / capability discovery) and run in the task sandbox with the network "
        "off; a netlist with a .control block runs only where the sandbox isolates it. Writes new files in the "
        "chat's outputs (netlist copy, .raw, log, charts); the source files are not changed. For hand formulas use "
        "elx_compute; for PCB checks, elx_pcb.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(SPICE_SPECS), "description": "What to do"},
        "path": {"type": "string", "description": "check / simulate: the netlist (.cir / .net / .sp); read_raw: "
                                                  "the .raw; read_asc: the .asc; from_kicad: the .kicad_sch"},
        "netlist": {"type": "string", "description": "check / simulate: netlist text (instead of a path)"},
        "analysis": {"type": "string", "description": "simulate / from_kicad: an analysis line added before .end, "
                                                      "e.g. .tran 10u 10m, .ac dec 50 1 1meg, .op"},
        "vectors": {"type": "array", "items": {"type": "string"},
                    "description": "Vectors to summarise and chart, e.g. v(out), i(v1) (omitted: all, charts up "
                                   "to 6)"}},
        "required": ["action"]}
    operations = SPICE_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, spice

        action = str(arguments.get("action") or "")
        if action == "read_asc":
            return ToolResult(_json(spice.read_asc(_path(arguments, context))))
        if action == "read_raw":
            path = _path(arguments, context)
            plots = await asyncio.to_thread(spice.read_raw, path)
            return self._results(plots, arguments, context, path.stem, {"raw": str(path)})
        if action == "from_kicad":
            return await self._from_kicad(arguments, context)
        source, text = self._netlist(arguments, context)
        netlist = spice.parse_netlist(text)
        if action == "check":
            return ToolResult(_json(netlist.to_dict()))
        if action == "simulate":
            return await self._simulate(source, netlist, arguments, context)
        raise ElectronicsError("action: check, simulate, read_raw, read_asc, from_kicad")

    def _netlist(self, arguments: dict, context: ToolContext) -> tuple[Path | None, str]:
        from engine.domains.engineering.electronics import ElectronicsError

        if arguments.get("path"):
            path = _path(arguments, context)
            return path, path.read_text(encoding="utf-8", errors="replace")
        text = str(arguments.get("netlist") or "")
        if not text.strip():
            raise ElectronicsError("give the netlist path or its text")
        return None, text

    async def _simulate(self, source: Path | None, netlist, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, spice

        blocking = [p for p in netlist.problems if "no ground" in p or "needs" in p or "unknown element" in p]
        if blocking:
            raise ElectronicsError("fix the netlist first: " + "; ".join(blocking))
        analysis = str(arguments.get("analysis") or "").strip()
        if analysis and not analysis.lower().startswith(spice.ANALYSES):
            raise ElectronicsError("analysis: a .tran / .ac / .dc / .op / .noise line")
        if not netlist.analyses and not netlist.control and not analysis:
            raise ElectronicsError("no analysis in the netlist: give one (e.g. .tran 10u 10m or .ac dec 50 1 1meg)")
        ngspice, problem = _common_module._program(context, "ngspice", electronics_settings(context).ngspice)
        if not ngspice:
            raise ElectronicsError(problem)
        stem = (source.stem if source else "circuit")
        text = source.read_text(encoding="utf-8", errors="replace") if source else str(arguments.get("netlist"))
        if source is None or analysis:
            lines = text.rstrip().splitlines()
            if analysis:
                end = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip().lower() == ".end"), None)
                lines.insert(end if end is not None else len(lines), analysis)
            if not any(line.strip().lower() == ".end" for line in lines):
                lines.append(".end")
            target = _common_module._output(context, stem, ".cir")
            target.write_text("\n".join(lines) + "\n", encoding="utf-8")
            netlist_path = target
        else:
            netlist_path = source
        raw = _common_module._output(context, stem, ".raw")
        log = _common_module._output(context, f"{stem}_ngspice", ".log")
        await context.status(msg("Simulating the circuit with ngspice"))
        run = await _common_module._sandboxed(context, spice.ngspice_command(ngspice, netlist_path, raw, log),
                               [netlist_path.parent], [raw.parent], float(electronics_settings(context).process_timeout_s),
                               f"ngspice {netlist_path.name}",
                               # a .control block is a script (shell, write, source): never on the bare host
                               require_isolation="the netlist has a .control block" if netlist.control else "")
        if not raw.is_file():
            detail = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else run.output
            return ToolResult.failure("ngspice did not produce results: " + truncate(detail.strip(), 2500))
        plots = await asyncio.to_thread(spice.read_raw, raw)
        return self._results(plots, arguments, context, stem, {"simulator": "ngspice", "netlist": str(netlist_path),
                                                               "raw": str(raw)})

    def _results(self, plots, arguments: dict, context: ToolContext, stem: str, head: dict) -> ToolResult:
        from engine.domains.engineering.electronics import plot, spice

        vectors = [str(v) for v in arguments.get("vectors") or []] or None
        summaries, files = [], []
        for index, item in enumerate(plots):
            summaries.append(spice.summarize(item, vectors))
            if item.data.shape[0] < 2:
                continue
            data = spice.series_for_plot(item, vectors)
            if not data["series"]:
                continue
            files.append(_write_svg(context, f"{stem}_{index + 1}", plot.line_chart(
                data["x"], data["series"], title=item.name, x_label=data["x_label"], y_label=data["y_label"],
                log_x=data["log_x"])))
            if data.get("phase"):
                files.append(_write_svg(context, f"{stem}_{index + 1}_phase", plot.line_chart(
                    data["x"], data["phase"], title=f"{item.name} - phase", x_label=data["x_label"],
                    y_label="phase (degrees)", log_x=True)))
        return ToolResult(_json({**head, "plots": summaries, "charts": [str(f) for f in files]}), files=files)

    async def _from_kicad(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, pcb, spice

        path = _path(arguments, context)
        if path.suffix.lower() != ".kicad_sch":
            raise ElectronicsError("from_kicad reads a .kicad_sch")
        cli, problem = _common_module._program(context, "kicad_cli", electronics_settings(context).kicad_cli)
        if not cli:
            raise ElectronicsError(problem)
        target = _common_module._output(context, path.stem, ".cir")
        run = await _common_module._sandboxed(context, pcb.kicad_command(cli, "spice_netlist", path, target),
                               [path.parent, *kicad_dirs()], [target.parent, *kicad_dirs()],
                               float(electronics_settings(context).process_timeout_s), f"kicad-cli netlist {path.name}")
        if not target.is_file():
            return ToolResult.failure("kicad-cli did not write the netlist: " + truncate(run.output.strip(), 2000))
        netlist = spice.parse_netlist(target.read_text(encoding="utf-8", errors="replace"))
        if not arguments.get("analysis"):
            return ToolResult(_json({"netlist": str(target), **netlist.to_dict(),
                                     "next": "give an analysis to simulate it (the symbols need SPICE models: "
                                             "Sim.* fields in KiCad)"}), files=[target])
        return await self._simulate(target, netlist, arguments, context)
