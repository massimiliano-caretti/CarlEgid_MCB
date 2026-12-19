"""
Which machine a case is about: the computer the ENGINE runs on (every check of a case runs there), described from
facts only. Distribution and release from /etc/os-release, the native architecture, the running kernel, a desktop
session or a server, and the contexts that change what a check can see: a container, a virtual machine, a remote
(SSH) session, CarlEgid itself confined in a snap / flatpak, an interface on another machine (the VS Code panel has
no camera of its own).

A browser on another machine is a different host: its camera is not this computer's, so no check here can speak for
it (`remote_client`). The engine cannot always tell where the browser runs; when the facts leave it open, the case
says which single check on the browser's machine settles it.
"""

from __future__ import annotations

import os
import platform
import shlex
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import probes

LTS_RELEASES = {"20.04", "22.04", "24.04", "26.04"}


@dataclass
class HostProfile:
    label: str = "this computer"
    distro: str = ""                     # os-release ID (ubuntu, debian, fedora, arch, opensuse-leap...)
    like: list[str] = field(default_factory=list)          # ID_LIKE
    release: str = ""                    # VERSION_ID
    codename: str = ""                   # VERSION_CODENAME (noble...)
    pretty: str = ""
    lts: bool = False
    arch: str = ""                       # dpkg / rpm architecture when known, else the machine's
    kernel: str = ""
    session: str = ""                    # wayland | x11 | tty | none
    desktop: str = ""                    # XDG_CURRENT_DESKTOP
    server: bool = False                 # no graphical session for the engine's user
    virtualization: str = ""             # systemd-detect-virt: none, kvm, docker...
    container: bool = False
    remote_session: bool = False         # the engine was started over SSH
    confined: str = ""                   # snap | flatpak: CarlEgid itself runs confined
    client: str = ""                     # the interface of the turn ("vscode": no camera of its own)
    remote_client: bool | None = None    # the browser runs on another machine (None = unknown)
    boot_id: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def family(self) -> str:
        return family_of(self.distro, self.like)


def family_of(distro: str, like: list[str] | tuple[str, ...] = ()) -> str:
    """The adapter of a distribution: debian (Ubuntu, Debian, Mint...), fedora, arch, suse, else its ID."""
    names = [distro, *like]
    for family, members in (("debian", ("ubuntu", "debian")), ("fedora", ("fedora", "rhel", "centos")),
                            ("arch", ("arch",)), ("suse", ("suse", "opensuse", "opensuse-leap",
                                                           "opensuse-tumbleweed", "sles"))):
        if any(name in members for name in names):
            return family
    return distro or "unknown"


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded files)
# --------------------------------------------------------------------------- #

def parse_os_release(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if not sep or not key or key.startswith("#"):
            continue
        try:
            words = shlex.split(value)
        except ValueError:
            words = [value.strip("\"'")]
        values[key] = words[0] if words else ""
    return values


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def profile(env: dict[str, str] | None = None, read: Callable[[str], str] = _read, client: str = "",
            remote_client: bool | None = None) -> HostProfile:
    """The engine's machine now (fixed reads and two local programs; nothing goes online)."""
    env = dict(os.environ if env is None else env)
    release = parse_os_release(read("/etc/os-release") or read("/usr/lib/os-release"))
    found = HostProfile(distro=release.get("ID", ""), like=release.get("ID_LIKE", "").split(),
                        release=release.get("VERSION_ID", ""), codename=release.get("VERSION_CODENAME", "")
                        or release.get("UBUNTU_CODENAME", ""), pretty=release.get("PRETTY_NAME", ""))
    found.lts = found.distro == "ubuntu" and found.release in LTS_RELEASES or "LTS" in release.get("VERSION", "")
    found.kernel = platform.release()
    found.arch = _arch()
    found.session = env.get("XDG_SESSION_TYPE") or ("wayland" if env.get("WAYLAND_DISPLAY") else
                                                     "x11" if env.get("DISPLAY") else "none")
    found.desktop = env.get("XDG_CURRENT_DESKTOP", "")
    found.server = found.session in ("none", "tty") and not found.desktop
    found.remote_session = bool(env.get("SSH_CONNECTION") or env.get("SSH_TTY"))
    found.confined = "snap" if env.get("SNAP_NAME") else "flatpak" if env.get("FLATPAK_ID") else ""
    found.container = bool(Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()
                           or env.get("container"))
    virt = probes.run(["systemd-detect-virt"], timeout=5)
    found.virtualization = virt.stdout.strip() if virt.stdout.strip() else ("none" if virt.code == 1 else "")
    found.container = found.container or found.virtualization in ("docker", "podman", "lxc", "lxc-libvirt",
                                                                  "systemd-nspawn", "openvz", "wsl")
    found.boot_id = read("/proc/sys/kernel/random/boot_id").strip()
    found.client, found.remote_client = client, remote_client
    found.label = " ".join(part for part in (found.pretty or found.distro, found.arch, f"kernel {found.kernel}")
                           if part).strip() or "this computer"
    return found


def _arch() -> str:
    """The package architecture (dpkg's amd64 / arm64...), else the machine's (x86_64...)."""
    if commands.which("dpkg"):
        result = probes.run(["dpkg", "--print-architecture"], timeout=5)
        if result.ok and result.stdout.strip():
            return result.stdout.strip()
    return platform.machine()
