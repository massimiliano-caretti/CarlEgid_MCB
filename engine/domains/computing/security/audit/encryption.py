"""Disk encryption per operating system."""

from __future__ import annotations

import json

from engine.domains.computing.security.probe import OK, RISK, UNKNOWN, WARNING, Finding, Probe

from engine.domains.computing.security.audit.ports import _json_list


# --------------------------------------------------------------------------- #
# Disk encryption
# --------------------------------------------------------------------------- #

def _mounts(node: dict) -> list[str]:
    mounts = node.get("mountpoints")
    if isinstance(mounts, list):
        return [m for m in mounts if m]
    return [node["mountpoint"]] if node.get("mountpoint") else []


def lsblk_encryption(text: str) -> dict[str, bool]:
    """`lsblk -J -o NAME,TYPE,FSTYPE,MOUNTPOINT(S)`: {mount point: encrypted} (a LUKS / crypt layer above it)."""
    try:
        devices = json.loads(text or "{}").get("blockdevices") or []
    except (ValueError, AttributeError):
        return {}
    result: dict[str, bool] = {}

    def walk(node: dict, encrypted: bool) -> None:
        here = encrypted or node.get("type") == "crypt" or node.get("fstype") == "crypto_LUKS"
        for mount in _mounts(node):
            result[mount] = here or result.get(mount, False)
        for child in node.get("children") or []:
            walk(child, here)

    for device in devices:
        walk(device, False)
    return result


def check_encryption(probe: Probe) -> list[Finding]:
    if probe.os_name == "windows":
        out = probe.powershell("Get-BitLockerVolume | Select-Object MountPoint,ProtectionStatus,VolumeStatus,"
                               "EncryptionPercentage | ConvertTo-Json -Compress")
        volumes = _json_list(out.out)
        source = "PowerShell Get-BitLockerVolume"
        if not volumes:
            return [Finding("encryption", "BitLocker state not readable (administrator rights needed, or not "
                                          "available in this Windows edition)", UNKNOWN, out.err.strip()[:200],
                            source, fix="administrator PowerShell: Get-BitLockerVolume; or manage-bde -status")]
        findings = []
        for volume in volumes:
            protected = volume.get("ProtectionStatus") in (1, "1", "On")
            name = volume.get("MountPoint") or "?"
            findings.append(Finding(
                "encryption", f"Drive {name}: BitLocker {'on' if protected else 'OFF'}", OK if protected else RISK,
                json.dumps(volume), source, risk="" if protected else "a lost or stolen computer exposes every file",
                fix="" if protected else f"Enable-BitLocker -MountPoint '{name}' -EncryptionMethod XtsAes256 "
                                         "-RecoveryPasswordProtector (save the recovery key first), or Settings > "
                                         "Privacy & security > Device encryption",
                verify="" if protected else "Get-BitLockerVolume: ProtectionStatus On"))
        return findings
    if probe.os_name == "macos":
        out = probe.run(["fdesetup", "status"])
        source = "fdesetup status (FileVault)"
        if "FileVault is On" in out.out:
            return [Finding("encryption", "FileVault is on", OK, out.out.strip()[:200], source)]
        if "FileVault is Off" in out.out:
            return [Finding("encryption", "FileVault is OFF", RISK, out.out.strip()[:200], source,
                            risk="a lost or stolen Mac exposes every file",
                            fix="System Settings > Privacy & Security > FileVault: Turn On (keep the recovery key)",
                            verify="fdesetup status: 'FileVault is On.'")]
        return [Finding("encryption", "FileVault state not readable", UNKNOWN, out.text.strip()[:200], source)]
    out = probe.run(["lsblk", "-J", "-o", "NAME,TYPE,FSTYPE,MOUNTPOINTS"])
    if not out.ok:
        out = probe.run(["lsblk", "-J", "-o", "NAME,TYPE,FSTYPE,MOUNTPOINT"])
    mounts = lsblk_encryption(out.out)
    source = "lsblk -J (LUKS / dm-crypt layers)"
    if "/" not in mounts:
        return [Finding("encryption", "Disk encryption state not readable", UNKNOWN, out.err.strip()[:200], source)]
    findings = []
    for mount in [m for m in ("/", "/home", "[SWAP]") if m in mounts]:
        encrypted = mounts[mount]
        label = "swap" if mount == "[SWAP]" else mount
        findings.append(Finding(
            "encryption", f"{label}: {'encrypted (LUKS)' if encrypted else 'NOT encrypted'}",
            OK if encrypted else (RISK if mount != "[SWAP]" else WARNING), f"{mount} -> encrypted={encrypted}",
            source, risk="" if encrypted else "a lost or stolen computer exposes every file on it",
            fix="" if encrypted else ("LUKS encryption of an installed system means a backup and a reinstall with "
                                      "'Encrypt the new installation' (or cryptsetup reencrypt, with a full backup "
                                      "first)"),
            verify="" if encrypted else "lsblk -o NAME,TYPE,FSTYPE,MOUNTPOINTS: a 'crypt' layer above " + label))
    return findings
