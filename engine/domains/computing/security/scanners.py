"""
Malware scans and hardening checks through the best free program of each operating system.

  malware    Windows: Microsoft Defender (built in) through MpCmdRun.exe -Scan -ScanType 3 -File <path>
             -DisableRemediation (nothing is quarantined or removed by the scan), status from Get-MpComputerStatus;
             Linux / macOS: ClamAV clamscan --recursive --infected (never --remove / --move), its signature date
             from `clamscan --version`.
  hardening  Lynis (Linux / macOS) `lynis audit system --quick` with its report written to the chat's outputs folder;
             rkhunter (Linux) `rkhunter --check --sk --rwo`. Both give the full picture only as administrator:
             CarlEgid never elevates by itself, it runs what an ordinary user may and tells the exact command to
             run with sudo (then reads the report back).

Parsers for the outputs and the report files (ClamAV logs, Lynis report .dat / log, rkhunter log) live here too.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

DEFENDER_PATHS = (r"C:\Program Files\Windows Defender\MpCmdRun.exe",
                  r"C:\ProgramData\Microsoft\Windows Defender\Platform")


# --------------------------------------------------------------------------- #
# ClamAV
# --------------------------------------------------------------------------- #

def clamscan_argv(path: str, program: str = "clamscan") -> list[str]:
    return [program, "--recursive", "--infected", "--stdout", "--max-filesize=200M", "--max-scansize=400M", path]


def parse_clamscan(text: str) -> dict:
    """clamscan output or a ClamAV log (clamscan / clamd / clamonacc): detections and the summary numbers."""
    detections = []
    for line in (text or "").splitlines():
        match = re.match(r"^(?:.*?->\s*)?(.+?):\s+(.+?)\s+FOUND\s*$", line.strip())
        if match:
            detections.append({"path": match.group(1), "signature": match.group(2)})
    summary = {}
    for key in ("Known viruses", "Engine version", "Scanned directories", "Scanned files", "Infected files",
                "Data scanned", "Time"):
        match = re.search(rf"^{key}:\s*(.+)$", text or "", re.M)
        if match:
            summary[key.lower().replace(" ", "_")] = match.group(1).strip()
    errors = len(re.findall(r"^.+:\s+.*ERROR\s*$", text or "", re.M))
    return {"detections": detections, "summary": summary, "errors": errors}


def parse_clamav_version(text: str) -> dict:
    """'ClamAV 1.0.3/27070/Tue Oct 10 08:21:39 2026' -> engine, signature version, signature date."""
    match = re.search(r"ClamAV\s+([\d.]+)(?:/(\d+)/(.+))?", text or "")
    if not match:
        return {}
    return {"engine": match.group(1), "signatures": match.group(2) or "", "signature_date": (match.group(3) or "").strip()}


# --------------------------------------------------------------------------- #
# Microsoft Defender
# --------------------------------------------------------------------------- #

def find_mpcmdrun(exists=os.path.exists, listdir=os.listdir) -> str:
    """MpCmdRun.exe: the newest platform folder first, then the classic path."""
    platform = DEFENDER_PATHS[1]
    try:
        versions = sorted(listdir(platform), reverse=True) if exists(platform) else []
    except OSError:
        versions = []
    for version in versions:
        candidate = os.path.join(platform, version, "MpCmdRun.exe")
        if exists(candidate):
            return candidate
    return DEFENDER_PATHS[0] if exists(DEFENDER_PATHS[0]) else ""


def defender_argv(program: str, path: str) -> list[str]:
    return [program, "-Scan", "-ScanType", "3", "-File", path, "-DisableRemediation"]


def parse_mpcmdrun(text: str) -> dict:
    threats = re.findall(r"^\s*Threat\s*:\s*(.+)$", text or "", re.M)
    resources = re.findall(r"^\s*file\s*:\s*(.+)$", text or "", re.M | re.I)
    found = re.search(r"found\s+(\d+|no)\s+threats?", text or "", re.I)
    count = 0 if not found or found.group(1).lower() == "no" else int(found.group(1))
    detections = [{"signature": threat.strip(), "path": resources[i].strip() if i < len(resources) else ""}
                  for i, threat in enumerate(threats)]
    return {"detections": detections, "summary": {"threats": max(count, len(detections))}, "errors": 0}


DEFENDER_STATUS = ("Get-MpComputerStatus | Select-Object AMServiceEnabled,AntivirusEnabled,"
                   "RealTimeProtectionEnabled,AntivirusSignatureLastUpdated,AntivirusSignatureAge,QuickScanAge,"
                   "FullScanAge,IsTamperProtected | ConvertTo-Json -Compress")


# --------------------------------------------------------------------------- #
# Lynis and rkhunter
# --------------------------------------------------------------------------- #

def lynis_argv(program: str, report: Path, log: Path) -> list[str]:
    return [program, "audit", "system", "--quick", "--no-colors", "--report-file", str(report), "--log-file", str(log)]


def parse_lynis_report(text: str) -> dict:
    """lynis-report.dat: hardening_index, warning[] / suggestion[] (ID|text|details|solution), the tests run."""
    warnings, suggestions = [], []
    values: dict[str, str] = {}
    for line in (text or "").splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key in ("warning[]", "suggestion[]"):
            parts = (value.split("|") + ["", "", "", ""])[:4]
            item = {"id": parts[0], "text": parts[1], "details": "" if parts[2] == "-" else parts[2],
                    "solution": "" if parts[3] in ("-", "") else parts[3]}
            (warnings if key == "warning[]" else suggestions).append(item)
        elif not key.endswith("[]"):
            values[key] = value
    index = values.get("hardening_index", "")
    return {"hardening_index": int(index) if index.isdigit() else None, "warnings": warnings,
            "suggestions": suggestions, "lynis_version": values.get("lynis_version", ""),
            "os": " ".join(filter(None, (values.get("os_name", ""), values.get("os_version", "")))),
            "tests_performed": values.get("lynis_tests_done", "")}


def parse_lynis_log(text: str) -> dict:
    """lynis.log: the warnings and suggestions it logged (when the .dat report is not at hand)."""
    warnings = re.findall(r"Warning:\s*(.+?)(?:\s*\[test:([A-Z0-9-]+)\])?\s*$", text or "", re.M)
    suggestions = re.findall(r"Suggestion:\s*(.+?)(?:\s*\[test:([A-Z0-9-]+)\])?\s*$", text or "", re.M)
    index = re.search(r"Hardening index\s*:\s*\[?(\d+)", text or "")
    return {"hardening_index": int(index.group(1)) if index else None,
            "warnings": [{"id": t, "text": w} for w, t in warnings],
            "suggestions": [{"id": t, "text": s} for s, t in suggestions]}


def rkhunter_argv(program: str) -> list[str]:
    return [program, "--check", "--sk", "--rwo", "--nocolors"]


def parse_rkhunter(text: str) -> dict:
    """rkhunter --rwo output or /var/log/rkhunter.log: warnings (with their following detail lines) and the rootkit
    summary."""
    warnings: list[str] = []
    for line in (text or "").splitlines():
        stripped = re.sub(r"^\[\d\d:\d\d:\d\d\]\s*", "", line).strip()
        if stripped.startswith("Warning:"):
            warnings.append(stripped[len("Warning:"):].strip())
        elif warnings and line.startswith(("         ", "\t")) and stripped:
            warnings[-1] += " " + stripped
    rootkits = re.search(r"Possible rootkits:\s*(\d+)", text or "")
    root_needed = "must be the root user" in (text or "").lower() or "need to be root" in (text or "").lower()
    return {"warnings": warnings, "possible_rootkits": int(rootkits.group(1)) if rootkits else None,
            "needs_root": root_needed}
