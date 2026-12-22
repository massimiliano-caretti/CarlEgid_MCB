"""
Installs CarlEgid's own GNOME Shell extension (DESK-D1), which draws the desktop agent's ink and status bar above every
window on GNOME Wayland, click-through (integrations/gnome-shell/carlegid-overlay@carlegid; the engine's side is
engine/tools/desktop/overlay_gnome.py). For this user only: never with sudo, never into a system folder.

    python scripts/install/install_gnome_overlay.py              # build the zip from the repo folder, install, enable
    python scripts/install/install_gnome_overlay.py --uninstall  # disable and remove it
    python scripts/install/install_gnome_overlay.py --zip PATH   # only build the zip (nothing installed)

Steps: a zip of the extension's files (metadata.json, extension.js, protocol.js, LICENSE) in a temporary folder,
`gnome-extensions install --force` of it (into ~/.local/share/gnome-shell/extensions), then `gnome-extensions enable`
(where GNOME does not know the new extension yet, its uuid is added to org.gnome.shell enabled-extensions instead).
On Wayland GNOME Shell loads a new extension only at the next login: log out and in once. The overlay is used only
with desktop_agent.overlay on; without the extension nothing changes (the CarlEgid interface draws the ink).
"""

from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
UUID = "carlegid-overlay@carlegid"
SOURCE = ROOT / "integrations" / "gnome-shell" / UUID
FILES = ("metadata.json", "extension.js", "protocol.js", "LICENSE")
LOGIN_NOTE = ("On Wayland, GNOME Shell loads a new extension only after you log out and log in again. Then turn on "
              "desktop_agent.overlay in CarlEgid: the ink and the bar appear above every window.")

Runner = Callable[[list[str]], subprocess.CompletedProcess]


def run(command: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)


def build_zip(target: Path, source: Path = SOURCE) -> Path:
    """The extension's files, at the zip's root (what `gnome-extensions install` expects)."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(source / name, name)
    return target


def _enabled_list(runner: Runner) -> list[str] | None:
    done = runner(["gsettings", "get", "org.gnome.shell", "enabled-extensions"])
    if done.returncode != 0:
        return None
    text = done.stdout.strip().removeprefix("@as ")
    try:
        found = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return [str(item) for item in found] if isinstance(found, list) else None


def _gvariant(names: list[str]) -> str:
    return "[" + ", ".join("'" + name.replace("\\", "\\\\").replace("'", "\\'") + "'" for name in names) + "]"


def install(runner: Runner = run, say: Callable[[str], None] = print) -> int:
    if not shutil.which("gnome-extensions") and runner is run:
        say("gnome-extensions was not found: this is not a GNOME desktop (nothing installed).")
        return 1
    with tempfile.TemporaryDirectory(prefix="carlegid-overlay-") as folder:
        archive = build_zip(Path(folder) / f"{UUID}.shell-extension.zip")
        done = runner(["gnome-extensions", "install", "--force", str(archive)])
        if done.returncode != 0:
            say(f"gnome-extensions install failed: {(done.stderr or done.stdout).strip()}")
            return 1
    say(f"Installed {UUID} for this user.")
    done = runner(["gnome-extensions", "enable", UUID])
    if done.returncode != 0:                           # not loaded yet: enabled at the next login
        names = _enabled_list(runner)
        if names is None:
            say(f"Could not enable it now ({(done.stderr or done.stdout).strip()}): enable it in Extensions after "
                f"the next login.")
        elif UUID not in names:
            added = runner(["gsettings", "set", "org.gnome.shell", "enabled-extensions", _gvariant(names + [UUID])])
            say("Enabled for the next login." if added.returncode == 0 else
                "Could not enable it: enable it in Extensions after the next login.")
    else:
        say("Enabled.")
    disabled = runner(["gsettings", "get", "org.gnome.shell", "disable-user-extensions"])
    if disabled.returncode == 0 and disabled.stdout.strip() == "true":
        say("Note: user extensions are switched off in this session (Extensions > Use Extensions): turn them on.")
    say(LOGIN_NOTE)
    return 0


def uninstall(runner: Runner = run, say: Callable[[str], None] = print) -> int:
    runner(["gnome-extensions", "disable", UUID])
    done = runner(["gnome-extensions", "uninstall", UUID])
    names = _enabled_list(runner)
    if names is not None and UUID in names:
        runner(["gsettings", "set", "org.gnome.shell", "enabled-extensions",
                _gvariant([name for name in names if name != UUID])])
    if done.returncode != 0:
        folder = Path.home() / ".local" / "share" / "gnome-shell" / "extensions" / UUID
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder)
    say(f"Removed {UUID}. The CarlEgid interface draws the ink again; log out and in to unload it from GNOME Shell.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--uninstall", action="store_true", help="disable and remove the extension")
    parser.add_argument("--zip", type=Path, help="only build the extension's zip at this path")
    options = parser.parse_args(argv)
    if options.zip:
        print(build_zip(options.zip))
        return 0
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Refused: run it as your own user, never with sudo (the extension is installed for one user only).")
        return 2
    return uninstall() if options.uninstall else install()


if __name__ == "__main__":
    sys.exit(main())
