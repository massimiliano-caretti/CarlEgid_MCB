"""
Optional programs for 3D work: Blender (save a .blend, list the objects of a .blend) and slicers (G-code).

Nothing is installed or downloaded: a program is used only when it is on the PATH, in tools.extra_program_dirs or the
carlegid_tools conda environment (engine/core/platform/program_paths.py), or configured in the settings (model3d.blender /
model3d.slicer). The callers run the commands in the task sandbox with the network off and a time
limit (engine/tools/media/model3d.py, engine/tools/files/inspect.py). Blender always runs with --factory-startup and
--disable-autoexec: the Python scripts a .blend may carry never run.

Slicers: PrusaSlicer / SuperSlicer / Slic3r (--export-gcode, a printer profile .ini optional), OrcaSlicer
(--slice 0, a profile optional) and CuraEngine (a machine definition .def.json is required: model3d.slicer_config).

OrcaSlicer without a machine / process profile (measured 2026-12-22, OrcaSlicer 2.5.4): its built-in defaults refuse to
slice ("Relative extruder addressing requires resetting the extruder position at each layer... Add "G92 E0" to
layer_gcode", return -51, no G-code): they use relative E distances with an empty layer-change G-code. slicer_command()
then loads ORCA_DEFAULTS_FIX (that one key: "G92 E0" at each layer change, what Orca's own printer profiles do), written
next to the G-code as ORCA_DEFAULTS_NAME; a machine or process profile given by the user is used as it is.

CuraEngine details (measured with the cura-slicer snap 4.13.2, docs/research/2026-12-01-tools_formats-slicer.md):
- a printer definition names its extruder (machine_extruder_trains) by a file kept in Cura's resources/extruders
  folder, next to resources/definitions. CuraEngine looks only in the definition's own folder and in
  CURA_ENGINE_SEARCH_PATH: without that variable the extruder silently falls back to fdmextruder's defaults
  (2.85 mm filament instead of 1.75 mm: 2.65 times too little plastic). slicer_environment() sets it to the
  definition's folder, its sibling extruders folder and Cura's resource folders found on this computer;
- a snap launcher (/snap/bin/cura-slicer.cura-engine) cannot start inside bubblewrap (snap-confine refuses to run
  with no_new_privs), and the raw program inside the snap needs the snap's own libraries. find_slicer() therefore
  takes the program the snap's meta/snap.yaml names (/snap/<snap>/<revision>/usr/bin/CuraEngine) and
  slicer_environment() gives its library folders (LD_LIBRARY_PATH): it then runs in the task sandbox like any other
  program, network off, and is not limited by the snap's confinement to the non-hidden home folders;
- the engine fills no {setting} placeholder of the start / end G-code (Cura's window does): unresolved_placeholders()
  lists those left in a G-code so that the caller can warn before printing; its header carries placeholder values
  too (;TIME:6666 would be read as a 1 h 51 min estimate whatever the model): drop_cura_header_placeholders();
- the model is centred on the bed (center_object), as PrusaSlicer's command line does.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from engine.core.platform.program_paths import autodetect_enabled, which

BLENDER_NAMES = ("blender",)
SLICER_NAMES = (("prusa", ("prusa-slicer", "PrusaSlicer", "prusaslicer", "superslicer", "SuperSlicer")),
                ("orca", ("orca-slicer", "OrcaSlicer", "orcaslicer")),
                ("slic3r", ("slic3r", "Slic3r")),
                ("cura", ("CuraEngine", "curaengine", "cura-engine", "cura-slicer.cura-engine")))
# Snap launchers live here (an engine started at login may not have it on its PATH); the snaps themselves in SNAP_ROOT
SNAP_BIN = Path("/snap/bin")
SNAP_ROOT = Path("/snap")
# Where Cura keeps its printer and extruder definitions (resources/definitions, resources/extruders), after the
# folders next to the program found
CURA_RESOURCE_DIRS = ("/usr/share/cura/resources", "/usr/local/share/cura/resources",
                      "/snap/cura-slicer/current/usr/share/cura/resources", "/opt/cura/share/cura/resources")
# {machine_depth}, {material_print_temperature, 0}: Cura's start / end G-code placeholders
PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*-?\d+)?\}")
# The header values CuraEngine writes for Cura's window to replace (6666 s, 0 m, the extents at +-2^31 microns)
CURA_HEADER_PLACEHOLDER = re.compile(r"^;(?:TIME:6666|Filament used: 0m|(?:MIN|MAX)[XYZ]:-?2\.14748e\+0?6)\s*$")
# The one key OrcaSlicer's built-in defaults lack to slice at all (see the module text)
ORCA_DEFAULTS_FIX = {"type": "machine", "name": "CarlEgid: Orca defaults + G92 E0", "from": "User",
                     "instantiation": "true", "layer_change_gcode": "G92 E0"}
ORCA_DEFAULTS_NAME = ".carlegid_orca_defaults.json"
INSTALL_BLENDER = "install Blender (blender.org or the system packages) so that the `blender` command is on the PATH"
INSTALL_SLICER = ("install a slicer with a command line: PrusaSlicer (prusa-slicer), OrcaSlicer (orca-slicer), Slic3r "
                  "or CuraEngine (the cura-engine package or the cura-slicer snap, with a printer definition in "
                  "model3d.slicer_config)")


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
        kind = slicer_kind(Path(configured).name)
        return kind, _snap_program(executable) if kind == "cura" else executable
    for kind, names in SLICER_NAMES:
        for name in names:
            found = which(name) or _snap_launcher(name)
            if found:
                return kind, _snap_program(found) if kind == "cura" else found
    return None


def slicer_kind(name: str) -> str:
    """The kind of a slicer program from its file name ("prusa" when the name says nothing)."""
    lowered = name.lower()
    return next((kind for kind, names in SLICER_NAMES if any(n.lower() in lowered for n in names)), "prusa")


def _snap_launcher(name: str) -> str | None:
    """A snap's launcher in /snap/bin when that folder is not on the PATH (automatic detection only)."""
    if not autodetect_enabled():
        return None
    candidate = SNAP_BIN / name
    return str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None


def _snap_program(executable: str) -> str:
    """
    The program a snap launcher (/snap/bin/<snap>.<app>, a link to the snap command) starts, as the snap's
    meta/snap.yaml names it; the executable itself when it is not a snap launcher or that program is not found.
    """
    launcher = Path(executable)
    if launcher.name == "snap":
        return executable
    try:
        # a link to /usr/bin/snap, itself a link to /usr/lib/snapd/snapd on recent systems
        if not launcher.is_symlink() or (Path(os.readlink(launcher)).name != "snap"
                                         and launcher.resolve().name not in ("snap", "snapd")):
            return executable
        import yaml

        snap, _, app = launcher.name.partition(".")
        root = SNAP_ROOT / snap / "current"
        meta = yaml.safe_load((root / "meta" / "snap.yaml").read_text(encoding="utf-8")) or {}
        command = str(((meta.get("apps") or {}).get(app or snap) or {}).get("command") or "").split()
    except Exception:                  # unreadable or malformed snap.yaml, no PyYAML: the launcher as it is
        return executable
    if not command:
        return executable
    # always inside the snap (a command is relative to $SNAP)
    program = (root / command[0].removeprefix("$SNAP/").removeprefix("${SNAP}/").lstrip("/")).resolve()
    return str(program) if program.is_file() and os.access(program, os.X_OK) else executable


def _snap_root(executable: str) -> Path | None:
    """/snap/<name>/<revision> of a program inside a snap, None for any other program."""
    try:
        base = SNAP_ROOT.resolve()
        parts = Path(executable).resolve().relative_to(base).parts
    except (OSError, ValueError):
        return None
    return base / parts[0] / parts[1] if len(parts) > 2 else None


def cura_search_path(executable: str, config: str = "") -> list[Path]:
    """
    The folders CuraEngine searches for inherited definitions and extruder trains: the definition's own folder and its
    sibling extruders folder, the resources next to the program, then Cura's usual resource folders (existing ones,
    resolved, each once).
    """
    roots: list[Path] = []
    if config:
        folder = Path(config).expanduser().parent
        try:
            home = Path.home().resolve()
            broad = home == folder.resolve() or folder.resolve() in home.parents
        except (OSError, RuntimeError):
            broad = True
        # these folders are also bound read-only in the task sandbox: never HOME or a folder above it (a definition
        # saved in HOME would make the whole HOME, which the sandbox hides, readable again)
        if not broad:
            roots += [folder, folder.parent / "extruders"]
    program = Path(executable).resolve()
    for resources in (program.parent.parent / "share" / "cura" / "resources", program.parent / "resources",
                      program.parent / "share" / "cura" / "resources", *map(Path, CURA_RESOURCE_DIRS)):
        roots += [resources / "definitions", resources / "extruders"]
    found: list[Path] = []
    for folder in roots:
        try:
            resolved = folder.resolve()
        except OSError:
            continue
        if resolved.is_dir() and resolved not in found:
            found.append(resolved)
    return found


def slicer_environment(kind: str, executable: str, config: str = "") -> tuple[dict[str, str], list[Path]]:
    """
    (extra environment variables, extra read-only folders) of a slicer run: the library folders of a program inside a
    snap (LD_LIBRARY_PATH) and CuraEngine's definition search path; ({}, []) when none is needed.
    """
    env: dict[str, str] = {}
    folders: list[Path] = []
    snap = _snap_root(executable)
    if snap is not None:
        libraries = [folder for pattern in ("usr/lib/*-linux-gnu*", "usr/lib") for folder in sorted(snap.glob(pattern))
                     if folder.is_dir()]
        if libraries:
            # only the snap's own folders (then the system's): never the host's value, whose empty entries would
            # load libraries from the working folder
            env["LD_LIBRARY_PATH"] = os.pathsep.join(map(str, libraries))
            folders += libraries
    if kind == "cura":
        search = cura_search_path(executable, config)
        if search:
            # a search path the user set on purpose stays, after these
            inherited = [part for part in os.environ.get("CURA_ENGINE_SEARCH_PATH", "").split(os.pathsep) if part]
            env["CURA_ENGINE_SEARCH_PATH"] = os.pathsep.join([*map(str, search), *inherited])
            folders += search
    return env, folders


def unresolved_placeholders(gcode: Path, limit_bytes: int = 64_000_000) -> list[str]:
    """
    The {setting} placeholders left in the commands of a G-code (CuraEngine fills none in the start / end G-code:
    Cura's window does), each once, in order of appearance; comments are ignored.
    """
    found: list[str] = []
    read = 0
    try:
        with gcode.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                read += len(line)
                if read > limit_bytes:
                    break
                code = line.split(";", 1)[0]
                for token in PLACEHOLDER.findall(code) if "{" in code else ():
                    if token not in found:
                        found.append(token)
    except OSError:
        pass
    return found


def drop_cura_header_placeholders(gcode: Path, head_lines: int = 40) -> int:
    """
    CuraEngine alone writes a header of placeholders that Cura's window fills afterwards (;TIME:6666, ;Filament used:
    0m, ;MINX:2.14748e+06...): they are removed, so that no reader (fab_gcode's slicer estimate and cost, a printer's
    display) takes them for real values. The number of lines removed; the file is rewritten only when there are some.
    """
    import shutil
    import tempfile

    try:
        with gcode.open("r", encoding="utf-8", errors="surrogateescape", newline="") as source:
            head = [line for _, line in zip(range(head_lines), source)]
            if not any(CURA_HEADER_PLACEHOLDER.match(line) for line in head):
                return 0
            kept = [line for line in head if not CURA_HEADER_PLACEHOLDER.match(line)]
            descriptor, temporary = tempfile.mkstemp(prefix=".header_", suffix=".gcode", dir=gcode.parent)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", errors="surrogateescape", newline="") as target:
                    target.writelines(kept)
                    shutil.copyfileobj(source, target, 1 << 20)
                shutil.copymode(gcode, temporary)          # mkstemp's 0600 would hide it from the user's group
                os.replace(temporary, gcode)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
    except OSError:
        return 0
    return len(head) - len(kept)


def finish_gcode(kind: str, gcode: Path) -> str:
    """
    After a slicer run (blocking, call it in a thread): CuraEngine's header placeholders removed; the warning about
    the placeholders left in the commands ("" when there is none).
    """
    if kind == "cura":
        drop_cura_header_placeholders(gcode)
    return placeholder_warning(gcode)


def placeholder_warning(gcode: Path) -> str:
    """A warning naming the unfilled placeholders of a G-code, "" when there is none."""
    tokens = unresolved_placeholders(gcode)
    if not tokens:
        return ""
    shown = ", ".join(tokens[:8]) + (" ..." if len(tokens) > 8 else "")
    return (f"Check before printing: the start / end G-code still has placeholders the slicer did not fill ({shown}); "
            "replace them with your printer's values or slice in Cura's window.")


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
        # center_object: the model on the middle of the bed whatever its coordinates in the file (CuraEngine alone
        # puts the file's origin there)
        return [executable, "slice", "-j", config, "-s", "center_object=true", "-l", str(model), "-o", str(output)]
    if kind == "orca":
        # --outputdir: OrcaSlicer names the G-code itself; a profile is a machine / process JSON (--load-settings)
        # or a filament JSON (--load-filaments), told apart by its "type"
        command = [executable, "--slice", "0", "--outputdir", str(output.parent)]
        given = bool(config) and Path(config).is_file()
        filament = given and _orca_profile_type(config) == "filament"
        if not given or filament:
            defaults = output.parent / ORCA_DEFAULTS_NAME
            defaults.write_text(json.dumps(ORCA_DEFAULTS_FIX), encoding="utf-8")
            command += ["--load-settings", str(defaults)]
        if given:
            command += ["--load-filaments" if filament else "--load-settings", config]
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
