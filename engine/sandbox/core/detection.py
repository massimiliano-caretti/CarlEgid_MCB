"""What isolation this computer offers: bubblewrap, a container runtime, systemd scopes; the status shown in Settings."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass

from engine.sandbox.core.profiles import PROFILE_OFF, PROFILE_TASK, logger, normalize_profile

_warned: set[str] = set()
_probe_cache: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Machine capabilities (probed once, cached)
# ---------------------------------------------------------------------------

def _warn_once(key: str, text: str) -> None:
    if key not in _warned:
        _warned.add(key)
        logger.warning(text)


def bwrap_path() -> str | None:
    return shutil.which("bwrap")


def bwrap_works() -> bool:
    """bubblewrap installed AND able to create the namespaces (restricted kernels refuse them)."""
    if "bwrap" not in _probe_cache:
        binary, works = bwrap_path(), False
        if binary and sys.platform.startswith("linux"):
            try:
                works = subprocess.run([binary, "--ro-bind", "/", "/", "--unshare-net", "--unshare-pid", "--proc", "/proc",
                                        "--dev", "/dev", "true"], capture_output=True, timeout=10).returncode == 0
            except (OSError, subprocess.SubprocessError):
                works = False
        _probe_cache["bwrap"] = works
    return _probe_cache["bwrap"]


# ---------------------------------------------------------------------------
# Why bubblewrap fails: AppArmor's restriction on unprivileged user namespaces (Ubuntu 23.10+)
# ---------------------------------------------------------------------------

# 1 = only programs with an AppArmor profile granting "userns" may create user namespaces. A program started from a
# confined desktop terminal (VS Code, GNOME Terminal) inherits a profile that allows it; the same bwrap started
# unconfined (desktop autostart, systemd user unit) is refused.
USERNS_SYSCTL = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
APPARMOR_PROFILE_PATH = "/etc/apparmor.d/bwrap"


def read_sysctl(path: Path) -> str | None:
    """The value of a /proc/sys entry, None when it does not exist or cannot be read (tests patch this reader)."""
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None


def apparmor_restricts_userns() -> bool:
    """The kernel lets only AppArmor-profiled programs create unprivileged user namespaces."""
    return sys.platform.startswith("linux") and read_sysctl(USERNS_SYSCTL) == "1"


def bwrap_failure() -> str:
    """
    Why bubblewrap cannot isolate: "" (it works), "missing" (not installed / not Linux), "apparmor" (installed, refused
    by the AppArmor user-namespace restriction), "namespaces" (installed, refused for another reason).
    """
    if bwrap_works():
        return ""
    if bwrap_path() is None or not sys.platform.startswith("linux"):
        return "missing"
    return "apparmor" if apparmor_restricts_userns() else "namespaces"


def apparmor_bwrap_profile(binary: str | None = None) -> str:
    """The AppArmor profile that lets bwrap create user namespaces (the one Ubuntu documents for bwrap)."""
    target = os.path.realpath(binary or bwrap_path() or "/usr/bin/bwrap")
    return ("abi <abi/4.0>,\n"
            "include <tunables/global>\n\n"
            f"profile bwrap {target} flags=(unconfined) {{\n"
            "  userns,\n\n"
            "  include if exists <local/bwrap>\n"
            "}\n")


def apparmor_fix_command(binary: str | None = None) -> str:
    """The one-time fix to copy (shown, never run): write the profile, load it. The engine needs a restart afterwards."""
    return (f"sudo tee {APPARMOR_PROFILE_PATH} >/dev/null <<'EOF'\n{apparmor_bwrap_profile(binary)}EOF\n"
            f"sudo apparmor_parser -r {APPARMOR_PROFILE_PATH}")


def namespaces_warning(reason: str | None = None) -> str:
    """The English log line for a bubblewrap that is installed but cannot create namespaces."""
    reason = reason if reason is not None else bwrap_failure()
    if reason == "apparmor":
        return ("bubblewrap cannot create namespaces: AppArmor restricts unprivileged user namespaces "
                f"(kernel.apparmor_restrict_unprivileged_userns = 1), so the agent's code runs without file system "
                f"isolation (resource limits only). One-time fix: an AppArmor profile for bwrap in {APPARMOR_PROFILE_PATH}, "
                f"then restart the engine:\n{apparmor_fix_command()}\n(alternatively install podman and pull the "
                "sandbox image: `carlegid doctor` shows the command)")
    return ("bubblewrap cannot create namespaces here: the agent's code runs without file system isolation "
            "(resource limits only)")


def log_degraded_isolation(agent: Any = None) -> str:
    """
    At engine start-up: when the sandbox is on but only the resource limits can apply, say why ONCE (the same
    warn-once keys the first sandboxed run uses, so the run does not repeat it). Returns the reason ("" when isolated).
    """
    if agent is not None and normalize_profile(getattr(agent, "sandbox", PROFILE_TASK)) == PROFILE_OFF:
        return ""
    if isolation_available(agent):
        return ""
    reason = bwrap_failure()
    if reason == "missing":
        _warn_once("bwrap-missing", "bubblewrap not installed: the agent's code runs without file system isolation "
                                    f"(resource limits only). Install it: {install_hint()}")
    elif reason:
        _warn_once("bwrap-broken", namespaces_warning(reason))
    return reason


# ---------------------------------------------------------------------------
# Container backend (Podman / Docker): agent.sandbox_backend, container.py
# ---------------------------------------------------------------------------

CONTAINER_RUNTIMES = ("podman", "docker")         # podman first: rootless, no daemon running as root


def container_runtime() -> str | None:
    """The first container program installed (podman, then docker), or None."""
    for name in CONTAINER_RUNTIMES:
        path = shutil.which(name)
        if path:
            return path
    return None


def container_ready(agent: Any = None) -> bool:
    """
    The container FALLBACK of the bubblewrap backend can isolate here: enabled (sandbox_container auto), an engine
    installed (agent.sandbox_container_engine, podman first) and the configured image ALREADY on the computer
    (`image inspect`; a run never pulls: container.pull_image is the user's explicit first-use step).
    """
    if str(getattr(agent, "sandbox_container", "auto") or "auto").lower() == "off":
        return False
    from engine.sandbox.core.container import engine_for, image_of, image_present

    return image_present(engine_for(agent), image_of(agent))


def isolation_available(agent: Any = None) -> bool:
    """Some backend isolates the agent's code on this computer (agent.sandbox_backend: bubblewrap or a container)."""
    from engine.sandbox.core.container import USE_BUBBLEWRAP, USE_CONTAINER, select_backend

    return select_backend(agent)[0] in (USE_BUBBLEWRAP, USE_CONTAINER)


def runs_unisolated(agent: Any = None) -> bool:
    """The task profile would run the agent's code with resource limits only (not isolated, and not refused)."""
    from engine.sandbox.core.container import USE_NONE, select_backend

    return select_backend(agent)[0] == USE_NONE


# systemd-run (from 254) replaces ${NAME} and $$ in the command it is given, before any shell reads it, a scope included:
# `for f in *.py; do wc -l "${f}"; done` lost its variable, a file written with cat <<'EOF' its `${...}`, and
# `rm -r "${dir}/old"` was `rm -r "/old"` (found 2026-12-26 by scripts/bench/perfect_model.py). Older versions run the
# command as it is and do not know the option.
LITERAL_COMMAND = "--expand-environment=no"
SCOPE_PROBE = "x='a b'; test \"${x}\" = 'a b' && test \"$$\" -gt 0"


def systemd_scope_works() -> bool:
    """A systemd user session that can create scopes with memory and task limits (cgroup v2 delegation), and that runs
    a command exactly as given with systemd_scope_options()."""
    if "systemd" not in _probe_cache:
        works = False
        binary = shutil.which("systemd-run")
        if binary and sys.platform.startswith("linux") and os.environ.get("XDG_RUNTIME_DIR"):
            for options in ([LITERAL_COMMAND], []):
                try:
                    works = subprocess.run([binary, "--user", "--scope", "--quiet", *options, "-p", "MemoryMax=1G", "-p",
                                            "TasksMax=64", "--", "/bin/sh", "-c", SCOPE_PROBE],
                                           capture_output=True, timeout=10).returncode == 0
                except (OSError, subprocess.SubprocessError):
                    works = False
                if works:
                    _probe_cache["systemd_options"] = options
                    break
        _probe_cache["systemd"] = works
    return _probe_cache["systemd"]


def systemd_scope_options() -> list[str]:
    """What systemd-run needs here to leave the command alone (known after systemd_scope_works)."""
    return list(_probe_cache.get("systemd_options", [LITERAL_COMMAND]))


def total_memory_mb() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**20)
    except (ValueError, OSError, AttributeError):
        from engine.core.platform.os_support import memory_mb

        found = memory_mb()                                     # Windows: no sysconf
        return found[0] if found else 8192


def install_hint() -> str:
    """How to install bubblewrap on this system (empty when it cannot exist here)."""
    if not sys.platform.startswith("linux"):
        return ""
    distro = ""
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8")
        distro = " ".join(re.findall(r"^ID(?:_LIKE)?=\"?([^\"\n]+)", text, re.MULTILINE))
    except OSError:
        pass
    for keys, command in ((("debian", "ubuntu"), "sudo apt install bubblewrap"), (("fedora", "rhel", "centos"), "sudo dnf install bubblewrap"),
                          (("arch",), "sudo pacman -S bubblewrap"), (("suse",), "sudo zypper install bubblewrap"),
                          (("alpine",), "sudo apk add bubblewrap"), (("nixos",), "nix-env -iA nixpkgs.bubblewrap")):
        if any(key in distro for key in keys):
            return command
    return "install the 'bubblewrap' package of your distribution"


def sandbox_status(settings: Any = None) -> dict[str, Any]:
    """What the sandbox can do on this machine (Settings shows the warning and the install hint; the doctor too)."""
    from engine.sandbox.core.container import (BACKEND_BUBBLEWRAP, USE_BUBBLEWRAP, USE_CONTAINER, USE_NONE, USE_REFUSED,
                                               container_status, select_backend)

    profile = normalize_profile(getattr(settings, "sandbox", PROFILE_TASK)) if settings is not None else PROFILE_TASK
    use, refusal = select_backend(settings) if profile != PROFILE_OFF else (USE_NONE, "")
    container = container_status(settings)
    runtime = container["runtime"]
    status = {
        "profile": profile, "bubblewrap": bool(bwrap_path()), "isolation": use in (USE_BUBBLEWRAP, USE_CONTAINER),
        "systemd_scope": systemd_scope_works(), "prlimit": bool(shutil.which("prlimit")), "platform": sys.platform,
        "warning": "", "install_hint": "", "backend_setting": container["backend_setting"],
        "backend": {USE_BUBBLEWRAP: "bubblewrap", USE_CONTAINER: "container", USE_REFUSED: "refused"}.get(use, "none"),
        "container": {**container, "ready": use == USE_CONTAINER,
                      "enabled": str(getattr(settings, "sandbox_container", "auto") or "auto").lower() != "off"},
    }
    if profile == PROFILE_OFF:
        return status
    if use in (USE_NONE, USE_REFUSED) and runtime and container["image"] and not container["image_present"] \
            and (status["container"]["enabled"] or container["backend_setting"] != BACKEND_BUBBLEWRAP):
        status["container"]["hint"] = f"{runtime} pull {container['image']}"     # shown, never run by itself
        status["container"]["pull_offer"] = True                    # Settings: "Download the sandbox image" (the user's click)
    if use == USE_CONTAINER:
        if container["backend_setting"] == BACKEND_BUBBLEWRAP:
            status["warning"] = (f"bubblewrap is not available: the agent's code runs in a {runtime} container "
                                 "(isolated; the project and the toolchains are mounted at their paths)")
        return status
    if use == USE_REFUSED:
        from engine.core.i18n import msg

        status["warning_code"], status["refusal"] = "container_refused", refusal
        status["warning"] = msg("The container sandbox is selected but not ready (no Podman / Docker, or its image is "
                                "not downloaded yet): the agent's commands are refused until it is.")
        return status
    if use == USE_BUBBLEWRAP:
        return status
    reason = bwrap_failure()
    missing = reason == "missing"
    status["install_hint"] = install_hint() if missing else ""
    status["warning_code"] = reason
    status["warning"] = ("bubblewrap is not available: the agent's code runs with resource limits only (no file "
                         "system or network isolation)") if missing \
        else "bubblewrap cannot create namespaces on this system: the agent's code runs with resource limits only"
    if reason == "apparmor":
        status["warning"] = ("bubblewrap cannot create namespaces: AppArmor restricts unprivileged user namespaces "
                             "(kernel.apparmor_restrict_unprivileged_userns = 1); the agent's code runs with resource "
                             "limits only")
        status["fix_hint"] = apparmor_fix_command()              # shown, never run; restart the engine afterwards
    return status


def apparmor_doctor_detail(container_hint: str) -> str:
    """The doctor's text when AppArmor keeps bubblewrap from creating namespaces (Ubuntu 23.10+, unconfined start)."""
    from engine.core.i18n import msg

    return (msg("bubblewrap cannot create namespaces: AppArmor restricts unprivileged user namespaces "
                "(kernel.apparmor_restrict_unprivileged_userns = 1), so the agent's code runs with resource limits "
                "only. Fix it once with an AppArmor profile for bwrap (the commands below, they need sudo), then "
                "restart the engine. Alternative: isolate with a container, run {command} once.", command=container_hint)
            if container_hint else
            msg("bubblewrap cannot create namespaces: AppArmor restricts unprivileged user namespaces "
                "(kernel.apparmor_restrict_unprivileged_userns = 1), so the agent's code runs with resource limits "
                "only. Fix it once with an AppArmor profile for bwrap (the commands below, they need sudo), then "
                "restart the engine. Alternative: install podman and pull the sandbox image."))
