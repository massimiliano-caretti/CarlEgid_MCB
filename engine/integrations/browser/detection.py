"""
Which browser the browser agent can drive (never installs or downloads anything).

  1. the Python package `playwright` (found without importing it);
  2. the browser build THAT Playwright expects (its driver's browsers.json names a revision, e.g. 1243): the folders
     chromium-<rev> and chromium_headless_shell-<rev> downloaded by `python -m playwright install chromium`. Another
     build in the same cache (chromium-1248 left by a different Playwright) cannot be launched by this one, so it is
     not counted (before UNS-26 any chromium-* folder counted, and the launch failed with "Executable doesn't exist");
  3. otherwise the Google Chrome / Chromium / Edge / Brave installed on the system (headless_browser.find_browser),
     with a note that says why Playwright's own build is not used.

Availability.note is that sentence (empty when Playwright's own build is there): the browser pane and the browser
agent's status show it, so a missing build is never a silent failure.
"""

from __future__ import annotations

import glob
import importlib.util
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

INSTALL_HINT = ("pip install playwright  (then optionally: python -m playwright install chromium; "
                "an installed Google Chrome or Chromium is used otherwise)")
OWN_BUILD_HINT = "python -m playwright install chromium (a download: only with the owner's OK)"
_EXECUTABLES = ("chrome", "chrome.exe", "Chromium", "headless_shell", "chrome-headless-shell",
                "chrome-headless-shell.exe")


@dataclass
class Availability:
    ok: bool
    backend: str = ""
    executable: str | None = None      # None = Playwright's own downloaded browser
    reason: str = ""
    note: str = ""                     # why the system browser is used instead of Playwright's own build


def browser_roots() -> list[str]:
    """Where `python -m playwright install` puts its browsers (any OS layout)."""
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")]
    home = Path.home()
    if sys.platform == "darwin":
        roots.append(str(home / "Library" / "Caches" / "ms-playwright"))
    elif sys.platform.startswith("win"):
        roots.append(str(Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "ms-playwright"))
    else:
        roots.append(str(home / ".cache" / "ms-playwright"))
    return [root for root in roots if root and root != "0" and os.path.isdir(root)]


def playwright_browser_dirs() -> list[str]:
    """Every Chromium build in Playwright's caches, whichever Playwright downloaded it."""
    return [path for root in browser_roots() for path in sorted(glob.glob(os.path.join(root, "chromium*-*")))]


def expected_revision() -> str | None:
    """The Chromium revision the installed Playwright drives (its driver's browsers.json), None when unknown."""
    spec = importlib.util.find_spec("playwright")
    for location in (spec.submodule_search_locations or []) if spec else []:
        manifest = Path(location) / "driver" / "package" / "browsers.json"
        try:
            browsers = json.loads(manifest.read_text(encoding="utf-8")).get("browsers") or []
        except (OSError, ValueError):
            continue
        for entry in browsers:
            if isinstance(entry, dict) and entry.get("name") == "chromium" and entry.get("revision"):
                return str(entry["revision"])
    return None


def _complete(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "INSTALLATION_COMPLETE"))


def _executable_in(folder: str) -> str | None:
    for name in _EXECUTABLES:
        found = sorted(glob.glob(os.path.join(folder, "**", name), recursive=True))
        if found and os.access(found[0], os.X_OK):
            return found[0]
    return None


def own_build(revision: str | None) -> tuple[bool, str | None]:
    """(Playwright launches its own build as it is, the full build's program when only that one is there)."""
    if revision is None:                        # an unknown Playwright layout: trust any build, as before
        return bool(playwright_browser_dirs()), None
    def installed(name: str) -> str | None:
        return next((path for root in browser_roots() if _complete(path := os.path.join(root, name))), None)

    full, shell = installed(f"chromium-{revision}"), installed(f"chromium_headless_shell-{revision}")
    if full and shell:
        return True, None
    if full:
        return False, _executable_in(full)
    return False, None


def detect_backend() -> Availability:
    if importlib.util.find_spec("playwright") is None:
        return Availability(False, reason=f"the Python package playwright is not installed. Install it with: {INSTALL_HINT}")
    revision = expected_revision()
    ready, full_program = own_build(revision)
    if ready:
        return Availability(True, "playwright", None)
    others = ", ".join(os.path.basename(path) for path in playwright_browser_dirs()) or "none"
    missing = (f"Playwright's own browser build {revision} is not installed (builds found: {others}; to add it: "
               f"{OWN_BUILD_HINT})")
    if full_program:
        return Availability(True, "playwright", full_program,
                            note=f"Playwright's headless build {revision} is missing: its full build is used")
    from engine.tools.web.headless_browser import find_browser
    system = find_browser()
    if system:
        return Availability(True, "playwright", system, note=f"{missing}: the browser installed on this computer is "
                                                              f"used instead ({system})")
    return Availability(False, reason=f"{missing}, and no Google Chrome / Chromium is installed on this computer")


def display_available() -> bool:
    """A visible window can be shown (always on macOS/Windows; on Linux only inside a graphical session)."""
    if sys.platform == "darwin" or sys.platform.startswith("win"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
