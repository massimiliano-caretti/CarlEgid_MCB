"""
The "garmin" domain agent: all the data of the user's Garmin watch, also in real time (engine/domains/everyday/garmin, the tools in
engine/domains/everyday/garmin/tools/).

Three channels, each declared: Garmin Connect ONLINE (consent first, the unofficial garminconnect library when
installed), the watch over USB OFFLINE (FIT files read by CarlEgid's own parser), live heart rate OFFLINE (Bluetooth
LE with bleak, ANT+ with openant), plus the Gadgetbridge database and the Garmin Connect export. Owner only; health
data never go to online models (the tools mark the chat as holding health data). FIT / TCX reading stays shared with
the Geography features: inspect_file / convert_geo_file / create_geo_file keep working in the main loop as before.
The simple daily read (garmin_daily) stays in the main loop as a keyword-only tool.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, Dependency, OnlineService
from engine.domains.everyday.garmin.tools import (GarminAlertsTool, GarminConnectSyncTool, GarminCorrelateTool,
                                       GarminDailyTool, GarminExportTool, GarminHealthTool, GarminImportTool,  # noqa: F401  (main_tools: the .md)
                                       GarminLiveTool, GarminSendWorkoutTool, GarminTrainingTool, GarminWorkoutTool)

CONNECT = OnlineService(
    "garmin_connect", "Garmin Connect (your Garmin account, online)",
    "health and activity history of your account, and workouts sent to the watch",
    consent=True,
    note="Unofficial library (garminconnect): it may stop working when Garmin changes its service; the official API "
         "is for companies only. Your login stays on this computer (secrets folder).")

PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"

AGENT = load_agent(
    Path(__file__).with_name("garmin.md"),
    agent_tools=(GarminImportTool, GarminConnectSyncTool, GarminHealthTool, GarminTrainingTool, GarminCorrelateTool,
                 GarminAlertsTool, GarminExportTool, GarminWorkoutTool, GarminSendWorkoutTool, GarminLiveTool),
    dependencies=(
        Dependency("garminconnect", "garminconnect (Python)", ENGINE, "garminconnect",
                   "Garmin Connect online: history and workout upload (unofficial)", "MIT",
                   {"any": PIP.format(name="garminconnect")}, url="https://github.com/cyberjunky/python-garminconnect"),
        Dependency("bleak", "Bleak (Python)", ENGINE, "bleak", "live heart rate over Bluetooth LE", "MIT",
                   {"linux": PIP.format(name="bleak") + " — uses BlueZ (sudo apt install bluez)",
                    "windows": PIP.format(name="bleak"), "macos": PIP.format(name="bleak")},
                   url="https://github.com/hbldh/bleak"),
        Dependency("openant", "openant (Python)", ENGINE, "openant", "live heart rate over ANT+ with a USB stick",
                   "MIT",
                   {"linux": PIP.format(name="openant") + " — then sudo apt install libusb-1.0-0 and the udev rule "
                                                         "of openant for the stick",
                    "windows": PIP.format(name="openant") + " — then the WinUSB driver for the stick with Zadig "
                                                           "(https://zadig.akeo.ie)",
                    "macos": "brew install libusb && " + PIP.format(name="openant")},
                   url="https://github.com/Tigge/openant"),
        Dependency("mtp_linux", "MTP mount (GVFS gio, or jmtpfs)", PROGRAM, "gio|jmtpfs|simple-mtpfs",
                   "opens MTP watches (most recent models) as a folder", "LGPL-2.0+ / GPL-3.0",
                   {"linux": "sudo apt install gvfs-backends   (or: sudo apt install jmtpfs)"}, oses=("linux",)),
        Dependency("openmtp", "OpenMTP", PATH, "/Applications/OpenMTP.app", "copies files from MTP watches on macOS",
                   "MIT", {"macos": "brew install --cask openmtp"}, url="https://openmtp.ganeshrvel.com",
                   oses=("macos",)),
    ),
    online=(CONNECT,),
)
