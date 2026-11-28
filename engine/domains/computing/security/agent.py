"""
The "security" domain agent: DEFENSIVE security of the user's own computers and home network (engine/domains/computing/security).

An audit of this computer (listening ports and their process, firewall, automatic updates, SSH / remote desktop, disk
encryption, administrator accounts, startup items), known vulnerabilities of the installed packages and of the user's
projects matched OFFLINE against the OSV database (downloaded once with the user's OK), malware scans on request
(Microsoft Defender on Windows, ClamAV elsewhere), hardening and rootkit checks (Lynis, rkhunter), a scan of the HOME
network only (private ranges, every scan confirmed), and the Have I Been Pwned k-anonymity password check (only 5
hash characters leave the computer). Never offensive, never a third-party target.

Fixes are proposed with their exact command; they are applied by the sysadmin agent's confirmed fix tool when that
agent is on (its helper: can_call in security.md, skipped when that agent is off), otherwise by the user. Owner
only. sec_audit stays in the main loop as a keyword-only read ("is my firewall on?").
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PATH, PROGRAM, Dependency, OnlineService
from engine.domains.computing.security.tools import AGENT_TOOLS, MAIN_TOOLS  # noqa: F401  (main_tools: the .md)


OSV = OnlineService(
    "osv", "OSV vulnerability database (osv.dev)",
    "one-time download of the public vulnerability database of a package ecosystem; every match is then offline",
    consent=True, note="Only the ecosystem name is requested: no package name or version leaves the computer. "
                       "Data under CC-BY 4.0.")
HIBP = OnlineService(
    "hibp", "Have I Been Pwned — Pwned Passwords",
    "password exposure check in known data breaches (k-anonymity range API)",
    consent=True, note="Only the first 5 characters of the password's SHA-1 hash are sent; the match is done on "
                       "this computer.")

AGENT = load_agent(
    Path(__file__).with_name("security.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("nmap", "Nmap", PROGRAM, "nmap", "scan of the home network: devices and their open services",
                   "NPSL (Nmap Public Source License; free for this use)",
                   {"linux": "sudo apt install nmap", "windows": "winget install Insecure.Nmap",
                    "macos": "brew install nmap"}, url="https://nmap.org"),
        Dependency("osv_scanner", "OSV-Scanner", PROGRAM, "osv-scanner",
                   "vulnerabilities of project lockfiles of every ecosystem (offline, with the same OSV database)",
                   "Apache-2.0",
                   {"linux": "go install github.com/google/osv-scanner/v2/cmd/osv-scanner@latest   (or the binary "
                             "from the releases page)",
                    "windows": "scoop install main/osv-scanner   (or the .exe from the releases page)",
                    "macos": "brew install osv-scanner"},
                   url="https://github.com/google/osv-scanner/releases"),
        Dependency("clamav", "ClamAV", PROGRAM, "clamscan", "malware scan of files and folders on request",
                   "GPL-2.0",
                   {"linux": "sudo apt install clamav clamav-freshclam", "macos": "brew install clamav"},
                   url="https://www.clamav.net", oses=("linux", "macos")),
        Dependency("defender", "Microsoft Defender (MpCmdRun)", PATH,
                   r"C:\Program Files\Windows Defender\MpCmdRun.exe",
                   "malware scan on Windows (built into Windows, free)", "proprietary, included with Windows",
                   {"windows": "built into Windows: turn it on in Windows Security > Virus & threat protection"},
                   url="https://learn.microsoft.com/defender-endpoint/command-line-arguments-microsoft-defender-"
                       "antivirus", oses=("windows",)),
        Dependency("lynis", "Lynis", PROGRAM, "lynis", "hardening audit with a hardening index and suggestions",
                   "GPL-3.0", {"linux": "sudo apt install lynis", "macos": "brew install lynis"},
                   url="https://cisofy.com/lynis/", oses=("linux", "macos")),
        Dependency("rkhunter", "rkhunter", PROGRAM, "rkhunter", "rootkit checks", "GPL-2.0",
                   {"linux": "sudo apt install rkhunter"}, url="https://rkhunter.sourceforge.net",
                   oses=("linux",)),
    ),
    online=(OSV, HIBP),
)
