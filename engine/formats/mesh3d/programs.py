"""
Optional programs for 3D work: Blender (save a .blend, list the objects of a .blend) and slicers (G-code).

Nothing is installed or downloaded: a program is used only when it is on the PATH, in tools.extra_program_dirs or the
carlegid_tools conda environment (engine/core/platform/program_paths.py), or configured in the settings (model3d.blender /
model3d.slicer). The callers run the commands in the task sandbox with the network off and a time
limit (engine/tools/media/model3d.py, engine/tools/files/inspect.py). Blender always runs with --factory-startup and
--disable-autoexec: the Python scripts a .blend may carry never run.

Slicers: PrusaSlicer / SuperSlicer / Slic3r (--export-gcode, a printer profile .ini optional), OrcaSlicer
(--slice 0, a profile optional) and CuraEngine (a machine definition .def.json is required: model3d.slicer_config).
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.platform.program_paths import which

BLENDER_NAMES = ("blender",)
SLICER_NAMES = (("prusa", ("prusa-slicer", "PrusaSlicer", "prusaslicer", "superslicer", "SuperSlicer")),
                ("orca", ("orca-slicer", "OrcaSlicer", "orcaslicer")),
                ("slic3r", ("slic3r", "Slic3r")),
                ("cura", ("CuraEngine", "curaengine")))
INSTALL_BLENDER = "install Blender (blender.org or the system packages) so that the `blender` command is on the PATH"
INSTALL_SLICER = ("install a slicer with a command line: PrusaSlicer (prusa-slicer), OrcaSlicer (orca-slicer), Slic3r "
                  "or CuraEngine (with a printer definition in model3d.slicer_config)")


def find_blender(configured: str = "") -> str | None:
    if configured:
        found = which(configured) or (configured if Path(configured).is_file() else None)
        return found
    for name in BLENDER_NAMES:
        found = which(name)
        if found:
            return found
    return None


def find_slicer(configured: str = "") -> tuple[str, str] | None:
    """(kind, executable) of the configured or first slicer found, None when there is none."""
    if configured:
        executable = which(configured) or (configured if Path(configured).is_file() else None)
        if not executable:
            return None
        lowered = Path(configured).name.lower()
        kind = next((kind for kind, names in SLICER_NAMES if any(n.lower() in lowered for n in names)), "prusa")
        return kind, executable
    for kind, names in SLICER_NAMES:
        for name in names:
            found = which(name)
            if found:
                return kind, found
    return None


def _orca_profile_type(path: str) -> str:
    """The "type" of an OrcaSlicer profile JSON (machine / process / filament), "" when it cannot be read."""
    import json

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace")[:2_000_000])
    except (OSError, ValueError):
        return ""
    return str(data.get("type") or "").lower() if isinstance(data, dict) else ""


def slicer_command(kind: str, executable: str, model: Path, output: Path, config: str = "") -> list[str] | str:
    """The command that slices model into output (G-code), or a text explaining why it cannot run."""
    if kind == "cura":
        if not config or not Path(config).is_file():
            return ("CuraEngine needs a printer definition (.def.json): set model3d.slicer_config to its path "
                    "(Cura keeps them in its resources/definitions folder)")
        return [executable, "slice", "-j", config, "-l", str(model), "-o", str(output)]
    if kind == "orca":
        # --outputdir: OrcaSlicer names the G-code itself; a profile is a machine / process JSON (--load-settings)
        # or a filament JSON (--load-filaments), told apart by its "type"
        command = [executable, "--slice", "0", "--outputdir", str(output.parent)]
        if config and Path(config).is_file():
            command += ["--load-filaments" if _orca_profile_type(config) == "filament" else "--load-settings", config]
        return command + [str(model)]
    command = [executable, "--export-gcode", "--output", str(output)]
    if config and Path(config).is_file():
        command += ["--load", config]
    return command + [str(model)]


BLEND_LISTING_SCRIPT = (
    "import bpy, json\n"
    "rows = []\n"
    "for o in bpy.data.objects:\n"
    "    row = {'name': o.name, 'type': o.type, 'dimensions': [round(v, 5) for v in o.dimensions],\n"
    "           'location': [round(v, 5) for v in o.location]}\n"
    "    if o.type == 'MESH':\n"
    "        row['vertices'] = len(o.data.vertices); row['faces'] = len(o.data.polygons)\n"
    "        row['materials'] = [m.name for m in o.data.materials if m]\n"
    "    rows.append(row)\n"
    "info = {'objects': rows, 'scenes': [s.name for s in bpy.data.scenes],\n"
    "        'unit': bpy.context.scene.unit_settings.length_unit, 'scale': bpy.context.scene.unit_settings.scale_length,\n"
    "        'version': bpy.app.version_string}\n"
    "print('CARLEGID_JSON ' + json.dumps(info))\n"
)


def blend_listing_command(blender: str, blend: Path) -> list[str]:
    return [blender, "--background", "--factory-startup", "--disable-autoexec", str(blend),
            "--python-expr", BLEND_LISTING_SCRIPT]


def parse_blend_listing(output: str) -> str:
    """Readable text of the objects printed by BLEND_LISTING_SCRIPT ("" when the output has none)."""
    line = next((line for line in output.splitlines() if line.startswith("CARLEGID_JSON ")), "")
    if not line:
        return ""
    try:
        info = json.loads(line[len("CARLEGID_JSON "):])
    except ValueError:
        return ""
    lines = [f"Blender {info.get('version', '?')} read the file: scenes {', '.join(info.get('scenes', []))}, "
             f"unit {info.get('unit', '?')} (scale {info.get('scale', 1)})"]
    for row in info.get("objects", [])[:60]:
        dims = " x ".join(str(v) for v in row.get("dimensions", []))
        extra = f", {row['vertices']:,} vertices, {row['faces']:,} faces" if "vertices" in row else ""
        materials = f", materials: {', '.join(row['materials'])}" if row.get("materials") else ""
        lines.append(f"- {row.get('name')} ({row.get('type')}): {dims} m{extra}{materials}")
    return "\n".join(lines)


def blender_save_command(blender: str, script: Path, output: Path) -> list[str]:
    return [blender, "--background", "--factory-startup", "--disable-autoexec", "--python", str(script), "--", str(output)]
