"""
The "Aeronautics" domain agent: aircraft, helicopters and drones — aerodynamics (airfoils, wings, panel and vortex
methods, standard atmosphere), conceptual aircraft design (constraint diagram, weights, tails, centre of gravity),
flight mechanics (performance, stability and control, handling qualities), propulsion (propellers, piston, turbojet /
turbofan cycles, electric), structures (loads, V-n diagram, the wing as a beam), helicopter rotors, drone design and
PX4 / ArduPilot flight logs, flight simulation (JSBSim, FlightGear), flight planning and aviation weather (METAR /
TAF, airspace, glider tracks), EASA / ENAC drone and pilot rules with sources, wind-tunnel data, history and a
learning mode. It works next to the Astronautics agent (space vehicles; together they cover aerospace) and reuses the
Mechanics (units, beams, Brayton cycle), Physics (fits and compatibility tests) and Geography (geodesics, standard
troposphere, maps, KML) engines instead of duplicating them.

Golden rule: performance, loads and stability are computed by programs, never by the model. The tools
(engine/domains/engineering/aeronautics/tools/, logic in engine/domains/engineering/aeronautics) compute in CarlEgid's process with numpy; XFOIL,
AVL and JSBSim run through aero_run when the user installed them (sandboxed, network off, never installed by
CarlEgid); AeroSandbox, OpenVSP, SU2, RCAIDE, pyCycle, pyulog, pymavlink and python-control through run_python.
Results are for study and design, never for real flight decisions. Firm refusal to weaponise drones or design weapon
systems. METAR / TAF decoding stays available in the main loop (aero_metar, keyword-only).
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.engineering.aeronautics.tools import AGENT_TOOLS, AeroMetarTool  # noqa: F401  (main_tools: the .md)
from engine.domains.humanities.geography.tools import GeoWebMapTool

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


AVIATION_WEATHER = OnlineService(
    "aviation_weather", "NOAA Aviation Weather Center (METAR / TAF)",
    "the latest METAR and TAF reports of the ICAO stations asked for", consent=False,
    note="public, anonymous (US government data, aviationweather.gov): only the station codes are sent")

AGENT = load_agent(
    Path(__file__).with_name("aeronautics.md"),
    agent_tools=(*AGENT_TOOLS, GeoWebMapTool),
    dependencies=(
        # programs run by aero_run (sandboxed, network off)
        Dependency("xfoil", "XFOIL", PROGRAM, "xfoil|xfoil.exe", "viscous airfoil polars (lift, drag, moment, "
                   "transition, stall)", "GPL-2.0",
                   {"linux": "sudo apt install xfoil",
                    "windows": "download XFOIL6.99.zip from https://web.mit.edu/drela/Public/web/xfoil/, unpack it "
                               "and add the folder of xfoil.exe to PATH",
                    "macos": "conda install -c conda-forge xfoil (or build it from the MIT source)"},
                   url="https://web.mit.edu/drela/Public/web/xfoil/"),
        Dependency("avl", "AVL (Athena Vortex Lattice)", PROGRAM, "avl|avl3.40|avl3.35|avl.exe",
                   "vortex-lattice aerodynamics and stability derivatives of a whole aircraft, neutral point",
                   "GPL-2.0",
                   {"linux": "download the Linux executable from https://web.mit.edu/drela/Public/web/avl/, make it "
                             "executable and put it on PATH as avl",
                    "windows": "download avl3.40.exe (or the latest) from https://web.mit.edu/drela/Public/web/avl/ "
                               "and add its folder to PATH",
                    "macos": "build it from the source on https://web.mit.edu/drela/Public/web/avl/ (needs gfortran: "
                             "brew install gcc)"},
                   url="https://web.mit.edu/drela/Public/web/avl/"),
        Dependency("jsbsim", "JSBSim (flight dynamics)", PROGRAM, "JSBSim|jsbsim|JSBSim.exe",
                   "6-degree-of-freedom flight simulation of the user's aircraft from XML scripts", "LGPL-2.1",
                   {"linux": AGENT_ENV + "pip install jsbsim (adds the JSBSim command), or the .deb from "
                                         "https://github.com/JSBSim-Team/jsbsim/releases",
                    "windows": "the JSBSim installer from https://github.com/JSBSim-Team/jsbsim/releases (or pip "
                               "install jsbsim)",
                    "macos": AGENT_ENV + "pip install jsbsim"},
                   url="https://jsbsim.sourceforge.net"),
        Dependency("flightgear", "FlightGear", PROGRAM, "fgfs|fgfs.exe", "optional: watch a JSBSim aircraft fly in "
                   "a 3D flight simulator", "GPL-2.0",
                   {"linux": "sudo apt install flightgear",
                    "windows": "the installer from https://www.flightgear.org/download/",
                    "macos": "the .dmg from https://www.flightgear.org/download/"},
                   url="https://www.flightgear.org"),
        Dependency("openvsp", "OpenVSP", PROGRAM, "vspscript|vspscript.exe|vsp", "3D aircraft geometry (.vsp3), "
                   "wetted areas, VSPAERO; its Python API in run_python", "NOSA-1.3",
                   {"linux": "the Ubuntu .deb from https://openvsp.org/download.php",
                    "windows": "the Windows zip / installer from https://openvsp.org/download.php",
                    "macos": "the macOS package from https://openvsp.org/download.php"},
                   url="https://openvsp.org"),
        Dependency("su2", "SU2 (CFD)", PROGRAM, "SU2_CFD|SU2_CFD.exe", "computational fluid dynamics for complex "
                   "cases (.cfg + .su2 / CGNS meshes)", "LGPL-2.1",
                   {"linux": "conda install -c conda-forge su2 (or the binaries from https://su2code.github.io)",
                    "windows": "the Windows binaries from https://su2code.github.io/download.html",
                    "macos": "conda install -c conda-forge su2"},
                   url="https://su2code.github.io"),
        # libraries of the agent's Python (run_python)
        Dependency("aerosandbox", "AeroSandbox (with NeuralFoil)", PYTHON, "aerosandbox", "aircraft design "
                   "optimisation, fast airfoil polars (NeuralFoil), vortex lattice, a second opinion on the tools",
                   "MIT", _pip("aerosandbox"), url="https://github.com/peterdsharpe/AeroSandbox"),
        Dependency("jsbsim_python", "JSBSim Python module", PYTHON, "jsbsim", "drive JSBSim simulations from "
                   "scripts (trim, step inputs, logs)", "LGPL-2.1", _pip("jsbsim"),
                   url="https://github.com/JSBSim-Team/jsbsim"),
        Dependency("rcaide", "RCAIDE (successor of SUAVE)", PYTHON, "RCAIDE", "conceptual design and mission "
                   "analysis of conventional and electric aircraft", "MIT", _pip("RCAIDE"),
                   url="https://github.com/leadsgroup/RCAIDE_LEADS"),
        Dependency("pycycle", "NASA pyCycle (with OpenMDAO)", PYTHON, "pycycle", "detailed thermodynamic cycles of "
                   "turbojets / turbofans with real-gas properties", "Apache-2.0", _pip("om-pycycle"),
                   url="https://github.com/OpenMDAO/pyCycle"),
        Dependency("coolprop", "CoolProp", PYTHON, "CoolProp", "air and fuel properties beyond the ideal gas",
                   "MIT", _pip("CoolProp"), url="http://www.coolprop.org"),
        Dependency("control", "python-control", PYTHON, "control", "transfer functions, root locus, Bode, "
                   "autopilot and PID design", "BSD-3-Clause", _pip("control"),
                   url="https://python-control.readthedocs.io"),
        Dependency("pyulog", "pyulog", PYTHON, "pyulog", "second reader of PX4 .ulg logs (ulog2csv, messages)",
                   "BSD-3-Clause", _pip("pyulog"), url="https://github.com/PX4/pyulog"),
        Dependency("pymavlink", "pymavlink", PYTHON, "pymavlink", "MAVLink .tlog telemetry logs and ArduPilot "
                   ".bin logs (mavutil)", "LGPL-3.0", _pip("pymavlink"),
                   url="https://github.com/ArduPilot/pymavlink"),
        Dependency("scipy", "SciPy", PYTHON, "scipy", "ODE integration and optimisation in scripts (trajectories, "
                   "trim)", "BSD-3-Clause", _pip("scipy"), url="https://scipy.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "publication charts in scripts (the agent's "
                   "own charts need nothing)", "PSF-based (Matplotlib licence)", _pip("matplotlib"),
                   url="https://matplotlib.org"),
    ),
    online=(AVIATION_WEATHER,),
)
