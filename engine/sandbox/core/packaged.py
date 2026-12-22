"""
Packaged programs (Flatpak, AppImage) in the bubblewrap task sandbox.

Live 2026-12-22 (the KiCad flatpak and the OrcaSlicer AppImage installed 2026-12-19): both failed in every sandboxed
run, although both work from a terminal:

  - a Flatpak (its `flatpak run` launcher: the exports/bin/<app id> script, or a wrapper such as
    ~/.local/bin/kicad-cli = `exec flatpak run --command=kicad-cli org.kicad.KiCad "$@"`) makes a bubblewrap sandbox
    of its own, and bubblewrap cannot nest: "bwrap: Failed to make / slave: Operation not permitted";
  - an AppImage mounts itself with FUSE, and the sandbox has no /dev/fuse: "Cannot mount AppImage".

adapt(plan, command) gives the command to run instead (None: unchanged):

  Flatpak   only an app of FLATPAK_APPS (KiCad) and only from a launcher outside the run's writable folders: the
            run leaves bubblewrap (the limits wrapper stays: memory, processes, CPU, time) and Flatpak's own
            sandbox gets the plan's rules: none of the app's own folders (its [Context] filesystems are each turned
            off, the user's overrides included, plus host and home), only the plan's readable folders (read-only)
            and writable ones + the working folder; network off unless the plan has it (--unshare=network; a
            "limited" plan is offline here); no display, sound or session-bus sockets. A launcher's own options that
            would grant more (--filesystem, --socket, --share, --device, --talk-name...) are dropped.
  AppImage  the same bubblewrap run with APPIMAGE_EXTRACT_AND_RUN=1 (and NO_CLEANUP=1): the AppImage runtime
            unpacks itself into the run's /tmp, which is the chat's own (chat_tmp.py), and runs from there; the next
            run of the same chat finds it unpacked (0.5 s instead of 1.6 s for OrcaSlicer, ~640 MB; the chat's /tmp
            cap removes it like any other old entry).

Container and session runs are left as they are (a host program is not in the image), and so are runs without
bubblewrap (the program works there as it is).
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.sandbox.core.plan import SandboxPlan

MAX_LAUNCHER_BYTES = 8192           # a launcher script is a few lines: anything bigger is not read
APPIMAGE_MAGIC = b"AI\x02"          # type-2 AppImage: bytes 8-10 of the ELF file
LAUNCHER_LINE = re.compile(r"""^\s*(?:exec\s+)?(?P<flatpak>\S*flatpak)\s+run\s+(?P<args>.*?)\s*(?:"\$@"|\$@|"\$\*")\s*$""",
                           re.MULTILINE)
# Launcher options that would give the app more than the plan: dropped
GRANTS = ("--filesystem", "--share", "--socket", "--device", "--talk-name", "--system-talk-name", "--own-name",
          "--system-own-name", "--allow", "--persist", "--add-policy", "--devel")
# The only launcher options kept (which program of the app, which installation / branch / arch): anything else, such as
# --app-path / --usr-path (another folder mounted as /app or /usr), --env, --cwd or --runtime, is dropped
KEPT_OPTIONS = ("--command=", "--user", "--system", "--installation=", "--branch=", "--arch=")
SOCKETS_OFF = ("x11", "wayland", "fallback-x11", "pulseaudio", "session-bus", "system-bus", "ssh-auth", "pcsc", "cups",
               "gpg-agent")
PERMISSIONS_TIMEOUT_S = 15.0
APPIMAGE_ENV = {"APPIMAGE_EXTRACT_AND_RUN": "1", "NO_CLEANUP": "1"}
# The only Flatpak apps that leave bubblewrap for Flatpak's own sandbox: the programs CarlEgid itself reopens its files
# with (a reviewed list, changed in code only: never by a setting, a model or a run). Any other app id stays in
# bubblewrap, where `flatpak run` fails as before.
FLATPAK_APPS = frozenset({"org.kicad.KiCad"})

_permissions: dict[tuple[str, str], list[str]] = {}


def _resolved(program: str) -> Path | None:
    found = program if os.sep in program else shutil.which(program)
    if not found:
        return None
    try:
        return Path(os.path.realpath(found))
    except OSError:
        return None


def is_appimage(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            head = handle.read(11)
    except OSError:
        return False
    return head[:4] == b"\x7fELF" and head[8:11] == APPIMAGE_MAGIC


def flatpak_launch(command: list[str]) -> tuple[str, list[str], str, list[str]] | None:
    """
    (flatpak program, its run options, app id, the program's own arguments) when `command` starts a Flatpak app:
    `flatpak run [options] <app id> args...` itself, or a small launcher script whose line is
    `[exec] flatpak run [options] <app id> "$@"`. None for anything else.
    """
    if not command:
        return None
    path = _resolved(command[0])
    if path is None:
        return None
    if path.name == "flatpak":
        if len(command) < 3 or command[1] != "run":
            return None
        rest = command[2:]
        index = next((i for i, item in enumerate(rest) if not item.startswith("-")), None)
        if index is None:
            return None
        return str(path), rest[:index], rest[index], rest[index + 1:]
    try:
        if path.stat().st_size > MAX_LAUNCHER_BYTES:
            return None
        text = path.read_bytes()
    except OSError:
        return None
    if not text.startswith(b"#!"):
        return None
    match = LAUNCHER_LINE.search(text.decode("utf-8", "replace"))
    if match is None:
        return None
    try:
        words = shlex.split(match.group("args"))
    except ValueError:
        return None
    apps = [i for i, word in enumerate(words) if not word.startswith("-")]
    if len(apps) != 1 or apps[0] != len(words) - 1:          # exactly one app id, last: anything else is not read
        return None
    program = _resolved(match.group("flatpak")) or _resolved("flatpak")
    if program is None:
        return None
    return str(program), words[:-1], words[-1], command[1:]


def _installation(options: list[str]) -> str:
    for option in options:
        if option in ("--user", "--system") or option.startswith("--installation="):
            return option
    return ""


def app_filesystems(flatpak: str, app: str, installation: str = "") -> list[str]:
    """The filesystems the app may reach (its metadata + the overrides), from `flatpak info --show-permissions`."""
    key = (app, installation)
    if key not in _permissions:
        command = [flatpak, "info", *([installation] if installation else []), "--show-permissions", app]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=PERMISSIONS_TIMEOUT_S, check=False)
            text = done.stdout if done.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            text = ""
        _permissions[key] = parse_filesystems(text)
    return list(_permissions[key])


def parse_filesystems(text: str) -> list[str]:
    """The granted entries of the `filesystems=` line of a [Context] group (access suffix removed, negations left out)."""
    entries: list[str] = []
    group = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1]
        elif group == "Context" and line.startswith("filesystems="):
            for item in line.split("=", 1)[1].split(";"):
                item = item.strip()
                if item and not item.startswith("!"):
                    entries.append(re.sub(r":(?:ro|rw|create)$", "", item))
    return entries


def _paths(paths: list[str | Path]) -> list[str]:
    """
    Absolute, existing paths a Flatpak option can name, as bubblewrap would bind them, minus what holds or lies in a
    private place of HOME (keys, configuration, caches: program_binds.PRIVATE_PLACES; HOME, ~/.local, ~/.local/share
    themselves), and minus a path with ':' (it would read as an access mode).
    """
    from engine.sandbox.core.program_binds import CONTAINERS, PRIVATE_NAMES, PRIVATE_PLACES, _under

    home = Path(os.path.realpath(Path.home()))
    private = [Path(os.path.realpath(home / place)) for place in PRIVATE_PLACES]
    holders = [home / place if place else home for place in CONTAINERS]
    chosen: list[str] = []
    for item in paths:
        path = Path(os.path.realpath(str(item)))
        if ":" in str(path) or not path.exists() or any(part in PRIVATE_NAMES for part in path.parts):
            continue
        if any(_under(path, root) or _under(root, path) for root in private) or any(_under(h, path) for h in holders):
            continue
        if str(path) not in chosen:
            chosen.append(str(path))
    return chosen


def flatpak_argv(launch: tuple[str, list[str], str, list[str]], readable: list[str | Path],
                 writable: list[str | Path], network: bool, granted: list[str]) -> list[str]:
    """`flatpak run` with the plan's rules (see the module text) for the launch found by flatpak_launch()."""
    flatpak, options, app, arguments = launch
    kept = [option for option in options if option.startswith(KEPT_OPTIONS) and not option.startswith(GRANTS)]
    argv = [flatpak, "run", *kept, "--die-with-parent", "--nofilesystem=host", "--nofilesystem=home"]
    argv += [f"--nofilesystem={entry}" for entry in granted if entry not in ("host", "home")]
    argv += [f"--nosocket={socket}" for socket in SOCKETS_OFF]
    argv += ["--unshare=ipc"] + ([] if network else ["--unshare=network"])
    rw = _paths(writable)
    argv += [f"--filesystem={path}:ro" for path in _paths(readable) if path not in rw]
    argv += [f"--filesystem={path}" for path in rw]
    return [*argv, app, *arguments]


def limits_part(plan: "SandboxPlan") -> list[str] | None:
    """The limits wrapper at the head of a bubblewrap plan's prefix (systemd scope, prlimit); None: not such a plan."""
    from engine.sandbox.core import limits as limits_module

    if "bubblewrap" not in plan.mechanisms:
        return None
    wrapper, _ = limits_module.limits_prefix(plan.limits, plan.unit)
    return list(wrapper) if plan.prefix[:len(wrapper)] == wrapper and len(plan.prefix) > len(wrapper) else None


def adapt(plan: "SandboxPlan", command: list[str], workspace: Path | None,
          cwd: Path) -> tuple[list[str], dict[str, str]] | None:
    """(the full argv to run, extra environment) for a Flatpak or AppImage program in a bubblewrap plan; None = as is."""
    if not command or plan.container_engine or getattr(plan, "session", None) is not None:
        return None
    limits = limits_part(plan)
    if limits is None:
        return None
    path = _resolved(command[0])
    if path is None:
        return None
    if is_appimage(path):
        return plan.wrap(command), dict(APPIMAGE_ENV)
    launch = flatpak_launch(command)
    if launch is None or launch[2] not in FLATPAK_APPS:
        return None
    # A launcher the run itself could have written (its writable folders, the working folder) is never trusted
    places = [Path(os.path.realpath(str(item))) for item in (*plan.writable, *([workspace] if workspace else []), cwd)]
    if any(path == place or place in path.parents for place in places):
        return None
    granted = app_filesystems(launch[0], launch[2], _installation(launch[1]))
    writable = [*plan.writable, *([workspace] if workspace else []), cwd]
    network = bool(plan.network) and not plan.limited_hosts
    return [*limits, *flatpak_argv(launch, plan.readable, writable, network, granted)], {}
