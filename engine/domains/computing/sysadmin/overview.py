"""
sys_overview: the state of the computer at a glance — OS / distribution / kernel, uptime, CPU, memory and swap, load,
the processes using most CPU and memory now, the GPU, the system disk.

  Linux    /etc/os-release, /proc (uptime, cpuinfo, meminfo, loadavg), `top -b -n 2` (the SECOND frame: CPU use now,
           not since the process started), nvidia-smi or lspci for the GPU
  Windows  one PowerShell script (Win32_OperatingSystem, Win32_Processor, Win32_VideoController, two Get-Process
           samples 0.7 s apart for the CPU use now)
  macOS    sw_vers, sysctl, vm_stat, `top -l 2` (second sample), system_profiler for the GPU
psutil, when installed in CarlEgid's environment, gives memory and processes on every OS.

Thresholds are relative to this machine (share of its RAM, load per core): nothing is tuned for one PC.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import time
from typing import Any

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.report import Report

TOP_N = 8
RAM_HIGH = 0.90                  # share of RAM in use
SWAP_HIGH = 0.50                 # share of swap in use
LOAD_PER_CORE_HIGH = 1.5         # 1-minute load per logical CPU
PROCESS_CPU_HIGH = 80.0          # % of one core, sustained in the sample
PROCESS_RAM_HIGH = 0.30          # share of RAM held by one process
DISK_HIGH = 0.90


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def human_bytes(value: float | int | None) -> str:
    if value is None:
        return "?"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{value} B"


def human_duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def parse_os_release(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip():
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def parse_meminfo(text: str) -> dict[str, int]:
    """/proc/meminfo in bytes."""
    values = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name.strip()] = int(parts[0]) * (1024 if len(parts) > 1 and parts[1] == "kB" else 1)
    return values


def parse_cpuinfo_model(text: str) -> str:
    for line in text.splitlines():
        if line.lower().startswith(("model name", "hardware", "cpu model")):
            return line.partition(":")[2].strip()
    return ""


def _number(text: str) -> float:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return 0.0


def _size_kib(text: str) -> int:
    """A top memory column (KiB, or with a suffix m / g / t) in bytes."""
    text = text.strip().lower().replace(",", ".")
    factor = {"k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}.get(text[-1:], 0)
    if factor:
        return int(_number(text[:-1]) * factor)
    return int(_number(text) * 1024)


def parse_top_linux(text: str) -> list[dict[str, Any]]:
    """The LAST frame of `top -b -n 2` (procps-ng): pid, user, cpu %, mem %, rss bytes, command."""
    frames = re.split(r"(?m)^top - ", text)
    frame = frames[-1] if frames else text
    rows, header = [], None
    for line in frame.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "PID":
            header = parts
            continue
        if header is None or not parts[0].isdigit() or len(parts) < len(header):
            continue
        column = dict(zip(header, parts[:len(header) - 1] + [" ".join(parts[len(header) - 1:])]))
        rows.append({"pid": int(parts[0]), "user": column.get("USER", ""), "cpu": _number(column.get("%CPU", "0")),
                     "mem": _number(column.get("%MEM", "0")), "rss": _size_kib(column.get("RES", "0")),
                     "command": column.get("COMMAND", "")})
    return rows


def parse_top_macos(text: str) -> list[dict[str, Any]]:
    """The LAST sample of `top -l 2 -stats pid,command,cpu,mem,user`."""
    samples = re.split(r"(?m)^Processes: ", text)
    sample = samples[-1] if samples else text
    rows = []
    started = False
    for line in sample.splitlines():
        parts = line.split()
        if parts[:2] == ["PID", "COMMAND"]:
            started = True
            continue
        if not started or len(parts) < 5 or not parts[0].isdigit():
            continue
        mem = parts[-2]
        rows.append({"pid": int(parts[0]), "command": " ".join(parts[1:-3]), "cpu": _number(parts[-3]),
                     "rss": _size_macos(mem), "user": parts[-1], "mem": 0.0})
    return rows


def _size_macos(text: str) -> int:
    match = re.match(r"([\d.]+)([BKMGT])?", text.rstrip("+-"))
    if not match:
        return 0
    factor = {"B": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}.get(match.group(2) or "B", 1)
    return int(float(match.group(1)) * factor)


def parse_swapusage(text: str) -> tuple[int, int]:
    """macOS `sysctl vm.swapusage`: (total, used) bytes."""
    def value(name: str) -> int:
        match = re.search(rf"{name} = ([\d.]+)([KMG])", text)
        if not match:
            return 0
        return int(float(match.group(1)) * {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[match.group(2)])
    return value("total"), value("used")


def parse_boottime(text: str) -> float | None:
    """macOS `sysctl -n kern.boottime` ({ sec = 1700000000, usec = 0 } ...): the boot epoch."""
    match = re.search(r"sec = (\d+)", text)
    return float(match.group(1)) if match else None


def parse_nvidia_csv(text: str) -> list[str]:
    gpus = []
    for line in text.strip().splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) >= 5:
            gpus.append(f"{fields[0]}: {fields[1]}% busy, memory {fields[2]} / {fields[3]} MiB, {fields[4]} °C")
    return gpus


def parse_lspci_gpus(text: str) -> list[str]:
    return [line.split(": ", 1)[1].strip() for line in text.splitlines()
            if re.search(r"(VGA compatible controller|3D controller|Display controller):", line)]


# --------------------------------------------------------------------------- #
# Collection per OS
# --------------------------------------------------------------------------- #

def _memory_facts(report: Report, total: int, available: int, swap_total: int, swap_used: int) -> None:
    if total:
        used = total - available
        share = used / total
        report.fact(f"memory: {human_bytes(used)} used of {human_bytes(total)} ({share:.0%}), "
                    f"{human_bytes(available)} available")
        report.data["memory"] = {"total": total, "available": available, "used_share": round(share, 3)}
        if share >= RAM_HIGH:
            report.flag(f"memory almost full: {share:.0%} in use")
    if swap_total:
        swap_share = swap_used / swap_total
        report.fact(f"swap: {human_bytes(swap_used)} used of {human_bytes(swap_total)} ({swap_share:.0%})")
        report.data["swap"] = {"total": swap_total, "used": swap_used}
        if swap_share >= SWAP_HIGH:
            report.flag(f"heavy swapping: {swap_share:.0%} of the swap in use (the computer slows down)")
    elif total:
        report.fact("swap: none configured")


def _process_facts(report: Report, rows: list[dict[str, Any]], total_ram: int, cores: int) -> None:
    if not rows:
        return
    by_cpu = sorted(rows, key=lambda row: row["cpu"], reverse=True)[:TOP_N]
    by_ram = sorted(rows, key=lambda row: row["rss"], reverse=True)[:TOP_N]
    report.fact("top CPU now: " + ", ".join(f"{row['command']} (pid {row['pid']}, {row['cpu']:.0f}%)"
                                            for row in by_cpu))
    report.fact("top memory: " + ", ".join(f"{row['command']} (pid {row['pid']}, {human_bytes(row['rss'])})"
                                           for row in by_ram))
    report.data["processes"] = {"cpu": by_cpu, "memory": by_ram}
    for row in by_cpu:
        if row["cpu"] >= PROCESS_CPU_HIGH:
            report.flag(f"{row['command']} (pid {row['pid']}) uses {row['cpu']:.0f}% CPU"
                        + (f" (= {row['cpu'] / 100:.1f} of {cores} cores)" if cores else ""))
    for row in by_ram:
        if total_ram and row["rss"] >= PROCESS_RAM_HIGH * total_ram:
            report.flag(f"{row['command']} (pid {row['pid']}) holds {human_bytes(row['rss'])} "
                        f"({row['rss'] / total_ram:.0%} of the RAM)")


def _load_facts(report: Report, cores: int) -> None:
    try:
        load = os.getloadavg()
    except (OSError, AttributeError):
        return
    report.fact(f"load average (1 / 5 / 15 min): {load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f} on {cores} logical CPUs")
    report.data["load"] = list(load)
    if cores and load[0] / cores >= LOAD_PER_CORE_HIGH:
        report.flag(f"CPU overloaded: load {load[0]:.1f} for {cores} logical CPUs")


def _disk_fact(report: Report, root: str) -> None:
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return
    share = usage.used / usage.total if usage.total else 0
    report.fact(f"system disk {root}: {human_bytes(usage.free)} free of {human_bytes(usage.total)} ({share:.0%} used)")
    if share >= DISK_HIGH:
        report.flag(f"system disk {root} almost full ({share:.0%} used): see sys_disks")


def _psutil_rows() -> tuple[list[dict[str, Any]], tuple[int, int, int, int]] | None:
    try:
        import psutil
    except ImportError:
        return None
    processes = list(psutil.process_iter(["pid", "name", "username", "memory_info"]))
    for process in processes:
        try:
            process.cpu_percent(None)
        except Exception:
            pass
    time.sleep(0.5)
    rows = []
    for process in processes:
        try:
            info = process.info
            rows.append({"pid": info["pid"], "command": info["name"] or "?", "user": info.get("username") or "",
                         "cpu": process.cpu_percent(None), "rss": getattr(info.get("memory_info"), "rss", 0),
                         "mem": 0.0})
        except Exception:
            continue
    memory, swap = psutil.virtual_memory(), psutil.swap_memory()
    return rows, (memory.total, memory.available, swap.total, swap.used)


def _gpu_nvidia(report: Report) -> bool:
    if not commands.which("nvidia-smi"):
        return False
    result = commands.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                           "--format=csv,noheader,nounits"], timeout=10)
    if report.command(result, "NVIDIA GPU", "nvidia-smi") and result.ok:
        for gpu in parse_nvidia_csv(result.stdout):
            report.fact(f"GPU {gpu}")
        return True
    return False


def collect_linux(report: Report) -> None:
    release = parse_os_release(_read("/etc/os-release"))
    report.source("/etc/os-release, /proc/uptime, /proc/cpuinfo, /proc/meminfo, /proc/loadavg")
    report.fact(f"system: {release.get('PRETTY_NAME') or release.get('NAME') or 'Linux'}, kernel "
                f"{platform.release()} ({platform.machine()})")
    report.data["distro"] = {key: release.get(key, "") for key in ("ID", "ID_LIKE", "VERSION_ID", "NAME")}
    uptime = _read("/proc/uptime").split()
    if uptime:
        report.fact(f"uptime: {human_duration(_number(uptime[0]))}")
    cores = os.cpu_count() or 0
    model = parse_cpuinfo_model(_read("/proc/cpuinfo"))
    report.fact(f"CPU: {model or platform.processor() or '?'}, {cores} logical CPUs")
    sampled = _psutil_rows()
    if sampled:
        rows, (total, available, swap_total, swap_used) = sampled
        report.used("psutil")
    else:
        memory = parse_meminfo(_read("/proc/meminfo"))
        total, available = memory.get("MemTotal", 0), memory.get("MemAvailable", memory.get("MemFree", 0))
        swap_total, swap_used = memory.get("SwapTotal", 0), memory.get("SwapTotal", 0) - memory.get("SwapFree", 0)
        rows = []
        result = commands.run(["top", "-b", "-n", "2", "-d", "0.5", "-w", "512"], timeout=15)
        if report.command(result, "processes", "top"):
            rows = parse_top_linux(result.stdout)
    _memory_facts(report, total, available, swap_total, swap_used)
    _load_facts(report, cores)
    _process_facts(report, rows, total, cores)
    if not _gpu_nvidia(report) and commands.which("lspci"):
        result = commands.run(["lspci"], timeout=10)
        if report.command(result, "GPU", "lspci"):
            for gpu in parse_lspci_gpus(result.stdout):
                report.fact(f"GPU: {gpu}")
    _disk_fact(report, "/")


WINDOWS_SCRIPT = (
    "$os = Get-CimInstance Win32_OperatingSystem; $cpu = @(Get-CimInstance Win32_Processor); "
    "$a = Get-Process | Select-Object Id, CPU; Start-Sleep -Milliseconds 700; "
    "$b = Get-Process | Select-Object Id, ProcessName, CPU, WorkingSet64; $prev = @{}; "
    "foreach ($p in $a) { $prev[$p.Id] = $p.CPU }; "
    "$procs = foreach ($p in $b) { [pscustomobject]@{pid=$p.Id; command=$p.ProcessName; rss=$p.WorkingSet64; "
    "cpu=[math]::Round((($p.CPU - $prev[$p.Id]) / 0.7) * 100, 1)} }; "
    "[pscustomobject]@{caption=$os.Caption; version=$os.Version; build=$os.BuildNumber; "
    "uptime_s=[int]((Get-Date) - $os.LastBootUpTime).TotalSeconds; "
    "ram_total=[int64]$os.TotalVisibleMemorySize*1024; ram_free=[int64]$os.FreePhysicalMemory*1024; "
    "virtual_total=[int64]$os.TotalVirtualMemorySize*1024; virtual_free=[int64]$os.FreeVirtualMemory*1024; "
    "cpu_name=$cpu[0].Name; cores=($cpu | Measure-Object NumberOfLogicalProcessors -Sum).Sum; "
    "cpu_load=($cpu | Measure-Object LoadPercentage -Average).Average; "
    "gpus=@(Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name + ' (driver ' + $_.DriverVersion + ')' }); "
    "processes=@($procs)} | ConvertTo-Json -Depth 4 -Compress")


def parse_windows(text: str) -> dict[str, Any]:
    return json.loads(text.strip() or "{}")


def collect_windows(report: Report) -> None:
    result = commands.run_powershell(WINDOWS_SCRIPT, timeout=30)
    if not report.command(result, "system overview", "PowerShell (CIM / Get-Process)"):
        return
    try:
        info = parse_windows(result.stdout)
    except ValueError:
        report.skip("system overview", "unreadable PowerShell output")
        return
    report.fact(f"system: {info.get('caption', 'Windows')} {info.get('version', '')} (build {info.get('build', '?')})")
    report.fact(f"uptime: {human_duration(float(info.get('uptime_s') or 0))}")
    cores = int(info.get("cores") or os.cpu_count() or 0)
    report.fact(f"CPU: {info.get('cpu_name', '?')}, {cores} logical CPUs, {info.get('cpu_load', '?')}% busy now")
    if cores and float(info.get("cpu_load") or 0) >= 95:
        report.flag(f"CPU saturated: {info.get('cpu_load')}% busy")
    total, free = int(info.get("ram_total") or 0), int(info.get("ram_free") or 0)
    virtual_total, virtual_free = int(info.get("virtual_total") or 0), int(info.get("virtual_free") or 0)
    page_total = max(virtual_total - total, 0)
    page_used = max((virtual_total - virtual_free) - (total - free), 0)
    _memory_facts(report, total, free, page_total, min(page_used, page_total))
    rows = [{"pid": int(p.get("pid") or 0), "command": str(p.get("command") or "?"), "user": "",
             "cpu": float(p.get("cpu") or 0), "rss": int(p.get("rss") or 0), "mem": 0.0}
            for p in info.get("processes") or [] if isinstance(p, dict)]
    _process_facts(report, rows, total, cores)
    for gpu in info.get("gpus") or []:
        report.fact(f"GPU: {gpu}")
    _gpu_nvidia(report)
    _disk_fact(report, os.environ.get("SystemDrive", "C:") + "\\")


def collect_macos(report: Report) -> None:
    versions = commands.run(["sw_vers"], timeout=10)
    if report.command(versions, "macOS version", "sw_vers"):
        values = dict(line.split(":", 1) for line in versions.stdout.splitlines() if ":" in line)
        report.fact(f"system: {values.get('ProductName', 'macOS').strip()} {values.get('ProductVersion', '').strip()} "
                    f"(build {values.get('BuildVersion', '?').strip()}), kernel {platform.release()}")
    boot = commands.run(["sysctl", "-n", "kern.boottime"], timeout=10)
    if report.command(boot, "uptime", "sysctl"):
        epoch = parse_boottime(boot.stdout)
        if epoch:
            report.fact(f"uptime: {human_duration(time.time() - epoch)}")
    cores = os.cpu_count() or 0
    brand = commands.run(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=10)
    report.fact(f"CPU: {brand.stdout.strip() or platform.processor() or '?'}, {cores} logical CPUs")
    sampled = _psutil_rows()
    if sampled:
        rows, (total, available, swap_total, swap_used) = sampled
        report.used("psutil")
    else:
        memsize = commands.run(["sysctl", "-n", "hw.memsize"], timeout=10)
        total = int(memsize.stdout.strip() or 0) if memsize.stdout.strip().isdigit() else 0
        from engine.core.platform.os_support import parse_vm_stat

        vm = commands.run(["vm_stat"], timeout=10)
        report.command(vm, "memory", "vm_stat")
        available = parse_vm_stat(vm.stdout) or 0
        swap = commands.run(["sysctl", "vm.swapusage"], timeout=10)
        swap_total, swap_used = parse_swapusage(swap.stdout)
        rows = []
        result = commands.run(["top", "-l", "2", "-s", "1", "-o", "cpu", "-n", "20", "-stats",
                               "pid,command,cpu,mem,user"], timeout=20)
        if report.command(result, "processes", "top"):
            rows = parse_top_macos(result.stdout)
    _memory_facts(report, total, available, swap_total, swap_used)
    _load_facts(report, cores)
    _process_facts(report, rows, total, cores)
    gpus = commands.run(["system_profiler", "-json", "SPDisplaysDataType"], timeout=30)
    if report.command(gpus, "GPU", "system_profiler"):
        try:
            for item in json.loads(gpus.stdout).get("SPDisplaysDataType", []):
                report.fact(f"GPU: {item.get('sppci_model') or item.get('_name', '?')}")
        except ValueError:
            pass
    _disk_fact(report, "/")


def collect(os_name: str) -> Report:
    report = Report("sys_overview", os_name)
    {"windows": collect_windows, "macos": collect_macos}.get(os_name, collect_linux)(report)
    return report
