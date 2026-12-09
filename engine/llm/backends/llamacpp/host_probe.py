"""
What the hardware detection of the llama.cpp backend may read on this computer (accelerators.py, builds.py): file
contents, folder listings, the PATH, the environment, the Windows display adapters (registry), the RAM, and the answer
of a read-only vendor tool (run: xpu-smi, nvidia-smi). Nothing is installed or downloaded. Tests give a fake with the
same methods (one per vendor and OS).
"""

from __future__ import annotations

import glob
import os
import platform
import shutil
import subprocess
from typing import Callable

MAX_READ = 4096                                  # bytes read from one sysfs / driver file
WINDOWS_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


class HostProbe:
    """The real computer."""

    def __init__(self, which: Callable[[str], str | None] = shutil.which):
        self.system = platform.system()          # Linux | Darwin | Windows
        self.machine = platform.machine().lower()  # x86_64 | amd64 | arm64 | aarch64
        self.env = dict(os.environ)
        self.which = which

    def read(self, path: str) -> str | None:
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                return handle.read(MAX_READ)
        except OSError:
            return None

    def listdir(self, path: str) -> list[str]:
        try:
            return sorted(os.listdir(os.path.expanduser(path)))
        except OSError:
            return []

    def exists(self, path: str) -> bool:
        return os.path.exists(os.path.expanduser(os.path.expandvars(path)))

    def executable(self, path: str) -> bool:
        path = os.path.expanduser(path)
        return os.path.isfile(path) and os.access(path, os.X_OK)

    def glob(self, pattern: str) -> list[str]:
        return sorted(glob.glob(os.path.expanduser(os.path.expandvars(pattern))))

    def windows_adapters(self) -> list[tuple[str, str]]:
        """(provider, description) of each display adapter in the registry; [] off Windows."""
        if self.system != "Windows":
            return []
        try:
            import winreg
        except ImportError:
            return []
        found: list[tuple[str, str]] = []
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINDOWS_DISPLAY_CLASS) as display:
                for index in range(winreg.QueryInfoKey(display)[0]):
                    name = winreg.EnumKey(display, index)
                    if not name.isdigit():
                        continue
                    try:
                        with winreg.OpenKey(display, name) as adapter:
                            provider = str(winreg.QueryValueEx(adapter, "ProviderName")[0])
                            description = str(winreg.QueryValueEx(adapter, "DriverDesc")[0])
                    except OSError:
                        continue
                    found.append((provider, description))
        except OSError:
            return []
        return found

    def run(self, args: list[str], timeout: float = 10.0) -> str | None:
        """stdout of a short read-only query tool (xpu-smi, nvidia-smi), None when it is missing or fails."""
        if not args or not self.which(args[0]):
            return None
        try:
            result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                    timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.decode(errors="replace") if result.returncode == 0 else None

    def ram_mb(self) -> tuple[int, int] | None:
        """(total, available) RAM in MB, None when not readable."""
        from engine.llm.residency.gpu_memory import query_ram_memory
        ram = query_ram_memory()
        return (ram["total_mb"], ram["available_mb"]) if ram.get("total_mb") else None
