"""The AeroRunTool tool."""

from __future__ import annotations

import asyncio
import re
import subprocess
from pathlib import Path
from typing import Any


from engine.core.platform import processes
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.domains.engineering.aeronautics import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.aeronautics.tools.common import _agent, _errors, _outputs, _result, _settings
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# aero_run
# --------------------------------------------------------------------------- #

PROGRAMS = ("xfoil", "avl", "jsbsim")


def _program(key: str) -> str | None:
    from engine.domains.framework import dependencies

    dep = next(d for d in _agent().dependencies if d.key == key)
    return dependencies._program(dep.target) or None


def _run(command: list[str], prefix: list[str] | None, stdin: str, cwd: Path, timeout_s: float) \
        -> subprocess.CompletedProcess:
    from engine.domains.engineering.aeronautics import AeroError

    try:
        return processes.run([*(prefix or []), *command], input=stdin, capture_output=True, text=True,
                              timeout=timeout_s, cwd=str(cwd), check=False)
    except subprocess.TimeoutExpired as exc:
        raise AeroError(f"{Path(command[0]).name} did not finish in {timeout_s:.0f} s") from exc
    except OSError as exc:
        raise AeroError(f"{Path(command[0]).name} not started: {exc}") from exc


def _prefix(context: ToolContext, program: str, folder: Path, readable: list[Path]) -> list[str] | None:
    from engine.sandbox.core import PURPOSE_SCRIPT, sandbox_prefix_for

    return sandbox_prefix_for(context, purpose=PURPOSE_SCRIPT, extra_writable=[folder], network=False,
                              readable=[*readable, Path(program).resolve().parent.parent], cwd=folder)


def _run_program(program_key: str, args: dict, paths: dict[str, Path], context: ToolContext, program: str) \
        -> tuple[Any, list[Path], list[str]]:
    from engine.domains.engineering.aeronautics import AeroError, airfoils, wings

    from engine.formats.scientific_files.plot import unique_output

    base = _outputs(context)
    folder = unique_output(base, f"{program_key}_run", "")
    folder.mkdir(parents=True)
    timeout = float(_settings(context).program_timeout_s)
    notes = [f"program: {program}", f"run folder: {folder}"]
    readable: list[Path] = []
    if program_key == "xfoil":
        naca = args.get("naca")
        airfoil_file = None
        if not naca:
            if paths.get("path"):
                name, coords = airfoils.coordinates(paths["path"].read_text(encoding="utf-8", errors="replace"))
            else:
                name, coords = airfoils.coordinates(args.get("airfoil"))
            airfoil_file = "airfoil.dat"
            (folder / airfoil_file).write_text(airfoils.write_dat(name, coords), encoding="utf-8")
        script = airfoils.xfoil_script(airfoil_file, naca, float(args.get("reynolds") or 1e6),
                                       float(args.get("mach") or 0.0), float(args.get("alpha_start", -4)),
                                       float(args.get("alpha_end", 14)), float(args.get("alpha_step", 0.5)),
                                       float(args.get("ncrit", 9)), int(args.get("iterations", 200)))
        (folder / "xfoil_input.txt").write_text(script, encoding="utf-8")
        run = _run([program], _prefix(context, program, folder, readable), script, folder, timeout)
        polar = folder / "polar.txt"
        if not polar.is_file():
            raise AeroError(f"XFOIL wrote no polar: {(run.stdout or run.stderr)[-600:]}")
        parsed = airfoils.read_polar(polar.read_text(encoding="utf-8", errors="replace"),
                                     args.get("linear_range_deg") or (-4.0, 6.0))
        parsed.pop("_columns", None)
        if parsed["rows"] < 3:
            notes.append("few converged points: XFOIL did not converge at many angles (try more iterations, a "
                         "smaller step, or a different Reynolds number)")
        return parsed, [polar], notes
    if program_key == "avl":
        if paths.get("path"):
            source = paths["path"]
            text = source.read_text(encoding="utf-8", errors="replace")
            for afile in re.findall(r"^\s*AFILE\s*\n\s*(\S+)", text, re.M | re.I):
                candidate = (source.parent / afile).resolve()
                if candidate.is_file() and candidate.parent == source.parent.resolve():
                    (folder / candidate.name).write_bytes(candidate.read_bytes())
        else:
            text = wings.avl_input(str(args.get("name") or "aircraft"), args.get("sref"), args.get("cref"),
                                   args.get("bref"), args.get("surfaces") or [], float(args.get("mach") or 0),
                                   args.get("xref") or (0.0, 0.0, 0.0), float(args.get("cdp") or 0))
        (folder / "aircraft.avl").write_text(text, encoding="utf-8")
        script = wings.avl_script("aircraft.avl", float(args.get("alpha_deg", 4.0)))
        run = _run([program], _prefix(context, program, folder, readable), script, folder, timeout)
        forces, stability_file = folder / "forces.txt", folder / "stability.txt"
        if not forces.is_file():
            raise AeroError(f"AVL wrote no forces file: {(run.stdout or run.stderr)[-600:]}")
        result = {"forces": wings.parse_avl(forces.read_text(encoding="utf-8", errors="replace"))["main"]}
        files = [forces]
        if stability_file.is_file():
            result["stability"] = wings.parse_avl(stability_file.read_text(encoding="utf-8", errors="replace"))["main"]
            files.append(stability_file)
        return result, files, notes
    if program_key == "jsbsim":
        script_path = paths.get("path")
        if script_path is None:
            raise AeroError("give path: the JSBSim script XML")
        root = paths.get("root") or script_path.parent.parent
        readable += [root, script_path]
        command = [program, f"--root={root}", f"--script={script_path}"]
        if args.get("end_time"):
            command.append(f"--end={float(args['end_time'])}")
        before = set(folder.iterdir())
        run = _run(command, _prefix(context, program, folder, readable), "", folder, timeout)
        produced = sorted(set(folder.iterdir()) - before)
        tail = (run.stdout or "")[-2000:]
        if run.returncode != 0:
            raise AeroError(f"JSBSim failed: {(run.stderr or run.stdout)[-800:]}")
        return {"exit_code": run.returncode, "output_tail": tail,
                "files": [p.name for p in produced]}, produced, notes
    raise AeroError(f"program: one of {', '.join(PROGRAMS)}")


class AeroRunTool(DomainTool):
    name = "aero_run"
    group = "science"
    read_only = False                   # runs a local program; writes its files in a new folder of the outputs
    path_scope = PATH_SCOPE_READ        # the inputs are only read (copied into the run folder)
    path_arguments = ("path", "root")
    description = (
        "Runs a free program the user installed (XFOIL, AVL or JSBSim; availability: doctor / capability "
        "discovery), sandboxed with the network off, in a new folder of the chat's outputs, and parses its results: "
        "xfoil = viscous polar (clmax, stall, drag, best L/D); avl = forces, induced drag, span efficiency, "
        "stability derivatives, neutral point; jsbsim = a script run (the files it writes). When the program is "
        "missing it says how to install it (it never installs anything). Each program's arguments: find_tools "
        "'aero_run <program>'.")
    input_schema = {"type": "object", "properties": {
        "program": {"type": "string", "enum": list(PROGRAMS), "description": "The program to run"},
        "path": {"type": "string", "description": "xfoil: an airfoil .dat; avl: a .avl file; jsbsim: the script "
                                                  "XML"},
        "root": {"type": "string", "description": "jsbsim: the JSBSim root with the aircraft / engine folders "
                                                  "(the script's grandparent folder when absent)"},
        "args": {"type": "object", "description": "The program's arguments"}}, "required": ["program"]}
    operation_key = "program"
    operations = tool_specs.RUN_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Aeronautics: run {program} (sandboxed, in the chat's outputs folder)",
                   program=str(arguments.get("program") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies

        key = str(arguments.get("program") or "").strip().lower()
        if key not in PROGRAMS:
            return ToolResult.failure(f"unknown program {key!r}: one of {', '.join(PROGRAMS)}")
        services: SettingsView = context.services
        problem = dependencies.require(_agent(), [key], services.settings)
        if problem:
            fallback = {"xfoil": "Meanwhile aero_compute panel / thin_airfoil give inviscid results (no drag, no "
                                 "stall).",
                        "avl": "Meanwhile aero_compute vlm / lifting_line give the wing alone.",
                        "jsbsim": "Meanwhile aero_compute gives the performance and the stability modes."}[key]
            return ToolResult.failure(f"{problem}\n{fallback}")
        program = _program(key)
        if not program:
            return ToolResult.failure(f"{key} not found on this computer")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        paths: dict[str, Path] = {}
        for name in ("path", "root"):
            if str(arguments.get(name) or "").strip():
                paths[name] = resolve_target(str(arguments[name]).strip(), self.path_base(context))
                if not paths[name].exists():
                    return ToolResult.failure(f"not found: {paths[name]}")
        await context.status(msg("Aeronautics: running {program}", program=key))
        try:
            data, files, notes = await asyncio.to_thread(_run_program, key, dict(args), paths, context, program)
        except (*_errors(), OSError) as exc:
            return ToolResult.failure(f"{key} not run: {exc}")
        return _result(f"aeronautics {key} run", data, [], files, notes)
