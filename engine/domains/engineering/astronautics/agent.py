"""
The "Astronautics" domain agent: orbital mechanics, launchers, and the DESIGN of satellites, spacecraft and space
stations — systems engineering budgets with margins, CubeSats, subsystems (power, thermal, attitude control,
propulsion, communications), crewed vehicles and habitats (life support, artificial gravity, re-entry),
interplanetary missions (transfers, launch windows, porkchop plots, gravity assists), launchers (rocket equation,
staging, nozzles, ascent) and amateur rocketry (stability, flight, recovery), with the field's file formats (TLE /
OMM, CCSDS OEM / OPM, RASP .eng, OpenRocket, GMAT, CZML / KML, Capella / SysML).

Golden rule: orbits, Δv, budgets and times are computed by the tools (engine/domains/engineering/astronautics/tools/, logic in
engine/domains/engineering/astronautics, in CarlEgid's process, offline), never by the model; assumptions and margins stated. Reused,
not duplicated: satellite passes over a place come from the Astronomy agent's astro_satellite_passes, structures /
materials / thermodynamics / reliability from the Mechanics agent's mech_compute (both offered in this agent's
runs); CAD and FEM through the Mechanics libraries in run_python; aircraft and the ISA atmosphere belong to the
Aeronautics agent, robot autonomy to the Robotics agent. Heavy simulators (NASA GMAT, Basilisk, Orekit, RocketPy,
OpenMDAO, Eclipse Capella) are used only when the user installed them; CarlEgid never installs anything.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.engineering.astronautics.tools import AGENT_TOOLS
from engine.domains.science.astronomy.tools import AstroSatellitePassesTool
from engine.domains.engineering.mechanics.tools import MechComputeTool

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "

CELESTRAK = OnlineService("celestrak", "CelesTrak (satellite orbital elements)",
                          "current element sets (TLE) of satellites and constellations", consent=False,
                          note="public, anonymous; nothing about the user is sent")
LAUNCH_LIBRARY = OnlineService("launch_library", "Launch Library 2 (The Space Devs)",
                               "upcoming launches: dates, vehicles, providers, pads, missions", consent=False,
                               note="public, anonymous; the free tier allows about 15 requests per hour")


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


def _download(url: str, what: str) -> dict:
    return {"linux": f"download {what} for Linux from {url} and unpack it",
            "windows": f"download {what} for Windows from {url} and run the installer",
            "macos": f"download {what} for macOS from {url}"}


AGENT = load_agent(
    Path(__file__).with_name("astronautics.md"),
    agent_tools=AGENT_TOOLS + (AstroSatellitePassesTool, MechComputeTool),
    dependencies=(
        Dependency("sgp4", "sgp4", PYTHON, "sgp4", "SGP4 propagation of TLEs in run_python (precise ground tracks, "
                   "conjunction screening)", "MIT", _pip("sgp4"), url="https://pypi.org/project/sgp4/"),
        Dependency("skyfield", "Skyfield", PYTHON, "skyfield", "satellite and planet positions in run_python "
                   "(shared with the Astronomy agent)", "MIT", _pip("skyfield"), url="https://rhodesmill.org/skyfield/"),
        Dependency("scipy", "SciPy", PYTHON, "scipy", "ODE integration and optimisation in run_python (trajectory "
                   "and design studies)", "BSD-3-Clause", _pip("scipy"), url="https://scipy.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "3D orbit views and animations in run_python "
                   "(space_plot needs nothing)", "PSF-based (Matplotlib licence)", _pip("matplotlib"),
                   url="https://matplotlib.org"),
        Dependency("spiceypy", "SpiceyPy (NASA NAIF SPICE)", PYTHON, "spiceypy", "precise ephemerides from SPICE "
                   "kernels (.bsp / .tls / .tpc) of planets and missions", "MIT (SPICE toolkit: public domain, NASA)",
                   _pip("spiceypy"), url="https://spiceypy.readthedocs.io"),
        Dependency("orekit", "Orekit (Python wrapper, orekit-jpype)", PYTHON, "orekit_jpype", "high-fidelity "
                   "propagation (numerical, gravity fields, drag, SRP), station-keeping, events; needs Java and the "
                   "orekit-data files", "Apache-2.0", _pip("orekit-jpype"), url="https://www.orekit.org"),
        Dependency("rocketcea", "RocketCEA (NASA CEA)", PYTHON, "rocketcea", "propellant thermochemistry: chamber "
                   "temperature, Isp, c*, mixture ratio of real propellant pairs", "GPL-3.0",
                   {"linux": AGENT_ENV + "pip install rocketcea (needs gfortran: sudo apt install gfortran)",
                    "windows": AGENT_ENV + "pip install rocketcea (prebuilt wheels)",
                    "macos": AGENT_ENV + "pip install rocketcea (needs gfortran: brew install gcc)"},
                   url="https://rocketcea.readthedocs.io"),
        Dependency("basilisk", "Basilisk (AVS Lab)", PYTHON, "Basilisk", "spacecraft simulation: attitude "
                   "dynamics and control, reaction wheels, flight software in the loop", "ISC",
                   _pip("bsk"), url="https://hanspeterschaub.info/basilisk/"),
        Dependency("rocketpy", "RocketPy", PYTHON, "rocketpy", "6-DOF amateur rocket flights with wind, "
                   "parachutes and Monte Carlo dispersion", "MIT", _pip("rocketpy"), url="https://rocketpy.org"),
        Dependency("openmdao", "OpenMDAO (NASA)", PYTHON, "openmdao", "multidisciplinary design optimisation of "
                   "the spacecraft / mission (budgets coupled to orbits)", "Apache-2.0", _pip("openmdao"),
                   url="https://openmdao.org"),
        Dependency("capellambse", "py-capellambse", PYTHON, "capellambse", "reading / editing Eclipse Capella "
                   "models in run_python (space_read gives a summary without it)", "Apache-2.0",
                   _pip("capellambse"), url="https://github.com/DSD-DBS/py-capellambse"),
        Dependency("cadquery", "CadQuery", PYTHON, "cadquery", "3D models of buses, modules and structures (STEP / "
                   "STL), shared with the Mechanics agent", "Apache-2.0", _pip("cadquery"),
                   url="https://cadquery.readthedocs.io"),
        Dependency("gmat", "NASA GMAT (GmatConsole)", PROGRAM, "GmatConsole|GmatConsole.exe|gmatconsole",
                   "full mission scenarios run from scripts with no window (space_gmat)", "Apache-2.0",
                   _download("https://sourceforge.net/projects/gmat/files/", "GMAT"),
                   url="https://software.nasa.gov/software/GSC-17177-1"),
        Dependency("openrocket", "OpenRocket", PROGRAM, "openrocket|OpenRocket|OpenRocket.exe", "designing and "
                   "simulating amateur rockets (.ork files; space_read reads them without it)", "GPL-3.0",
                   {"linux": "download the Linux installer / AppImage from https://openrocket.info/downloads.html",
                    "windows": "download the Windows installer from https://openrocket.info/downloads.html",
                    "macos": "brew install --cask openrocket"}, url="https://openrocket.info"),
        Dependency("capella", "Eclipse Capella", PROGRAM, "capella|capella.exe", "model-based systems engineering "
                   "(Arcadia / SysML-like models, .capella / .aird)", "EPL-2.0",
                   _download("https://mbse-capella.org/download.html", "Capella"), url="https://mbse-capella.org"),
        Dependency("freecad", "FreeCAD (headless)", PROGRAM, "freecadcmd|FreeCADCmd", "opening / converting .FCStd "
                   "and STEP models of the vehicle, FEM workbench (shared with Mechanics)", "LGPL-2.0+",
                   {"linux": "sudo apt install freecad (or the AppImage / flatpak from freecad.org)",
                    "windows": "winget install FreeCAD.FreeCAD", "macos": "brew install --cask freecad"},
                   url="https://www.freecad.org"),
    ),
    online=(CELESTRAK, LAUNCH_LIBRARY),
)
