"""
The "Electrical & Energy" domain agent: electrical engineering, power plants, transmission / distribution and home
energy — AC circuits and three-phase systems, power-factor correction, electrical machines, power electronics,
low-voltage installations (IEC 60364 / CEI 64-8: cables, voltage drop, protection, short circuits, earthing,
selectivity), power plants (thermal, combined cycle, cogeneration, hydro, wind, solar, nuclear basics; LCOE, merit
order), grids (per unit, line parameters and models, load flow, faults, frequency control, stability), home
photovoltaics with battery and payback, EV charging, heat pumps, bills, Italian F1 / F2 / F3 bands, meter load
curves and offers, CO2.

Golden rule: the model never computes. Its tools (engine/domains/engineering/electrical/tools.py, logic in engine/domains/engineering/electrical)
compute in CarlEgid's process with numpy, reading every input as a quantity with its unit (the shared unit reader of
the Mechanics agent, with the electrical kinds added); results carry an independent "check", warnings and the
standard used. pandapower, pvlib, PyPSA, oemof, lcapy, python-control, CoolProp, ngspice and OpenModelica run
through run_python when the user installed them (never installed by CarlEgid). Low-voltage boards and
microcontrollers belong to the Practical Electronics agent; thermodynamic cycles in depth, heat exchangers and HVAC
loads to the Mechanics agent; the home's live sensors to the Home Assistant agent. SAFETY: on 230 / 400 V the agent
gives calculations and explanations, never instructions for dangerous do-it-yourself work; in Italy installations
need a qualified installer (DM 37/2008). The Italian band of a time stays in the main loop as energy_band.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.engineering.electrical.tools import AGENT_TOOLS, EnergyBandTool  # noqa: F401  (main_tools: the .md)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


PVGIS = OnlineService("pvgis", "PVGIS (EU JRC)", "photovoltaic production and typical meteorological years of a place "
                      "through elec_pvgis (the coordinates are sent)", consent=False,
                      note="public and free, no account; cite 'PVGIS © European Union' and the radiation database")
TERNA = OnlineService("terna", "Terna (Italian TSO)", "Italian grid data — demand, generation by source, statistics — "
                      "read from terna.it pages with fetch_webpage", consent=False,
                      note="public pages; cite the page and its date")

AGENT = load_agent(
    Path(__file__).with_name("electrical.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("pandapower", "pandapower", PYTHON, "pandapower", "power-system studies: load flow, short "
                   "circuit (IEC 60909), optimal power flow, networks as JSON, MATPOWER / CIM import", "BSD-3-Clause",
                   _pip("pandapower"), url="https://www.pandapower.org"),
        Dependency("pvlib", "pvlib", PYTHON, "pvlib", "photovoltaic modelling: solar position, transposition "
                   "models (Perez), module and inverter databases, shading, PVGIS / TMY readers", "BSD-3-Clause",
                   _pip("pvlib"), url="https://pvlib-python.readthedocs.io"),
        Dependency("pypsa", "PyPSA", PYTHON, "pypsa", "energy-system optimisation: capacity expansion, dispatch "
                   "of generation, storage and networks over many hours", "MIT", _pip("pypsa"),
                   url="https://pypsa.org"),
        Dependency("oemof", "oemof.solph", PYTHON, "oemof.solph", "energy-system models of districts and homes "
                   "(heat, electricity, storage) as linear programmes", "MIT", _pip("oemof.solph"),
                   url="https://oemof.org"),
        Dependency("lcapy", "Lcapy", PYTHON, "lcapy", "symbolic circuit analysis: transfer functions, transients, "
                   "phasors, netlists drawn as schematics", "LGPL-2.1", _pip("lcapy"),
                   url="https://lcapy.readthedocs.io"),
        Dependency("sympy", "SymPy", PYTHON, "sympy", "symbolic algebra behind lcapy and exact derivations",
                   "BSD-3-Clause", _pip("sympy"), url="https://www.sympy.org"),
        Dependency("control", "python-control", PYTHON, "control", "control systems: transfer functions, Bode / "
                   "Nyquist, regulators of converters and drives (shared with Practical Electronics)",
                   "BSD-3-Clause", _pip("control"), url="https://python-control.readthedocs.io"),
        Dependency("coolprop", "CoolProp", PYTHON, "CoolProp", "steam and refrigerant properties: Rankine cycles "
                   "of thermal plants, heat pump cycles (shared with Mechanics)", "MIT", _pip("CoolProp"),
                   url="http://www.coolprop.org"),
        Dependency("scipy", "SciPy", PYTHON, "scipy", "optimisation, ODEs (dynamics of machines and grids) in "
                   "scripts", "BSD-3-Clause", _pip("scipy"), url="https://scipy.org"),
        Dependency("ngspice", "ngspice", PROGRAM, "ngspice", "SPICE simulation of power-electronics circuits "
                   "(shared with Practical Electronics)", "BSD-3-Clause",
                   {"linux": "sudo apt install ngspice", "macos": "brew install ngspice",
                    "windows": "download the Windows zip from https://ngspice.sourceforge.io/download.html, unpack "
                               "it and add its bin folder to PATH"},
                   url="https://ngspice.sourceforge.io"),
        Dependency("openmodelica", "OpenModelica (omc)", PROGRAM, "omc", "multi-physics models in Modelica (.mo): "
                   "machines, grids, thermal systems", "OSMC-PL 1.8 / AGPL-3.0",
                   {"linux": "add the apt repository of https://openmodelica.org/download/download-linux/ then "
                             "sudo apt install openmodelica",
                    "windows": "run the installer from https://openmodelica.org/download/download-windows/",
                    "macos": "no native build: run the official Docker image (openmodelica/openmodelica) as "
                             "described at https://openmodelica.org/download/download-mac/"},
                   url="https://openmodelica.org"),
        Dependency("qelectrotech", "QElectroTech", PROGRAM, "qelectrotech|QElectroTech", "drawing panel and "
                   "wiring schematics (.qet; CarlEgid reads the projects itself)", "GPL-2.0",
                   {"linux": "sudo apt install qelectrotech",
                    "windows": "download the installer from https://qelectrotech.org/download.php",
                    "macos": "download the .dmg from https://qelectrotech.org/download.php"},
                   url="https://qelectrotech.org"),
    ),
    online=(PVGIS, TERNA),
)
