"""
The "fabrication" domain agent (Digital Fabrication): 3D printing with filament (FDM) and resin (MSLA / SLA) and CNC
machining (milling, routing, simple laser work), for any make of printer / CNC: the user declares each machine once
(fab_workshop set_machine) and the tools take its sizes, controller and limits from there.

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the field (stampa 3D, filamento, ugello,
stringing, fresatrice CNC, feeds and speeds, Klipper, OctoPrint, GRBL...), its file formats (.gcode, .3mf, .stl,
.ctb, .ufp, printer.cfg, Configuration.h...) or "@fabrication". Golden rule: times, costs, tolerances, feeds and
speeds, calibrations and toolpaths are computed by engine/domains/engineering/fabrication (or by the free programs the user installed),
never by the model. The 3D-model tools stay shared with the Mechanics agent (create_3d_model, inspect_file keep
working in the main loop exactly as before); the print checks of engine/formats/mesh3d are this agent's fab_model check.
A real machine is started, paused or stopped only by fab_machine_control, confirmed by the user call by call.
One simple computation stays in the main loop as a keyword-only tool (fab_compute: feeds and speeds, e-steps...).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.engineering.fabrication.machines import LAN_SERVICE, REMOTE_SERVICE
from engine.domains.engineering.fabrication.tools import AGENT_TOOLS, FabComputeTool  # noqa: F401  (main_tools: the .md)

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"
EXTRA_DIRS = " (then add its folder to tools.extra_program_dirs if the command is not on the PATH)"

MODEL_SITES = OnlineService(
    "model_sites", "Printables / Thingiverse / MakerWorld", "search printable models and read their licence",
    consent=False, note="public pages read with web_search / fetch_webpage; every model is given with its licence")

AGENT = load_agent(
    Path(__file__).with_name("fabrication.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("httpx", "httpx", ENGINE, "httpx", "printers on the network: OctoPrint, Moonraker, PrusaLink",
                   "BSD-3-Clause", {"any": ENGINE_PIP.format(name="httpx")}, url="https://www.python-httpx.org",
                   optional=False),
        Dependency("prusaslicer", "PrusaSlicer", PROGRAM, "prusa-slicer|PrusaSlicer|prusaslicer",
                   "slicing STL / 3MF / STEP into G-code with the user's profiles (also SLA for Prusa resin printers)",
                   "AGPL-3.0",
                   {"linux": "download the AppImage from https://github.com/prusa3d/PrusaSlicer/releases into "
                             "~/.local/opt and link it as prusa-slicer" + EXTRA_DIRS,
                    "windows": "winget install Prusa3D.PrusaSlicer" + EXTRA_DIRS,
                    "macos": "brew install --cask prusaslicer" + EXTRA_DIRS},
                   url="https://www.prusa3d.com/prusaslicer/"),
        Dependency("orcaslicer", "OrcaSlicer", PROGRAM, "orca-slicer|OrcaSlicer|orcaslicer",
                   "slicing with Bambu / Voron / many printer profiles", "AGPL-3.0",
                   {"linux": "download the AppImage from https://github.com/SoftFever/OrcaSlicer/releases into "
                             "~/.local/opt and link it as orca-slicer" + EXTRA_DIRS,
                    "windows": "winget install SoftFever.OrcaSlicer" + EXTRA_DIRS,
                    "macos": "brew install --cask orcaslicer" + EXTRA_DIRS},
                   url="https://github.com/SoftFever/OrcaSlicer"),
        Dependency("curaengine", "CuraEngine (Ultimaker Cura)", PROGRAM,
                   "CuraEngine|curaengine|cura-engine|cura-slicer.cura-engine",
                   "slicing with Cura printer definitions (.def.json in model3d.slicer_config)", "AGPL-3.0",
                   {"linux": "sudo apt install cura-engine (or the Cura snap: sudo snap install cura-slicer)",
                    "windows": "winget install Ultimaker.Cura (CuraEngine.exe is in its folder: set model3d.slicer)",
                    "macos": "brew install --cask ultimaker-cura (CuraEngine is inside the app: set model3d.slicer)"},
                   url="https://ultimaker.com/software/ultimaker-cura/"),
        Dependency("uvtools", "UVtools", PROGRAM, "UVtoolsCmd|uvtoolscmd",
                   "resin files (.ctb / .goo / .photon / .pwmx / .sl1): properties, layers, issues", "AGPL-3.0",
                   {"linux": "download the AppImage from https://github.com/sn4k3/UVtools/releases (its UVtoolsCmd "
                             "inside)" + EXTRA_DIRS,
                    "windows": "download the MSI from https://github.com/sn4k3/UVtools/releases" + EXTRA_DIRS,
                    "macos": "brew install --cask uvtools" + EXTRA_DIRS},
                   url="https://github.com/sn4k3/UVtools"),
        Dependency("trimesh", "trimesh", ENGINE, "trimesh", "mesh repair (holes, normals, duplicates) and splitting "
                   "a model larger than the bed", "MIT", {"any": ENGINE_PIP.format(name="trimesh")},
                   url="https://trimesh.org"),
        Dependency("pymeshfix", "pymeshfix (MeshFix)", ENGINE, "pymeshfix", "repair of badly broken meshes (after "
                   "trimesh)", "MIT (wrapper) / GPL-3.0 (MeshFix)", {"any": ENGINE_PIP.format(name="pymeshfix")},
                   url="https://github.com/pyvista/pymeshfix"),
        Dependency("shapely", "Shapely", ENGINE, "shapely", "exact tool-radius offsets for CAM: any outline, pockets "
                   "with islands (a checked built-in offsetter is used without it)", "BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="shapely")}, url="https://shapely.readthedocs.io"),
        Dependency("freecad", "FreeCAD (CAM workbench)", PROGRAM, "freecadcmd|FreeCADCmd|freecad",
                   "3D CAM (roughing / finishing / adaptive from STEP / STL) and parametric parts, shared with the "
                   "Mechanics agent", "LGPL-2.0+",
                   {"linux": "sudo apt install freecad (or the AppImage of freecad.org)",
                    "windows": "winget install FreeCAD.FreeCAD", "macos": "brew install --cask freecad"},
                   url="https://www.freecad.org"),
        Dependency("openscad", "OpenSCAD", PROGRAM, "openscad", "parametric parts for printing from .scad scripts "
                   "(STL export)", "GPL-2.0",
                   {"linux": "sudo apt install openscad", "windows": "winget install OpenSCAD.OpenSCAD",
                    "macos": "brew install --cask openscad"}, url="https://openscad.org"),
        Dependency("cadquery", "CadQuery", PYTHON, "cadquery", "parametric parts in run_python scripts (STEP / STL), "
                   "shared with the Mechanics agent", "Apache-2.0", {"any": AGENT_PIP.format(name="cadquery")},
                   url="https://cadquery.readthedocs.io"),
        Dependency("camotics", "CAMotics", PROGRAM, "camotics", "3D simulation of a CNC toolpath on the stock "
                   "(material removal) before cutting", "GPL-2.0+",
                   {"linux": "download the .deb from https://camotics.org/download.html and install it with "
                             "sudo apt install ./camotics_*.deb",
                    "windows": "download the installer from https://camotics.org/download.html",
                    "macos": "download the .pkg from https://camotics.org/download.html"},
                   url="https://camotics.org"),
        Dependency("ugs", "Universal G-code Sender", PROGRAM, "ugsplatform|ugs",
                   "the operator's G-code sender for GRBL / FluidNC machines (jobs are run from it, at the machine)",
                   "GPL-3.0",
                   {"linux": "download the Linux zip from https://winder.github.io/ugs_website/download/",
                    "windows": "download the Windows zip from https://winder.github.io/ugs_website/download/",
                    "macos": "download the macOS app from https://winder.github.io/ugs_website/download/"},
                   url="https://winder.github.io/ugs_website/"),
    ),
    online=(LAN_SERVICE, REMOTE_SERVICE, MODEL_SITES),
)
