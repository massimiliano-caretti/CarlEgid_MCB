"""
Headless browser (Google Chrome / Chromium) used by the web tools.

  - capture_screenshot   takes a picture of a page as it is displayed (JavaScript sites too)
  - dump_rendered_dom    returns the HTML AFTER JavaScript has run
                         (many classified-ad/shop sites have no content in the initial HTML)
  - capture_page         both together (screenshot + rendered HTML, two runs in parallel):
                         view_webpage looks at the picture and saves the text of the page

Every call uses an isolated temporary profile: no access to the data of the
user's personal browser.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from engine.core.platform import spawn
from engine.core.platform.os_support import kill_tree
from engine.core.platform.program_paths import which

# Chromium-based browsers that print the rendered DOM / take screenshots headless (Edge and Brave are Chromium too)
BROWSER_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome",
                      "microsoft-edge", "microsoft-edge-stable", "msedge", "brave-browser")
DEFAULT_WINDOW = "1366,1600"
PAGE_SETTLE_MS = 9000
BROWSER_TIMEOUT_S = 75


def _installed_locations() -> list[Path]:
    """Where macOS and Windows install the browsers outside the PATH (a Linux package always puts them on it)."""
    mac = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
           Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
           Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
           Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser")]
    windows = []
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            windows += [Path(root, "Google", "Chrome", "Application", "chrome.exe"),
                        Path(root, "Microsoft", "Edge", "Application", "msedge.exe"),
                        Path(root, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")]
    return mac + windows


def find_browser() -> str | None:
    """A Chrome / Chromium / Edge / Brave program: on the PATH (and CarlEgid's program folders), then where the
    macOS and Windows installers put it."""
    found = next((path for path in map(which, BROWSER_CANDIDATES) if path), None)
    if found:
        return found
    return next((str(path) for path in _installed_locations() if path.is_file()), None)


def browser_language() -> str:
    """The Accept-Language of the headless pages: the system's locale (LANG / LC_ALL), else English."""
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(variable, "").split(".")[0]
        if value and value not in ("C", "POSIX"):
            return value.replace("_", "-")
    return "en-US"


def _bwrap_wanted(settings: Any = None) -> bool:
    """Chrome runs inside bubblewrap (Linux, bubblewrap working, safety.headless_browser_bwrap on)."""
    if not sys.platform.startswith("linux"):
        return False
    if settings is None:
        try:
            from engine.core.settings import get_settings
            settings = get_settings()
        except Exception:
            settings = None
    if not bool(getattr(getattr(settings, "safety", None), "headless_browser_bwrap", True)):
        return False
    from engine.sandbox.core import bwrap_works
    return bwrap_works()


def browser_command(browser: str, options: list[str], writable: list[Path | str], settings: Any = None) -> list[str]:
    """
    The command line of a headless browser run. Chrome's own sandbox is turned off (--no-sandbox) ONLY inside
    bubblewrap, which then isolates it instead: system read-only, HOME / /tmp / /run hidden (empty: no host socket,
    bus or /run/user; only the resolver file bound back), the secret-looking and host-IPC variables removed, only the
    profile and output folders writable, its own PID namespace, killed with CarlEgid. The network stays (it loads
    pages); the host's abstract sockets, reachable through it, are closed by the Landlock scope where the kernel has
    it. Without bubblewrap (Windows, macOS, a Linux without it) Chrome keeps its own sandbox.
    """
    if not _bwrap_wanted(settings):
        return [browser, *options]
    from engine.sandbox.core import bwrap_path
    from engine.sandbox.core.mounts import host_ipc_masks, unset_arguments
    from engine.sandbox.core.seccomp import launcher

    # bubblewrap under the Landlock scope (SBX-IPC-2: it shares the host's network, so no host abstract socket);
    # without the seccomp filter, as before (Chrome's own system calls)
    bwrap = launcher(bwrap_path(), enabled=False) or "bwrap"
    prefix = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    home = os.path.realpath(os.path.expanduser("~"))
    if home not in ("/", "/tmp"):
        prefix += ["--tmpfs", home]
    prefix += host_ipc_masks(network=True)
    for folder in dict.fromkeys(os.path.realpath(str(path)) for path in writable):
        prefix += ["--bind", folder, folder]
    prefix += ["--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session", *unset_arguments()]
    return [*prefix, browser, *options, "--no-sandbox", "--disable-dev-shm-usage"]


async def _run_browser(arguments: list[str]) -> tuple[int, bytes]:
    browser = find_browser()
    if not browser:
        raise RuntimeError("No Chrome/Chromium browser installed")
    if any(argument.startswith("-") for argument in arguments[-1:]):
        raise RuntimeError("invalid address")             # the address is the last argument, never an option
    if arguments and arguments[-1].lower().startswith(("http://", "https://")):
        from engine.security.guards.url_guard import url_problem

        # the owner's guard of the web tools here too (review 2026-10-29: fetch_webpage(render_javascript),
        # view_webpage and the presentation preview reached CarlEgid's own API and link-local addresses unchecked)
        problem = await url_problem(arguments[-1], allow_private=True)
        if problem:
            raise RuntimeError(problem)
    with tempfile.TemporaryDirectory(prefix="carlegid-chrome-", ignore_cleanup_errors=True) as profile:
        writable = [profile] + [Path(a.split("=", 1)[1]).parent for a in arguments if a.startswith("--screenshot=")]
        options = ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--mute-audio", "--no-first-run",
                   "--disable-extensions", f"--user-data-dir={profile}", f"--virtual-time-budget={PAGE_SETTLE_MS}",
                   f"--lang={browser_language()}", *arguments[:-1]]
        command = browser_command(browser, options, writable)
        # the address stays the last argument (after the bubblewrap-only options)
        process = await spawn.start(            # off the loop (PERF1): no uvloop fork of the whole engine
            *command, arguments[-1],
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout=BROWSER_TIMEOUT_S)
        except BaseException as exc:             # time limit, or the turn stopped: the renderers go too
            try:
                kill_tree(process.pid)
            except (ProcessLookupError, PermissionError):
                pass
            await asyncio.shield(process.wait())     # no zombie processes before deleting the profile
            if isinstance(exc, asyncio.TimeoutError):
                raise RuntimeError("the headless browser did not answer in time") from None
            raise
    return process.returncode, output


async def capture_screenshot(url: str, target: Path, window: str = DEFAULT_WINDOW) -> Path:
    """Saves the screenshot of the page into `target` (PNG)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    code, _ = await _run_browser([f"--window-size={window}", f"--screenshot={target}", url])
    if code != 0 or not target.exists():
        raise RuntimeError("screenshot of the page failed")
    return target


async def dump_rendered_dom(url: str) -> str:
    """HTML of the page after the scripts have run."""
    code, output = await _run_browser(["--dump-dom", url])
    if code != 0:
        raise RuntimeError("reading the page with the browser failed")
    return output.decode(errors="replace")


async def capture_page(url: str, target: Path, window: str = DEFAULT_WINDOW) -> tuple[Path, str]:
    """
    Screenshot (into `target`) and rendered HTML of the page, taken by two headless runs in parallel.
    The screenshot is required (its error is raised); the HTML is "" when its dump fails.
    """
    shot, html = await asyncio.gather(capture_screenshot(url, target, window), dump_rendered_dom(url),
                                      return_exceptions=True)
    if isinstance(shot, BaseException):
        raise shot
    return shot, html if isinstance(html, str) else ""
