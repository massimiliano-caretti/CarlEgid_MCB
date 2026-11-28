"""
The "Naval Architecture" domain agent: designing and building boats and ships, from kayaks to ships — hull forms and
lines plans, offsets, hydrostatics, intact and damage stability, resistance and power, propellers, seakeeping,
sailing yachts, scantlings, composites, plate development and nesting for CNC, onboard systems, regulations, surveys,
sea trials, restoration, electric boats, model ships.

Golden rule: the model never computes. Its tools (engine/domains/engineering/naval/tools/, logic in engine/domains/engineering/naval) compute in
CarlEgid's process with numpy, reading every input as a quantity with its unit, each method checked against a case
with a known answer (Wigley and box hulls in closed form, the worked example of Holtrop & Mennen). FreeCAD's Ship
workbench, Capytaine (seakeeping), rhino3dm, Octave + OpenProp (propellers), DELFTship Free (Windows), Deepnest and
OpenFOAM run when the user installed them (never installed by CarlEgid). The Mechanics agent's calculator
(mech_compute: sections, welds, materials, pipes) is reused here, not duplicated; FEM, CNC programs, weather and
electrical systems stay with the Mechanics, Digital Fabrication, Geography and Electrical agents.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency
from engine.domains.engineering.mechanics.tools import MechComputeTool
from engine.domains.engineering.naval.tools import AGENT_TOOLS, NavalHullSpeedTool  # noqa: F401  (main_tools: the .md)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


def _conda(package: str, channel: str = "conda-forge") -> dict:
    return {"any": AGENT_ENV + f"conda install -c {channel} {package}"}


AGENT = load_agent(
    Path(__file__).with_name("naval.md"),
    agent_tools=AGENT_TOOLS + (MechComputeTool,),
    dependencies=(
        Dependency("freecad", "FreeCAD with the Ship workbench", PROGRAM, "freecadcmd|FreeCADCmd|freecad",
                   "hull surfaces, .FCStd models, hydrostatics and GZ of the Ship workbench (Addon Manager: Ship), "
                   "STEP / IGES exchange", "LGPL-2.0+",
                   {"linux": "sudo apt install freecad (or the AppImage / flatpak from freecad.org), then Tools > "
                             "Addon manager > Ship",
                    "windows": "winget install FreeCAD.FreeCAD, then Tools > Addon manager > Ship",
                    "macos": "brew install --cask freecad, then Tools > Addon manager > Ship"},
                   url="https://www.freecad.org"),
        Dependency("delftship", "DELFTship Free", PROGRAM, "DELFTship|DELFTship.exe|DELFTshipFree.exe",
                   "hull modelling, fairing, hydrostatics on Windows (the best free hull modeller there; .fbm "
                   "FREE!ship files)", "freeware (proprietary, free edition)",
                   {"windows": "download DELFTship Free from https://www.delftship.net (installer)"},
                   url="https://www.delftship.net", oses=("windows",)),
        Dependency("capytaine", "Capytaine", PYTHON, "capytaine", "seakeeping by the boundary element method: "
                   "added mass, damping, wave forces, RAOs of roll, pitch and heave", "GPL-3.0",
                   _conda("capytaine"), url="https://capytaine.org"),
        Dependency("rhino3dm", "rhino3dm", PYTHON, "rhino3dm", "reading / writing Rhino .3dm hull surfaces and "
                   "curves", "MIT", _pip("rhino3dm"), url="https://github.com/mcneel/rhino3dm"),
        Dependency("octave", "GNU Octave", PROGRAM, "octave-cli|octave", "runs OpenProp (propeller design and "
                   "analysis)", "GPL-3.0+",
                   {"linux": "sudo apt install octave", "windows": "winget install GNU.Octave",
                    "macos": "brew install octave"}, url="https://octave.org"),
        Dependency("openprop", "OpenProp", PROGRAM, "OpenProp|openprop", "propeller and turbine design by "
                   "lifting-line theory (MATLAB / Octave code: point agent.extra_program_dirs or PATH at its "
                   "folder)", "GPL-2.0 (see the project page)",
                   {"any": "download OpenProp from https://openprop.engineering.dartmouth.edu and unpack it; it "
                           "runs in GNU Octave"}, url="https://openprop.engineering.dartmouth.edu"),
        Dependency("deepnest", "Deepnest", PROGRAM, "deepnest|Deepnest|deepnest.exe", "true-shape nesting of "
                   "developed plates and panels on sheets (better use of material than CarlEgid's shelf nesting)",
                   "MIT (verify on the project page)",
                   {"linux": "download the AppImage from https://github.com/deepnest-next/deepnest/releases",
                    "windows": "download the installer from https://github.com/deepnest-next/deepnest/releases",
                    "macos": "download the .dmg from https://github.com/deepnest-next/deepnest/releases"},
                   url="https://github.com/deepnest-next/deepnest"),
        Dependency("openfoam", "OpenFOAM", PROGRAM, "interFoam|simpleFoam", "CFD of hulls and appendages "
                   "(optional, heavy): free-surface resistance, flows around keels and rudders", "GPL-3.0",
                   {"linux": "sudo apt install openfoam (or the openfoam.org / openfoam.com packages)",
                    "windows": "inside WSL: wsl --install, then sudo apt install openfoam in Ubuntu",
                    "macos": "the OpenFOAM Docker image (docker pull opencfd/openfoam-default) or a source build"},
                   url="https://openfoam.org"),
        Dependency("canboat", "canboat", PROGRAM, "analyzer|canboat-analyzer", "decoding NMEA 2000 (CAN) logs "
                   "into readable messages before the sea-trial analysis", "Apache-2.0",
                   {"linux": "build from https://github.com/canboat/canboat (make; sudo make install)",
                    "macos": "build from https://github.com/canboat/canboat (make)",
                    "windows": "build in WSL or MSYS2 from https://github.com/canboat/canboat"},
                   url="https://github.com/canboat/canboat"),
        Dependency("blender", "Blender", PROGRAM, "blender", "3D renderings of the design (with the Graphic "
                   "Design agent)", "GPL-2.0+",
                   {"linux": "sudo snap install blender --classic", "windows": "winget install BlenderFoundation.Blender",
                    "macos": "brew install --cask blender"}, url="https://www.blender.org"),
        Dependency("scipy", "SciPy", PYTHON, "scipy", "optimisation of hull parameters, ODE motion simulations in "
                   "scripts", "BSD-3-Clause", _pip("scipy"), url="https://scipy.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "publication charts in scripts (the agent's "
                   "own charts need nothing)", "PSF-based (Matplotlib licence)", _pip("matplotlib"),
                   url="https://matplotlib.org"),
        Dependency("ezdxf", "ezdxf", PYTHON, "ezdxf", "reading lines-plan DXF files in scripts (splines, "
                   "layers) beyond inspect_file", "MIT", _pip("ezdxf"), url="https://ezdxf.mozman.at"),
        Dependency("trimesh", "trimesh", PYTHON, "trimesh", "volume, wetted area and sections of STL hull meshes "
                   "in scripts", "MIT", _pip("trimesh"), url="https://trimesh.org"),
    ),
)
