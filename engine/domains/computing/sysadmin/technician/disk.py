"""
The disk space case ("the disk is full", "no space left on device", "what takes the space?"), part 1: the
observations. Every fact comes from a read-only probe and becomes a check; the space check's CONFIRMED state is the
healthy one (the verification after a cleanup wants it CONFIRMED again, on the SAME file system).

  space      df -P -T -k / df -P -i: the file systems, the one the request names (a path in it) or the fullest one;
             full = 95% used, or less free than min(1 GiB, 10% of it); inodes full = 95%
  takes      the full file system's first-level folders by size (a time budget: partial sizes are lower bounds)
  system     what system caches hold there: the journal (journalctl --disk-usage), apt's cache, the packages apt
             would autoremove (apt-get -s autoremove: old kernels), disabled snap revisions, core dumps, /var/log
  user       the trash and ~/.cache (USER files: listed, never deleted, never a typed fix)
  deleted    files deleted while a program keeps them open (their space comes back only when it closes them)

Nothing here deletes anything: apt-get only in its simulation, journalctl without --vacuum, folders measured in
Python. The rules are in disk_rules.py.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.computing.sysadmin.technician import probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, INCONCLUSIVE, TOOL_MISSING, Case)

FULL_SHARE = 0.95
FULL_FREE = 1024 ** 3
FULL_FREE_SHARE = 0.10
INODES_FULL = 0.95
SCAN_SECONDS = 6.0
SMALL_SCAN_SECONDS = 2.0
DELETED_MIN = 100 * 1024 ** 2
PATH_WORD = re.compile(r"(?<![\w.])(/(?:[\w.@+-]+/?)*)")


def human(size: int | float | None) -> str:
    from engine.domains.computing.sysadmin.overview import human_bytes

    return "?" if size is None else human_bytes(int(size))


@dataclass
class Observations:
    mounts: list[dict] = field(default_factory=list)       # df rows + share, inodes, full
    target: dict = field(default_factory=dict)              # the file system of the case
    children: list[tuple[str, int]] = field(default_factory=list)   # its first-level folders by size
    scan_complete: bool = True
    journal: int | None = None
    journal_mount: str = ""
    apt_cache: int | None = None
    autoremove: list[dict] = field(default_factory=list)    # name, size (installed)
    old_kernels: list[str] = field(default_factory=list)
    snaps: list[dict] = field(default_factory=list)         # name, revision, size (disabled revisions)
    core_dumps: int | None = None
    var_log: list[tuple[str, int]] = field(default_factory=list)    # the biggest files of /var/log
    trash: int | None = None
    user_cache: int | None = None
    home: str = ""
    deleted: list[dict] = field(default_factory=list)       # probes.Fs.deleted_open rows
    deleted_hidden: bool = False
    docker: bool = False

    def mount_of(self, path: str) -> dict:
        return mount_of(self.mounts, path)

    def on_target(self, path: str) -> bool:
        return bool(self.target) and self.mount_of(path).get("mount") == self.target.get("mount")

    @property
    def need(self) -> int:
        """Bytes to free so the target file system is below 90% used (0 when it is not full)."""
        if not self.target.get("full"):
            return 0
        return max(0, int(self.target["used"] - 0.90 * self.target["size"]), int(min(FULL_FREE, 0.10 * self.target[
            "size"]) - self.target["free"]))


# --------------------------------------------------------------------------- #
# Parsers and helpers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def mount_of(rows: list[dict], path: str) -> dict:
    """The row of the LONGEST mount point that holds `path` ({} when none)."""
    best: dict = {}
    for row in rows:
        mount = row["mount"].rstrip("/") or "/"
        if path == mount or path.startswith(mount if mount == "/" else mount + "/"):
            if not best or len(mount) > len(best["mount"].rstrip("/") or "/"):
                best = row
    return best


def is_full(row: dict) -> bool:
    size = row.get("size") or 0
    return bool(size) and (row["used"] / size >= FULL_SHARE or row["free"] < min(FULL_FREE, FULL_FREE_SHARE * size))


def parse_autoremove(text: str) -> list[str]:
    """`apt-get -s autoremove`: the packages it would remove ("Remv name [version]")."""
    return [match.group(1) for match in re.finditer(r"^Remv (\S+)", text, re.M)]


def parse_installed_sizes(text: str) -> dict[str, int]:
    """dpkg-query -W -f '${Package}\\t${Installed-Size}\\n': name -> bytes."""
    sizes = {}
    for line in text.splitlines():
        name, _, size = line.partition("\t")
        if size.strip().isdigit():
            sizes[name.strip()] = int(size) * 1024
    return sizes


def parse_disabled_snaps(text: str) -> list[dict]:
    """`snap list --all`: the disabled revisions (name, revision)."""
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4 and "disabled" in parts[-1] and parts[2].isdigit():
            rows.append({"name": parts[0], "revision": parts[2]})
    return rows


def requested_path(request: str) -> str:
    match = PATH_WORD.search(request or "")
    return match.group(1).rstrip("/") or "/" if match else ""


# --------------------------------------------------------------------------- #
# Measurements (replaced in the tests: a recorded tree has no real sizes)
# --------------------------------------------------------------------------- #

def folder_size(fs: probes.Fs, path: str, seconds: float = SMALL_SCAN_SECONDS) -> int | None:
    """The bytes a folder takes (None when it is not there or cannot be read)."""
    from engine.domains.computing.sysadmin.disks import scan_folder

    if not fs.exists(path):
        return None
    result = scan_folder(fs.path(path), seconds, 1 << 62)
    return None if "error" in result else sum(size for _, size in result["children"])


def biggest(fs: probes.Fs, path: str, seconds: float) -> tuple[list[tuple[str, int]], bool, list[tuple[str, int]]]:
    """(first-level children by size, complete, the biggest files) of a folder, within the time budget."""
    from engine.domains.computing.sysadmin.disks import scan_folder

    result = scan_folder(fs.path(path), seconds, 100 * 1024 ** 2)
    if "error" in result:
        return [], False, []
    files = [("/" + os.path.relpath(name, str(fs.root)), size) for size, name in result["files"]]
    return list(result["children"]), bool(result["complete"]), files


def file_size(fs: probes.Fs, path: str) -> int | None:
    try:
        return fs.path(path).stat().st_size
    except OSError:
        return None


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def collect(case: Case, fs: probes.Fs, request: str = "", arguments: dict | None = None,
            earlier: dict | None = None) -> Observations:
    """Every read-only probe of the disk space case (nothing is deleted)."""
    seen = Observations(home=fs.home())
    _space(case, seen, request, arguments or {}, earlier or {})
    if not seen.target:
        return seen
    _takes(case, fs, seen)
    _system(case, fs, seen)
    _user(case, fs, seen)
    seen.deleted, seen.deleted_hidden = fs.deleted_open(DELETED_MIN)
    big = [row for row in seen.deleted if seen.on_target(row["path"])]
    case.check("deleted_open", f"no deleted file still held open on {seen.target['mount']}",
               ABSENT if big else INCONCLUSIVE if seen.deleted_hidden else CONFIRMED,
               "; ".join(f"{row['name']} (pid {row['pid']}) holds {row['path']} ({human(row['size'])}, deleted)"
                         for row in big[:4]) or "none visible", "/proc/*/fd")
    if seen.deleted_hidden:
        case.limit("other users' processes are not visible without administrator rights (deleted files they hold "
                   "were not seen)")
    return seen


def _space(case: Case, seen: Observations, request: str, arguments: dict, earlier: dict) -> None:
    from engine.domains.computing.sysadmin.disks import PSEUDO_FS, parse_df, parse_df_inodes

    result = probes.run(["df", "-P", "-T", "-k"], timeout=15)
    if not result.ok:
        case.check("space", "free space", TOOL_MISSING if result.missing else INCONCLUSIVE,
                   result.problem() or "df gave nothing", result.display)
        return
    inodes = probes.run(["df", "-P", "-i"], timeout=15)
    counts = parse_df_inodes(inodes.stdout) if inodes.ok else {}
    for row in parse_df(result.stdout, True):
        if row["type"] in PSEUDO_FS or not row["size"] or row["device"].startswith("/dev/loop"):
            continue
        used, total = counts.get(row["mount"], (0, 0))
        row.update(share=row["used"] / row["size"], inodes=used / total if total else 0.0, full=is_full(row))
        row["inodes_full"] = row["inodes"] >= INODES_FULL
        seen.mounts.append(row)
    named = str(((earlier.get("case") or {}).get("data") or {}).get("mount") or "") \
        or requested_path(str(arguments.get("path") or "")) or requested_path(request)
    full = sorted((row for row in seen.mounts if row["full"] or row["inodes_full"]), key=lambda r: -r["share"])
    seen.target = (seen.mount_of(named) if named else {}) or (full[0] if full else seen.mount_of("/"))
    if not seen.target:
        case.check("space", "free space", INCONCLUSIVE, "no file system found in df's output", result.display)
        return
    target = seen.target
    case.data["mount"] = target["mount"]
    others = [f"{row['mount']} {row['share']:.0%}" for row in full if row is not target]
    case.check("space", f"free space on {target['mount']}", ABSENT if target["full"] else CONFIRMED,
               f"{target['mount']} ({target['device']}, {target['type']}): {human(target['free'])} free of "
               f"{human(target['size'])} ({target['share']:.0%} used)" + (f"; also full: {', '.join(others)}"
                                                                         if others else ""), result.display)
    if target["inodes"]:
        case.check("inodes", f"free inodes on {target['mount']}", ABSENT if target["inodes_full"] else CONFIRMED,
                   f"{target['inodes']:.0%} of the inodes used", inodes.display)


def _takes(case: Case, fs: probes.Fs, seen: Observations) -> None:
    if not seen.target.get("full"):
        return
    seen.children, seen.scan_complete, _ = biggest(fs, seen.target["mount"], SCAN_SECONDS)
    mount = seen.target["mount"].rstrip("/")
    top = ", ".join(f"{mount}/{name} {human(size)}" for name, size in seen.children[:8])
    case.check("takes", f"what takes the space on {seen.target['mount']}", CONFIRMED if seen.children else
               INCONCLUSIVE, (top or "nothing readable") + ("" if seen.scan_complete else
                                                           " (PARTIAL: the time budget ended; sizes are lower bounds)"),
               f"folder scan of {seen.target['mount']} ({SCAN_SECONDS:g} s, one file system)")
    if not seen.scan_complete:
        case.limit("the folder sizes are lower bounds: the scan's time budget ended (folders of other users and "
                   "of the system are not readable without rights)")


def _system(case: Case, fs: probes.Fs, seen: Observations) -> None:
    from engine.domains.computing.sysadmin.disks import parse_journal_usage, parse_kernel_list

    usage = probes.run(["journalctl", "--disk-usage"], timeout=15)
    seen.journal = parse_journal_usage(usage.stdout) if usage.ok else None
    seen.journal_mount = seen.mount_of("/var/log/journal").get("mount", "")
    found: list[str] = []
    if seen.journal is not None:
        found.append(f"journal {human(seen.journal)} on {seen.journal_mount}")
    seen.apt_cache = folder_size(fs, "/var/cache/apt/archives")
    if seen.apt_cache:
        found.append(f"apt cache {human(seen.apt_cache)}")
    simulated = probes.run(["apt-get", "-s", "autoremove"], timeout=30)
    if simulated.ok:
        names = parse_autoremove(simulated.stdout)
        sizes = parse_installed_sizes(probes.run(["dpkg-query", "-W", "-f", "${Package}\t${Installed-Size}\n",
                                                  *names], timeout=15).stdout) if names else {}
        seen.autoremove = [{"name": name, "size": sizes.get(name, 0)} for name in names]
        if names:
            found.append(f"{len(names)} packages apt would autoremove ({human(sum(sizes.values()))})")
    kernels = probes.run(["dpkg-query", "-W", "-f=${Package}\t${db:Status-Abbrev}\n", "linux-image-[0-9]*"],
                         timeout=15)
    if kernels.ok:
        seen.old_kernels = parse_kernel_list(kernels.stdout, case.target.get("kernel") or os.uname().release)
    snaps = probes.run(["snap", "list", "--all"], timeout=15)
    if snaps.ok:
        for row in parse_disabled_snaps(snaps.stdout):
            row["size"] = file_size(fs, f"/var/lib/snapd/snaps/{row['name']}_{row['revision']}.snap") or 0
            seen.snaps.append(row)
        if seen.snaps:
            found.append(f"{len(seen.snaps)} disabled snap revisions ({human(sum(r['size'] for r in seen.snaps))})")
    seen.core_dumps = folder_size(fs, "/var/lib/systemd/coredump")
    if seen.core_dumps:
        found.append(f"core dumps {human(seen.core_dumps)}")
    if fs.exists("/var/log"):
        _, _, seen.var_log = biggest(fs, "/var/log", SMALL_SCAN_SECONDS)
        seen.var_log = [(path, size) for path, size in seen.var_log if "/journal/" not in path][:5]
        if seen.var_log:
            found.append("big logs: " + ", ".join(f"{path} {human(size)}" for path, size in seen.var_log[:3]))
    seen.docker = fs.exists("/var/lib/docker")
    case.check("system_space", "system caches and logs measured", CONFIRMED if found else INCONCLUSIVE,
               "; ".join(found) or "none measured",
               "journalctl --disk-usage; apt-get -s autoremove; snap list --all; /var/cache/apt/archives; "
               "/var/lib/systemd/coredump; /var/log")


def _user(case: Case, fs: probes.Fs, seen: Observations) -> None:
    home = seen.home.rstrip("/")
    seen.trash = folder_size(fs, f"{home}/.local/share/Trash")
    seen.user_cache = folder_size(fs, f"{home}/.cache")
    parts = [f"{what} {human(size)}" for what, size in (("trash", seen.trash), ("~/.cache", seen.user_cache))
             if size]
    case.check("user_space", "the user's trash and cache measured (user files: listed, never deleted)",
               CONFIRMED, "; ".join(parts) or "empty or absent", f"{home}/.local/share/Trash; {home}/.cache")


def home_share(seen: Observations) -> tuple[str, int]:
    """(the first-level folder holding the home, its bytes) on the target file system ("" when not there)."""
    if not seen.on_target(seen.home):
        return "", 0
    mount = seen.target["mount"].rstrip("/")
    first = Path(seen.home[len(mount):].lstrip("/")).parts[:1]
    name = first[0] if first else ""
    return name, next((size for child, size in seen.children if child == name), 0)
