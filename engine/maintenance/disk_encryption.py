"""
SR26-09: is the data folder on an encrypted volume? The chats, memories, journals, indexes and attachments of data/
are not encrypted by CarlEgid (field or database encryption was rejected: search and migration cost, one more native
dependency); full-disk encryption covers all of them, so the Security status says whether it is there and recommends
it when it is not. Read only: nothing is encrypted, mounted or changed here.

  Linux    the mount holding the folder (/proc/self/mountinfo, else /proc/mounts: the longest mount point above it);
           its device walked down through /sys/block/<dm>/slaves: a device-mapper target whose dm/uuid starts with
           "CRYPT-" (LUKS1/2, plain dm-crypt) anywhere below means encrypted; when sysfs cannot tell, `lsblk -s` (the
           device and what it sits on) is asked for a "crypt" layer. ecryptfs is encrypted too; network, overlay and
           unknown devices are unknown
  macOS    `fdesetup status` (FileVault is On / Off)
  Windows  `manage-bde -status <drive>` (BitLocker; usually needs an administrator: then unknown)

  state(folder)   {"state": encrypted | not_encrypted | unknown, "method": "", "device": "", "reason": ""}
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ENCRYPTED, NOT_ENCRYPTED, UNKNOWN = "encrypted", "not_encrypted", "unknown"
TIMEOUT_S = 5.0
UNKNOWN_FILESYSTEMS = {"nfs", "nfs4", "cifs", "smb3", "sshfs", "fuse.sshfs", "overlay", "9p", "virtiofs", "fuse",
                       "fuseblk", "zfs", "aufs", "fuse.rclone"}
MAX_DEPTH = 8


def _unescape(text: str) -> str:
    """Mount tables write a space as \\040, a tab as \\011, a newline as \\012 and a backslash as \\134."""
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        text = text.replace(code, char)
    return text


def parse_mounts(text: str, mountinfo: bool) -> list[tuple[str, str, str]]:
    """[(mount point, file system type, device)] of a /proc/self/mountinfo or /proc/mounts text."""
    found = []
    for line in text.splitlines():
        words = line.split()
        if mountinfo:
            if " - " not in line or len(words) < 5:
                continue
            after = line.split(" - ", 1)[1].split()
            if len(after) < 2:
                continue
            found.append((_unescape(words[4]), after[0], _unescape(after[1])))
        elif len(words) >= 3:
            found.append((_unescape(words[1]), words[2], _unescape(words[0])))
    return found


def mount_of(folder: Path, mounts: list[tuple[str, str, str]]) -> tuple[str, str, str] | None:
    """The mount holding `folder`: the longest mount point above it (the last one listed wins a tie: stacked)."""
    best = None
    target = str(folder)
    for point, kind, device in mounts:
        if target == point or target.startswith(point.rstrip("/") + "/") or point == "/":
            if best is None or len(point) >= len(best[0]):
                best = (point, kind, device)
    return best


def _block_name(device: str, sys_root: Path) -> str | None:
    """The /sys/block name of a device path (/dev/mapper/x -> dm-0, /dev/nvme0n1p2 -> nvme0n1p2)."""
    if not device.startswith("/"):
        return None
    real = os.path.realpath(device)
    name = Path(real).name
    if (sys_root / "class" / "block" / name).exists() or (sys_root / "block" / name).exists():
        return name
    return None


def _crypt_below(name: str, sys_root: Path, depth: int = 0) -> bool | None:
    """True when a dm-crypt layer is at or below this block device, False when none, None when sysfs cannot tell."""
    if depth > MAX_DEPTH:
        return None
    base = sys_root / "class" / "block" / name
    if not base.exists():
        base = sys_root / "block" / name
    if not base.exists():
        return None
    uuid = base / "dm" / "uuid"
    try:
        if uuid.is_file() and uuid.read_text(encoding="utf-8").strip().upper().startswith("CRYPT-"):
            return True
    except OSError:
        return None
    slaves = base / "slaves"
    try:
        below = sorted(entry.name for entry in slaves.iterdir()) if slaves.is_dir() else []
    except OSError:
        return None
    answers = [_crypt_below(slave, sys_root, depth + 1) for slave in below]
    if any(answer is True for answer in answers):
        return True
    if any(answer is None for answer in answers):
        return None
    return False


def _lsblk_crypt(device: str) -> bool | None:
    binary = shutil.which("lsblk")
    if not binary:
        return None
    try:
        done = subprocess.run([binary, "-s", "-n", "-o", "TYPE", device], capture_output=True, text=True,
                              timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    types = {line.strip() for line in done.stdout.splitlines() if line.strip()}
    return "crypt" in types if types else None


def linux_state(folder: Path, mounts_text: str | None = None, mountinfo: bool = True, sys_root: Path = Path("/sys"),
                use_lsblk: bool = True) -> dict:
    """The Linux answer; the mount table and the sysfs root are parameters (the tests give fake ones)."""
    if mounts_text is None:
        for path, info in (("/proc/self/mountinfo", True), ("/proc/mounts", False)):
            try:
                mounts_text, mountinfo = Path(path).read_text(encoding="utf-8", errors="replace"), info
                break
            except OSError:
                continue
    if not mounts_text:
        return {"state": UNKNOWN, "method": "", "device": "", "reason": "no_mount_table"}
    mount = mount_of(Path(os.path.realpath(folder)), parse_mounts(mounts_text, mountinfo))
    if mount is None:
        return {"state": UNKNOWN, "method": "", "device": "", "reason": "no_mount"}
    _point, kind, device = mount
    if kind == "ecryptfs":
        return {"state": ENCRYPTED, "method": "ecryptfs", "device": device, "reason": ""}
    if kind in UNKNOWN_FILESYSTEMS or kind.startswith("fuse."):
        return {"state": UNKNOWN, "method": "", "device": device, "reason": f"filesystem:{kind}"}
    if kind in ("tmpfs", "ramfs"):
        return {"state": UNKNOWN, "method": "", "device": device, "reason": "memory_filesystem"}
    name = _block_name(device, sys_root)
    answer = _crypt_below(name, sys_root) if name else None
    if answer is None and use_lsblk and device.startswith("/dev/"):
        answer = _lsblk_crypt(device)
    if answer is None:
        return {"state": UNKNOWN, "method": "", "device": device, "reason": "device_unreadable"}
    return {"state": ENCRYPTED if answer else NOT_ENCRYPTED, "method": "dm-crypt" if answer else "", "device": device,
            "reason": ""}


def _run(command: list[str]) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{done.stdout}\n{done.stderr}" if done.returncode == 0 else None


def macos_state(output: str | None) -> dict:
    if output is None:
        return {"state": UNKNOWN, "method": "", "device": "", "reason": "fdesetup_unreadable"}
    if "FileVault is On" in output:
        return {"state": ENCRYPTED, "method": "FileVault", "device": "", "reason": ""}
    if "FileVault is Off" in output:
        return {"state": NOT_ENCRYPTED, "method": "", "device": "", "reason": ""}
    return {"state": UNKNOWN, "method": "", "device": "", "reason": "fdesetup_unclear"}


def windows_state(output: str | None) -> dict:
    if output is None:
        return {"state": UNKNOWN, "method": "", "device": "", "reason": "bitlocker_unreadable"}
    text = output.lower()
    if "protection on" in text or "fully encrypted" in text:
        return {"state": ENCRYPTED, "method": "BitLocker", "device": "", "reason": ""}
    if "protection off" in text and "fully decrypted" in text:
        return {"state": NOT_ENCRYPTED, "method": "", "device": "", "reason": ""}
    return {"state": UNKNOWN, "method": "", "device": "", "reason": "bitlocker_unclear"}


def state(folder: Path) -> dict:
    """Whether `folder` (the data folder) sits on an encrypted volume, on this system."""
    if sys.platform.startswith("linux"):
        return linux_state(Path(folder))
    if sys.platform == "darwin":
        return macos_state(_run(["fdesetup", "status"]) if shutil.which("fdesetup") else None)
    if sys.platform == "win32":
        drive = os.path.splitdrive(os.path.realpath(folder))[0] or "C:"
        binary = shutil.which("manage-bde")
        return windows_state(_run([binary, "-status", drive]) if binary else None)
    return {"state": UNKNOWN, "method": "", "device": "", "reason": "platform"}


__all__ = ["ENCRYPTED", "NOT_ENCRYPTED", "UNKNOWN", "linux_state", "macos_state", "mount_of", "parse_mounts", "state",
           "windows_state"]
