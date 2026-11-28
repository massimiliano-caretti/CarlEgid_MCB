"""
sys_disks: usage per mount and inodes, the biggest folders of a chosen path (with a time budget), SMART health,
file-system errors of the kernel log, and — mode "free_space" — the space that could be freed.

  Linux    df -P -T -k / df -P -i, smartctl -j (smartmontools, when installed), journalctl -k
  Windows  Get-Volume, Get-PhysicalDisk (health), disk / NTFS events of the System log
  macOS    df -P -k, diskutil info -plist (SMART status), smartctl when installed

Freeing space only PROPOSES candidates: package caches, the journal, old kernels, disabled snap revisions, the trash,
caches and the largest files of the scanned folder. Nothing is deleted here; the system caches have typed sys_fix
actions, and the user's own files are listed for the user (any removal of a user file goes through the deletion
confirmation and CarlEgid's trash).
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import stat
import time
from pathlib import Path
from typing import Any

from engine.domains.computing.sysadmin import commands, logs
from engine.domains.computing.sysadmin.overview import human_bytes
from engine.domains.computing.sysadmin.report import Report

PSEUDO_FS = {"tmpfs", "devtmpfs", "squashfs", "overlay", "proc", "sysfs", "efivarfs", "devfs", "autofs", "ramfs",
             "cgroup", "cgroup2", "fuse.portal", "fuse.gvfsd-fuse", "nsfs", "tracefs", "debugfs", "securityfs",
             "pstore", "bpf", "configfs", "fusectl", "mqueue", "hugetlbfs", "binfmt_misc", "map"}
USAGE_HIGH = 0.90
INODES_HIGH = 0.90
TOP_FOLDERS = 15
TOP_FILES = 12
BIG_FILE_MIN = 100 * 1024 ** 2            # files listed when larger than this or 0.5% of the disk (the larger)
BIG_FILE_SHARE = 0.005
DEFAULT_SCAN_SECONDS = 15.0
SMART_ATTRIBUTES = {5: "reallocated sectors", 187: "reported uncorrectable errors", 188: "command timeouts",
                    197: "pending sectors", 198: "offline uncorrectable sectors", 199: "UDMA CRC errors"}


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def parse_df(text: str, with_type: bool) -> list[dict[str, Any]]:
    """`df -P [-T] -k`: device, type, size / used / free bytes, mount point (spaces in it kept)."""
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        need = 7 if with_type else 6
        if len(parts) < need:
            continue
        device = parts[0]
        fstype = parts[1] if with_type else ""
        numbers = parts[2:6] if with_type else parts[1:5]
        try:
            size, used, free = (int(value) * 1024 for value in numbers[:3])
        except ValueError:
            continue
        mount = " ".join(parts[need - 1:])
        rows.append({"device": device, "type": fstype, "size": size, "used": used, "free": free, "mount": mount})
    return rows


def parse_df_inodes(text: str) -> dict[str, tuple[int, int]]:
    """`df -P -i`: mount -> (inodes used, inodes total)."""
    found = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 6 and parts[1].isdigit() and parts[2].isdigit():
            found[" ".join(parts[5:])] = (int(parts[2]), int(parts[1]))
    return found


def parse_smartctl(text: str) -> dict[str, Any]:
    """`smartctl -j -H -A -i <device>`: model, passed, temperature, hours, the error counters that matter."""
    data = json.loads(text or "{}")
    result: dict[str, Any] = {
        "device": (data.get("device") or {}).get("name", "?"),
        "model": data.get("model_name") or data.get("model_family") or "?",
        "passed": (data.get("smart_status") or {}).get("passed"),
        "temperature": (data.get("temperature") or {}).get("current"),
        "hours": (data.get("power_on_time") or {}).get("hours"),
        "problems": [],
    }
    for attribute in (data.get("ata_smart_attributes") or {}).get("table", []):
        label = SMART_ATTRIBUTES.get(attribute.get("id"))
        raw = (attribute.get("raw") or {}).get("value", 0)
        if label and isinstance(raw, int) and raw > 0:
            result["problems"].append(f"{label}: {raw}")
        if attribute.get("when_failed"):
            result["problems"].append(f"attribute {attribute.get('name')} failed {attribute['when_failed']}")
    nvme = data.get("nvme_smart_health_information_log") or {}
    if nvme:
        if nvme.get("critical_warning"):
            result["problems"].append(f"NVMe critical warning {nvme['critical_warning']}")
        if nvme.get("media_errors"):
            result["problems"].append(f"NVMe media errors: {nvme['media_errors']}")
        if (nvme.get("percentage_used") or 0) >= 90:
            result["problems"].append(f"NVMe wear {nvme['percentage_used']}% of its rated life")
        result["wear"] = nvme.get("percentage_used")
    messages = [m.get("string", "") for m in (data.get("smartctl") or {}).get("messages", [])]
    result["messages"] = messages
    return result


def parse_smart_scan(text: str) -> list[str]:
    try:
        return [d.get("name") for d in json.loads(text or "{}").get("devices", []) if d.get("name")]
    except ValueError:
        return []


def parse_kernel_list(text: str, running: str) -> list[str]:
    """dpkg-query of linux-image-*: the INSTALLED kernels other than the running one (the candidates)."""
    old = []
    for line in text.splitlines():
        name, _, status = line.partition("\t")
        if status.strip().startswith("ii") and running not in name:
            old.append(name.strip())
    return old


def parse_journal_usage(text: str) -> int | None:
    match = re.search(r"take up ([\d.]+)([KMGT]?)B?", text)
    if not match:
        return None
    factor = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}[match.group(2)]
    return int(float(match.group(1)) * factor)


# --------------------------------------------------------------------------- #
# Folder sizes (time budget, one file system)
# --------------------------------------------------------------------------- #

def _allocated(info: os.stat_result) -> int:
    blocks = getattr(info, "st_blocks", None)
    return blocks * 512 if blocks is not None else info.st_size


def scan_folder(root: Path, seconds: float, big_file_min: int) -> dict[str, Any]:
    """Size of each first-level child of `root` and the largest files, within `seconds` (partial when it ends)."""
    deadline = time.monotonic() + seconds
    try:
        device = root.stat().st_dev
    except OSError as exc:
        return {"error": str(exc)}
    children: dict[str, int] = {}
    files: list[tuple[int, str]] = []
    scanned, complete, denied = 0, True, 0
    stack: list[tuple[str, str]] = []
    try:
        for entry in os.scandir(root):
            stack.append((entry.path, entry.name))
    except OSError as exc:
        return {"error": str(exc)}
    while stack:
        if time.monotonic() > deadline:
            complete = False
            break
        path, top = stack.pop()
        try:
            info = os.lstat(path)
        except OSError:
            continue
        scanned += 1
        if stat.S_ISLNK(info.st_mode) or info.st_dev != device:
            continue
        if stat.S_ISDIR(info.st_mode):
            try:
                with os.scandir(path) as entries:
                    stack.extend((entry.path, top) for entry in entries)
            except OSError:
                denied += 1
            continue
        size = _allocated(info)
        children[top] = children.get(top, 0) + size
        if size >= big_file_min:
            files.append((size, path))
    files.sort(reverse=True)
    return {"children": sorted(children.items(), key=lambda item: item[1], reverse=True), "files": files[:TOP_FILES],
            "complete": complete, "scanned": scanned, "denied": denied}


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def _usage_facts(report: Report, rows: list[dict[str, Any]]) -> None:
    shown = [row for row in rows if row["type"] not in PSEUDO_FS and row["size"] > 0
             and not row["device"].startswith(("/dev/loop", "map "))]
    report.data["mounts"] = shown
    for row in shown:
        share = row["used"] / row["size"]
        report.fact(f"{row['mount']} ({row['device']}{', ' + row['type'] if row['type'] else ''}): "
                    f"{human_bytes(row['free'])} free of {human_bytes(row['size'])} ({share:.0%} used)")
        if share >= USAGE_HIGH:
            report.flag(f"{row['mount']} almost full: {share:.0%} used, {human_bytes(row['free'])} free")


def _scan_facts(report: Report, path: Path, seconds: float, disk_size: int) -> None:
    big = max(BIG_FILE_MIN, int(disk_size * BIG_FILE_SHARE)) if disk_size else BIG_FILE_MIN
    result = scan_folder(path, seconds, big)
    report.source(f"folder scan of {path} ({seconds:g} s budget, one file system)")
    if "error" in result:
        report.skip(f"folder sizes of {path}", result["error"])
        return
    note = "" if result["complete"] else f" (PARTIAL: the {seconds:g} s budget ended; sizes are lower bounds)"
    report.fact(f"biggest items in {path}{note}: " + ", ".join(
        f"{name} {human_bytes(size)}" for name, size in result["children"][:TOP_FOLDERS]))
    if result["files"]:
        report.fact(f"largest files (≥ {human_bytes(big)}): " + ", ".join(
            f"{p} ({human_bytes(s)})" for s, p in result["files"]))
    if result["denied"]:
        report.fact(f"{result['denied']} folders could not be read (permissions)")
    report.data["scan"] = {"path": str(path), "children": result["children"][:TOP_FOLDERS],
                           "files": [[p, s] for s, p in result["files"]], "complete": result["complete"]}


def _smart(report: Report) -> None:
    if not commands.which("smartctl"):
        report.skip("SMART health", "smartmontools (smartctl) is not installed")
        return
    scan = commands.run(["smartctl", "--scan", "-j"], timeout=20)
    if not report.command(scan, "SMART devices", "smartctl"):
        return
    for device in parse_smart_scan(scan.stdout)[:8]:
        result = commands.run(["smartctl", "-j", "-H", "-A", "-i", device], timeout=30)
        report.source(result.display)
        try:
            info = parse_smartctl(result.stdout)
        except ValueError:
            report.skip(f"SMART {device}", "unreadable output")
            continue
        if info["passed"] is None:
            reason = "; ".join(info["messages"][:2]) or result.problem()
            report.skip(f"SMART {device}", (reason or "no SMART data")
                        + (" (reading SMART needs administrator rights)" if "permission" in reason.lower()
                           or "open device" in reason.lower() else ""))
            continue
        line = (f"SMART {device} {info['model']}: {'PASSED' if info['passed'] else 'FAILED'}"
                + (f", {info['temperature']} °C" if info.get("temperature") is not None else "")
                + (f", {info['hours']} h powered on" if info.get("hours") is not None else "")
                + (f", wear {info['wear']}%" if info.get("wear") is not None else ""))
        report.fact(line)
        report.data.setdefault("smart", []).append(info)
        if not info["passed"]:
            report.flag(f"SMART {device}: the disk reports FAILING health: back up the data now")
        for problem in info["problems"]:
            report.flag(f"SMART {device}: {problem}")


def _kernel_errors(report: Report) -> None:
    if not commands.which("journalctl"):
        return
    result = commands.run(logs.journal_argv(time.time() - 7 * 86400, 3, kernel=True, limit=2000), timeout=40)
    if not report.command(result, "kernel errors", "journalctl"):
        return
    entries = logs.parse_journal_json(result.stdout)
    for label, pattern in logs.KNOWN_PATTERNS:
        if label not in ("disk I/O errors", "file-system errors"):
            continue
        hits = [entry for entry in entries if pattern.search(entry.message)]
        if hits:
            report.flag(f"{label} in the kernel log (7 days): {len(hits)}, last: {hits[-1].message[:200]}")
    report.fact("kernel log (7 days) checked for disk I/O and file-system errors")


def collect_posix(report: Report, os_name: str, path: Path | None, seconds: float) -> None:
    linux = os_name == "linux"
    result = commands.run(["df", "-P", "-T", "-k"] if linux else ["df", "-P", "-k"], timeout=20)
    rows = parse_df(result.stdout, linux) if report.command(result, "disk usage", "df") else []
    _usage_facts(report, rows)
    if linux:
        inodes = commands.run(["df", "-P", "-i"], timeout=20)
        if report.command(inodes, "inodes", "df"):
            for mount, (used, total) in parse_df_inodes(inodes.stdout).items():
                if total and used / total >= INODES_HIGH and mount in {row["mount"] for row in report.data["mounts"]}:
                    report.flag(f"{mount}: {used / total:.0%} of the inodes used (no new files even with free space)")
    if path is not None:
        disk = _disk_of(rows, str(path))
        _scan_facts(report, path, seconds, disk)
    _smart(report)
    if linux:
        _kernel_errors(report)
    else:
        _macos_disks(report)


def _macos_disks(report: Report) -> None:
    listing = commands.run(["diskutil", "list", "-plist"], timeout=20)
    if not report.command(listing, "physical disks", "diskutil"):
        return
    try:
        disks = plistlib.loads(listing.stdout.encode()).get("WholeDisks", [])
    except Exception:
        return
    for disk in disks[:8]:
        info = commands.run(["diskutil", "info", "-plist", disk], timeout=20)
        try:
            values = plistlib.loads(info.stdout.encode())
        except Exception:
            continue
        status = values.get("SMARTStatus", "Not Supported")
        if values.get("VirtualOrPhysical") == "Virtual" or status == "Not Supported":
            continue
        report.fact(f"{disk} {values.get('MediaName', '')}: SMART {status}")
        if status not in ("Verified",):
            report.flag(f"{disk}: SMART status {status}: back up the data now")


WINDOWS_SCRIPT = (
    "$v = Get-Volume | Where-Object { $_.Size -gt 0 } | Select-Object DriveLetter, FileSystemLabel, FileSystem, "
    "HealthStatus, SizeRemaining, Size; "
    "$p = Get-PhysicalDisk | Select-Object FriendlyName, MediaType, HealthStatus, OperationalStatus, Size; "
    "$e = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName=@('disk','Ntfs','stornvme','storahci'); "
    "StartTime=(Get-Date).AddDays(-7)} -MaxEvents 200 -ErrorAction SilentlyContinue | ForEach-Object { "
    "[pscustomobject]@{time=$_.TimeCreated.ToString('o'); level=$_.Level; provider=$_.ProviderName; id=$_.Id; "
    "log='System'; message=(($_.Message -split \"`n\")[0])} }; "
    "[pscustomobject]@{volumes=@($v); disks=@($p); events=@($e)} | ConvertTo-Json -Depth 4 -Compress")


def collect_windows(report: Report, path: Path | None, seconds: float) -> None:
    result = commands.run_powershell(WINDOWS_SCRIPT, timeout=60)
    if not report.command(result, "volumes and disks", "Get-Volume / Get-PhysicalDisk"):
        return
    data = json.loads(result.stdout.strip() or "{}")
    rows = []
    for volume in data.get("volumes") or []:
        size, free = int(volume.get("Size") or 0), int(volume.get("SizeRemaining") or 0)
        letter = volume.get("DriveLetter") or ""
        rows.append({"device": volume.get("FileSystemLabel") or "", "type": volume.get("FileSystem") or "",
                     "size": size, "used": size - free, "free": free, "mount": f"{letter}:\\" if letter else "(no letter)"})
        if volume.get("HealthStatus") not in (None, "Healthy", 0):
            report.flag(f"volume {letter}: health {volume.get('HealthStatus')}")
    _usage_facts(report, rows)
    for disk in data.get("disks") or []:
        report.fact(f"disk {disk.get('FriendlyName')} ({disk.get('MediaType')}): health {disk.get('HealthStatus')}, "
                    f"{disk.get('OperationalStatus')}")
        if disk.get("HealthStatus") not in ("Healthy", 0, None):
            report.flag(f"disk {disk.get('FriendlyName')}: health {disk.get('HealthStatus')}: back up the data now")
    events = logs.parse_winevent_json(json.dumps(data.get("events") or []))
    serious = [event for event in events if event.priority <= 4]
    if serious:
        report.flag(f"{len(serious)} disk / NTFS warnings or errors in 7 days, last: {serious[0].source}: "
                    f"{serious[0].message[:200]}")
    if path is not None:
        disk = _disk_of(rows, str(path), fold=True)
        _scan_facts(report, path, seconds, disk)
    if commands.which("smartctl"):
        _smart(report)


# --------------------------------------------------------------------------- #
# Space that could be freed (candidates only)
# --------------------------------------------------------------------------- #

def _folder_total(path: Path, seconds: float = 5.0) -> int | None:
    if not path.exists():
        return None
    result = scan_folder(path, seconds, 1 << 62)
    if "error" in result:
        return None
    return sum(size for _, size in result["children"])


def _candidate(report: Report, what: str, size: int | None, how: str) -> None:
    if size is None or size <= 0:
        return
    report.fact(f"candidate: {what}: {human_bytes(size)} — {how}")
    report.data.setdefault("candidates", []).append({"what": what, "size": size, "how": how})


def free_space_linux(report: Report, home: Path) -> None:
    for folder, manager in ((Path("/var/cache/apt/archives"), "apt"), (Path("/var/cache/dnf"), "dnf"),
                            (Path("/var/cache/pacman/pkg"), "pacman"), (Path("/var/cache/zypp/packages"), "zypper")):
        _candidate(report, f"{manager} package cache {folder}", _folder_total(folder),
                   "sys_fix clean_package_cache (downloaded again when needed)")
    usage = commands.run(["journalctl", "--disk-usage"], timeout=20)
    if report.command(usage, "journal size", "journalctl"):
        _candidate(report, "system journal", parse_journal_usage(usage.stdout),
                   "sys_fix vacuum_journal to a size (old log entries are deleted)")
    if commands.which("dpkg-query"):
        kernels = commands.run(["dpkg-query", "-W", "-f=${Package}\t${db:Status-Abbrev}\n", "linux-image-[0-9]*"],
                               timeout=20)
        if report.command(kernels, "old kernels", "dpkg-query"):
            old = parse_kernel_list(kernels.stdout, os.uname().release)
            if old:
                report.fact(f"candidate: {len(old)} old kernels installed ({', '.join(old[:6])}) — sys_fix "
                            "autoremove_packages (keeps the running kernel and the newest ones)")
                report.data.setdefault("candidates", []).append({"what": "old kernels", "names": old})
    if commands.which("snap"):
        snaps = commands.run(["snap", "list", "--all"], timeout=20)
        if snaps.ok:
            disabled = [line.split()[0] + " rev " + line.split()[2] for line in snaps.stdout.splitlines()
                        if "disabled" in line and len(line.split()) >= 3]
            if disabled:
                report.source(snaps.display)
                report.fact(f"candidate: {len(disabled)} disabled snap revisions ({', '.join(disabled[:6])}) — "
                            "sys_fix remove_package with the snap revision")
    _user_candidates(report, [(home / ".local/share/Trash", "the trash"), (home / ".cache", "the user's cache "
                                                                           "folder ~/.cache")])


def _user_candidates(report: Report, folders: list[tuple[Path, str]]) -> None:
    for folder, label in folders:
        _candidate(report, label, _folder_total(folder),
                   "USER files: list them for the user; removing them needs the user's explicit OK (deletion "
                   "confirmation, CarlEgid's trash) — never a sys_fix action")


def free_space_macos(report: Report, home: Path) -> None:
    if commands.which("brew"):
        cache = commands.run(["brew", "--cache"], timeout=20)
        if cache.ok and cache.stdout.strip():
            _candidate(report, "Homebrew download cache", _folder_total(Path(cache.stdout.strip())),
                       "sys_fix clean_package_cache (brew cleanup)")
    snapshots = commands.run(["tmutil", "listlocalsnapshots", "/"], timeout=20)
    if report.command(snapshots, "Time Machine local snapshots", "tmutil"):
        count = len([line for line in snapshots.stdout.splitlines() if "com.apple" in line])
        if count:
            report.fact(f"candidate: {count} Time Machine local snapshots (macOS removes them by itself when space "
                        "is needed)")
    _user_candidates(report, [(home / ".Trash", "the trash"), (home / "Library/Caches", "~/Library/Caches")])


def free_space_windows(report: Report, home: Path) -> None:
    temp = Path(os.environ.get("TEMP") or home / "AppData/Local/Temp")
    windir = Path(os.environ.get("WINDIR") or "C:/Windows")
    _candidate(report, "Windows Update downloads (SoftwareDistribution\\Download)",
               _folder_total(windir / "SoftwareDistribution/Download"),
               "the built-in Disk Cleanup (cleanmgr) or Settings > Storage > Temporary files")
    _user_candidates(report, [(temp, "the user's temporary folder %TEMP%")])
    report.fact("Windows' own cleanup: Settings > System > Storage > Temporary files (or `cleanmgr`), shown to the "
                "user")


def collect(os_name: str, mode: str = "usage", path: str = "", seconds: float = DEFAULT_SCAN_SECONDS,
            home: Path | None = None) -> Report:
    report = Report("sys_disks", os_name)
    home = home or Path.home()
    target = Path(os.path.expanduser(path)).resolve() if path else (home if mode in ("folders", "free_space") else None)
    if target is not None and not target.is_dir():
        report.skip("folder sizes", f"{target} is not a folder")
        target = None
    seconds = max(1.0, min(float(seconds or DEFAULT_SCAN_SECONDS), 120.0))
    if os_name == "windows":
        collect_windows(report, target, seconds)
    else:
        collect_posix(report, os_name, target, seconds)
    if mode == "free_space":
        {"windows": free_space_windows, "macos": free_space_macos}.get(os_name, free_space_linux)(report, home)
    return report


def free_bytes(report: Report, mount: str) -> int | None:
    """Free bytes of a mount in a sys_disks report (re-checks)."""
    for row in report.data.get("mounts") or []:
        if row["mount"] == mount:
            return row["free"]
    return None


def _disk_of(rows: list[dict], path: str, fold: bool = False) -> int:
    """The size of the mount holding `path`: the LONGEST mount that is the path or a whole-component prefix of it
    ("/" comes first in df, and "/home2" is not under "/home")."""
    norm = (lambda text: text.upper().replace("\\", "/")) if fold else (lambda text: text)
    target = norm(path)
    best = None
    for row in rows:
        mount = norm(row["mount"]).rstrip("/") or "/"
        if target == mount or target.startswith(mount if mount.endswith("/") else mount + "/"):
            if best is None or len(mount) > len(best[0]):
                best = (mount, row["size"])
    return best[1] if best else 0
