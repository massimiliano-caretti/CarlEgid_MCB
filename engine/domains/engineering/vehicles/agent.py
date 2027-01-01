"""
The "vehicles" domain agent: cars and motorcycles, OBD-II diagnosis and upkeep (engine/domains/engineering/vehicles, the tools in
engine/domains/engineering/vehicles/tools.py).

Diagnosis through an ELM327 / STN adapter (USB, Bluetooth, Wi-Fi, BLE): trouble codes read and explained (the generic
SAE J2012 table offline; manufacturer codes only from a table the user declared), freeze frame, live data with charts
and the typical ranges, readiness monitors before the revisione. Only READ requests reach the car; clearing the codes
is the one write, always confirmed by the user and preceded by a saved report. No tuning, no remapping, no coding.
Upkeep: the maintenance plan per vehicle (km / months) and what is due, fuel / energy log and consumption trends (EVs
too), the Italian deadlines (revisione, bollo, insurance) as dates and an .ics calendar, tyre sizes and equivalences,
trip cost, repair quotes against the user's standard labour times. Vehicle dynamics and engine maths reuse the
Mechanics tool mech_compute. The trouble-code explainer (vehicle_dtc) stays in the main loop as a keyword-only tool.
Owner only; offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, PYTHON, Dependency
from engine.domains.engineering.mechanics.tools import MechComputeTool
from engine.domains.engineering.vehicles.tools import AGENT_TOOLS, VehicleDtcTool  # noqa: F401  (main_tools: the .md)

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"

AGENT = load_agent(
    Path(__file__).with_name("vehicles.md"),
    agent_tools=AGENT_TOOLS[1:] + (MechComputeTool,),
    dependencies=(
        Dependency("pyserial", "pyserial", ENGINE, "serial", "USB and Bluetooth (serial) OBD adapters",
                   "BSD-3-Clause", {"any": ENGINE_PIP.format(name="pyserial")},
                   url="https://github.com/pyserial/pyserial"),
        Dependency("bleak", "bleak", ENGINE, "bleak", "Bluetooth LE OBD adapters (Windows, Linux, macOS)", "MIT",
                   {"any": ENGINE_PIP.format(name="bleak")}, url="https://github.com/hbldh/bleak"),
        Dependency("python_obd", "python-OBD", PYTHON, "obd", "OBD scripts in run_python: the full command table, "
                   "asynchronous watchers, other adapters' quirks", "GPL-2.0",
                   {"any": AGENT_PIP.format(name="obd")}, url="https://github.com/brendan-w/python-OBD"),
        Dependency("icalendar", "icalendar", ENGINE, "icalendar", "the deadlines and maintenance calendar (.ics)",
                   "BSD-2-Clause", {"any": ENGINE_PIP.format(name="icalendar")},
                   url="https://github.com/collective/icalendar"),
        # Bluetooth classic adapters: Windows and macOS give a COM / /dev/cu.* port when paired; Linux binds it
        Dependency("rfcomm", "BlueZ rfcomm", PROGRAM, "rfcomm", "binds a paired Bluetooth classic OBD adapter to "
                   "/dev/rfcomm0 (sudo rfcomm bind 0 <MAC>)", "GPL-2.0",
                   {"linux": "sudo apt install bluez   (Fedora: sudo dnf install bluez; Arch: sudo pacman -S "
                             "bluez-utils)"},
                   url="https://www.bluez.org", oses=("linux",)),
    ),
)
