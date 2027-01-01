"""
What the operating system says about one model load (RT-5), read cheaply and never written: the page-cache residency
of the weights files, a process's disk reads and major page faults, the machine's free memory and memory stalls.
Pure readers over /proc and two system calls; every reader returns None (or leaves a field out) when the fact cannot
be read, never a guess. load_profile.py puts them together per load.

  residency(paths)   the share of the weights already in the page cache, SAMPLED: WINDOWS windows of WINDOW_BYTES
                     spread evenly over each file, each file's share weighted by its size (cost bounded whatever the
                     size: 1.0-2.3 ms for a cached 17.8 GB GGUF on NTFS3 against 96 ms for the whole range, measured
                     2026-12-18; mincore 5.5 ms). cachestat(2)
                     (Linux 6.5+) also counts the pages that were cached and EVICTED since (memory pressure took the
                     weights out); without it mincore(2) over a read-only mapping of the window (nothing is read: a
                     mapping never touched faults no page in). Windows only ask, they never read data.
  process(pids)      read_bytes / rchar of /proc/<pid>/io and majflt of /proc/<pid>/stat, summed over the pids (a
                     server that runs in several processes: vLLM's engine core). A pid that is gone counts nothing.
  group(pgid)        the pids of a process group (a server started in its own session: its children)
  memory()           MemAvailable, SwapFree and the memory pressure stall totals (/proc/pressure/memory "some" and
                     "full", microseconds; their difference over a load is the time the load's tasks stalled on
                     memory)

The window count and size are module constants so a test can check the bound; `root` points the readers to a fake
/proc tree in tests.
"""

from __future__ import annotations

import ctypes
import os
import platform
import time
from dataclasses import dataclass
from typing import Iterable

WINDOWS = 64                              # sampled windows per file
WINDOW_BYTES = 2 << 20                    # 2 MiB each: at most 128 MiB of page state asked per file
CACHESTAT = {"x86_64": 451, "aarch64": 451, "arm64": 451}   # the syscall number (the generic table since 6.5)
PROT_READ, MAP_SHARED = 1, 1
PROC = "/proc"


class _Range(ctypes.Structure):
    _fields_ = [("off", ctypes.c_uint64), ("len", ctypes.c_uint64)]


class _Stat(ctypes.Structure):
    _fields_ = [("cache", ctypes.c_uint64), ("dirty", ctypes.c_uint64), ("writeback", ctypes.c_uint64),
                ("evicted", ctypes.c_uint64), ("recently_evicted", ctypes.c_uint64)]


_LIBC: list = []                          # the C library, loaded at the first residency question
_NO_CACHESTAT: list = []                  # set once cachestat answered ENOSYS: mincore from then on


def _libc():
    if not _LIBC:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.mmap.restype = ctypes.c_void_p
        libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              ctypes.c_long]
        libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p]
        _LIBC.append(libc)
    return _LIBC[0]


@dataclass
class Residency:
    """The sampled page-cache state of some weights files."""
    files: int = 0
    bytes: int = 0                        # their whole size
    sampled_bytes: int = 0                # how much of them the windows covered
    cached_share: float | None = None     # share of the sampled pages in the page cache (None: not readable)
    evicted_share: float | None = None    # share of the sampled pages cached once and evicted since (cachestat only)
    method: str = "none"                  # cachestat | mincore | none
    cost_us: float = 0.0                  # what asking cost

    def to_dict(self) -> dict:
        return {"files": self.files, "bytes": self.bytes, "sampled_bytes": self.sampled_bytes,
                "cached_share": None if self.cached_share is None else round(self.cached_share, 4),
                "evicted_share": None if self.evicted_share is None else round(self.evicted_share, 4),
                "method": self.method, "cost_us": round(self.cost_us, 1)}


def windows(size: int, count: int = WINDOWS, width: int = WINDOW_BYTES) -> list[tuple[int, int]]:
    """(offset, length) of the sampled windows of a file of `size` bytes: evenly spread, at most `count`, covering
    the whole file when it is smaller than count * width."""
    if size <= 0:
        return []
    if size <= count * width:
        return [(offset, min(width, size - offset)) for offset in range(0, size, width)]
    step = (size - width) // max(1, count - 1)
    page = 4096
    return [((index * step) // page * page, width) for index in range(count)]


def _cachestat(fd: int, offset: int, length: int) -> tuple[int, int] | None:
    """(cached pages, evicted pages) of a range, None when the kernel has no cachestat."""
    number = CACHESTAT.get(platform.machine())
    if number is None or _NO_CACHESTAT:
        return None
    span, stat = _Range(offset, length), _Stat()
    if _libc().syscall(number, fd, ctypes.byref(span), ctypes.byref(stat), 0) != 0:
        if ctypes.get_errno() in (38, 22):          # ENOSYS / EINVAL: never asked again
            _NO_CACHESTAT.append(True)
        return None
    return int(stat.cache), int(stat.evicted)


def _mincore(fd: int, offset: int, length: int, page: int) -> int | None:
    """Cached pages of a range from a read-only mapping of it (never touched: nothing is read)."""
    libc = _libc()
    address = libc.mmap(None, length, PROT_READ, MAP_SHARED, fd, offset)
    if address in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        pages = (length + page - 1) // page
        vector = ctypes.create_string_buffer(pages)
        if libc.mincore(address, length, vector) != 0:
            return None
        return pages - vector.raw[:pages].count(0)         # the other bits are reserved (always 0 today)
    finally:
        libc.munmap(address, length)


def _file_state(fd: int, size: int, page: int, use_cachestat: bool) -> tuple[int, int, int, int, set[str]]:
    """(sampled pages, cached, evicted, sampled bytes, methods) of one open file's windows."""
    pages_seen = cached = evicted = sampled = 0
    methods: set[str] = set()
    for offset, length in windows(size):
        pages = (length + page - 1) // page
        state = _cachestat(fd, offset, length) if use_cachestat else None
        if state is not None:
            cached += min(pages, state[0])
            evicted += min(pages, state[1])
            methods.add("cachestat")
        else:
            hits = _mincore(fd, offset, length, page)
            if hits is None:
                continue
            cached += hits
            methods.add("mincore")
        pages_seen += pages
        sampled += length
    return pages_seen, cached, evicted, sampled, methods


def residency(paths: Iterable[str], *, use_cachestat: bool = True) -> Residency:
    """The sampled page-cache residency of the files (see the module docstring): each file's sampled share weighted
    by its size, so a big model and its small draft count as the bytes they are."""
    began, found = time.perf_counter(), Residency()
    page = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
    cached_bytes = evicted_bytes = weighed = 0.0
    methods: set[str] = set()
    for path in dict.fromkeys(str(p) for p in paths if p):
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            size = os.fstat(fd).st_size
            found.files += 1
            found.bytes += size
            pages, cached, evicted, sampled, used = _file_state(fd, size, page, use_cachestat)
        except OSError:
            continue
        finally:
            os.close(fd)
        if pages:
            cached_bytes += size * cached / pages
            evicted_bytes += size * evicted / pages
            weighed += size
            found.sampled_bytes += sampled
            methods |= used
    if weighed:
        found.cached_share = cached_bytes / weighed
        found.evicted_share = evicted_bytes / weighed if methods == {"cachestat"} else None
        found.method = "+".join(sorted(methods))
    found.cost_us = (time.perf_counter() - began) * 1e6
    return found


# --------------------------------------------------------------------------- the process and the machine
def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def process(pids: Iterable[int], root: str = PROC) -> dict[str, int] | None:
    """{read_bytes, rchar, majflt} summed over the pids still running (None: none of them readable)."""
    totals, seen = {"read_bytes": 0, "rchar": 0, "majflt": 0}, False
    for pid in pids:
        io, stat = _read(f"{root}/{pid}/io"), _read(f"{root}/{pid}/stat")
        if not io and not stat:
            continue
        seen = True
        for line in io.splitlines():
            name, _, value = line.partition(":")
            if name in ("read_bytes", "rchar") and value.strip().isdigit():
                totals[name] += int(value)
        fields = stat[stat.rfind(")") + 2:].split() if ")" in stat else []
        if len(fields) > 9 and fields[9].isdigit():
            totals["majflt"] += int(fields[9])
    return totals if seen else None


def group(pgid: int, root: str = PROC) -> list[int]:
    """The pids of process group `pgid` (the leader first); [pgid] when /proc cannot be listed."""
    try:
        names = os.listdir(root)
    except OSError:
        return [pgid]
    found = []
    for name in names:
        if not name.isdigit():
            continue
        stat = _read(f"{root}/{name}/stat")
        fields = stat[stat.rfind(")") + 2:].split() if ")" in stat else []
        if len(fields) > 2 and fields[2] == str(pgid):
            found.append(int(name))
    return sorted(found, key=lambda pid: pid != pgid) or [pgid]


def memory(root: str = PROC) -> dict[str, float | None]:
    """MemAvailable and SwapFree (MiB) and the memory stall totals (s) of /proc/pressure/memory (None: unreadable)."""
    info: dict[str, float | None] = {"available_mb": None, "swap_free_mb": None, "stall_some_s": None,
                                     "stall_full_s": None, "pressure_avg10": None}
    for line in _read(f"{root}/meminfo").splitlines():
        name, _, value = line.partition(":")
        parts = value.split()
        if parts and parts[0].isdigit():
            if name == "MemAvailable":
                info["available_mb"] = int(parts[0]) / 1024
            elif name == "SwapFree":
                info["swap_free_mb"] = int(parts[0]) / 1024
    for line in _read(f"{root}/pressure/memory").splitlines():
        kind, *pairs = line.split()
        values = dict(pair.split("=", 1) for pair in pairs if "=" in pair)
        try:
            if kind in ("some", "full") and "total" in values:
                info[f"stall_{kind}_s"] = int(values["total"]) / 1e6
            if kind == "some" and "avg10" in values:
                info["pressure_avg10"] = float(values["avg10"])
        except ValueError:
            continue
    return info


__all__ = ["Residency", "WINDOWS", "WINDOW_BYTES", "group", "memory", "process", "residency", "windows"]
