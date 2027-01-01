"""
The system administration domain agent: diagnosis of THIS computer (Linux, Windows, macOS) and typed fixes that the
user confirms one by one (engine/domains/computing/sysadmin, the tools in engine/domains/computing/sysadmin/tools.py).

Why an agent: "the disk is full", "Wi-Fi does not work", "this service does not start", "apt is locked", "the PC is
slow" used to leave the model guessing commands, often wrong, or running them in the run_shell sandbox that does not
see the real system. Here every fact comes from a fixed command run in the engine and parsed per OS, and every
change is a closed, typed action with a preview, the explicit confirmation, the OS's own administrator dialog and a
re-check. The simple reads ("how much RAM am I using", "is docker running") stay in the main loop (sys_overview,
sys_services, keyword-only). Owner only; nothing leaves the computer (no online service).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency
from engine.domains.computing.sysadmin.tools import AGENT_TOOLS, MAIN_TOOLS  # noqa: F401  (main_tools: the .md)

AGENT = load_agent(
    Path(__file__).with_name("sysadmin.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("psutil", "psutil", ENGINE, "psutil", "processes and memory on every OS (faster, CPU use sampled "
                   "per process); without it the OS's own commands are used", "BSD-3-Clause",
                   {"any": "python -m pip install psutil   (in CarlEgid's engine environment)"},
                   url="https://github.com/giampaolo/psutil"),
        Dependency("smartctl", "smartmontools (smartctl)", PROGRAM, "smartctl", "SMART health of the disks (wear, "
                   "reallocated / pending sectors, temperature)", "GPL-2.0",
                   {"linux": "sudo apt install smartmontools", "windows": "winget install smartmontools.smartmontools",
                    "macos": "brew install smartmontools"}, url="https://www.smartmontools.org"),
        Dependency("pciutils", "pciutils (lspci)", PROGRAM, "lspci", "PCI devices and their drivers", "GPL-2.0",
                   {"linux": "sudo apt install pciutils"}, url="https://mj.ucw.cz/sw/pciutils/", oses=("linux",)),
        Dependency("usbutils", "usbutils (lsusb)", PROGRAM, "lsusb", "USB devices", "GPL-2.0",
                   {"linux": "sudo apt install usbutils"}, url="https://github.com/gregkh/usbutils", oses=("linux",)),
        Dependency("nmcli", "NetworkManager (nmcli)", PROGRAM, "nmcli", "Wi-Fi / Ethernet connections, signal, "
                   "reconnecting", "GPL-2.0", {"linux": "sudo apt install network-manager"},
                   url="https://networkmanager.dev", oses=("linux",)),
        Dependency("pkexec", "polkit (pkexec)", PROGRAM, "pkexec", "the administrator dialog for confirmed fixes "
                   "(CarlEgid never handles a password)", "LGPL-2.0", {"linux": "sudo apt install pkexec"},
                   url="https://github.com/polkit-org/polkit", oses=("linux",)),
        Dependency("powershell", "PowerShell", PROGRAM, "pwsh|powershell", "Windows services, event log, disks, "
                   "network and devices (5.1 comes with Windows; 7 is used when installed)", "MIT",
                   {"windows": "winget install Microsoft.PowerShell"}, url="https://github.com/PowerShell/PowerShell",
                   oses=("windows",)),
        Dependency("python_evtx", "python-evtx", ENGINE, "Evtx", "reads Windows .evtx files on Linux / macOS (on "
                   "Windows Get-WinEvent reads them)", "Apache-2.0",
                   {"any": "python -m pip install python-evtx   (in CarlEgid's engine environment)"},
                   url="https://github.com/williballenthin/python-evtx", oses=("linux", "macos")),
        Dependency("inxi", "inxi", PROGRAM, "inxi", "optional one-shot hardware summary the user may want to share",
                   "GPL-3.0", {"linux": "sudo apt install inxi", "macos": "brew install inxi"},
                   url="https://smxi.org/docs/inxi.htm", oses=("linux", "macos")),
    ),
    online=(),
)
