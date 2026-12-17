"""
CarlEgid launcher for every operating system: `python -m engine.launch start | stop | open | status`.

It does what scripts/launch/start_carlegid.sh, stop_carlegid.sh and open_carlegid.sh do on Linux and macOS, in Python, so
Windows (and anyone without bash) has the same commands; the thin wrappers in scripts/launch/windows (.cmd / .ps1) and
scripts/launch/macos (.command) call it. The Linux .sh scripts stay as they are.

  start [--no-browser]  starts the engine (python -m engine.main) and the web interface (interface/serve_interface.py)
                        in the background, each with its PID in <data_dir>/run/<name>.pid and its log appended to
                        <data_dir>/logs/<name>.log; a process already running is left alone; waits for /api/health,
                        then opens the browser (unless --no-browser). With server.lan_access and server.https the
                        self-signed certificate is made first (python -m engine.core.platform.tls), as the .sh script does.
  stop [--force]        stops both (interface first): a polite stop, then forced after CARLEGID_STOP_TIMEOUT seconds
                        (default 30). A PID file whose process is gone or is no longer CarlEgid is only removed.
                        Refused (exit 3) while a chat runs (stop_guard.py), unless --force.
  open                  start --no-browser, then the interface in an app window: Chrome / Chromium / Edge with
                        --app=<url> when installed, else the default browser.
  status                which processes run and the address.
  url                   the interface's address to open on this computer: with a one-time code in its fragment when
                        the engine asks for the local owner proof (server.local_owner_proof, SEC-16b).
  rotate-key            a new local owner key (<data_dir>/run/local_owner.key): every local session ends.

CARLEGID_CONFIG selects another configuration file (as for the .sh scripts). The processes are started with the
Python that runs the launcher (sys.executable), from the project folder.
"""

from __future__ import annotations

import argparse
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

from engine.core.platform import os_support

PROJECT_DIR = Path(__file__).resolve().parents[2]       # engine/app/launch.py -> the repository root
PROCESSES = {"engine": (["-m", "engine.main"], "engine.main"),
             "interface": (["interface/serve_interface.py"], "serve_interface.py")}
READY_TIMEOUT_S = 30.0
STOP_TIMEOUT_S = 30.0
POLL_S = 0.25
# App-window browsers per system (the first one found is used), then the default browser
APP_BROWSERS = {
    "windows": ("%ProgramFiles%\\Google\\Chrome\\Application\\chrome.exe",
                "%ProgramFiles(x86)%\\Google\\Chrome\\Application\\chrome.exe",
                "%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe",
                "%ProgramFiles(x86)%\\Microsoft\\Edge\\Application\\msedge.exe",
                "%ProgramFiles%\\Microsoft\\Edge\\Application\\msedge.exe"),
    "macos": ("/Applications/Google Chrome.app", "~/Applications/Google Chrome.app", "/Applications/Chromium.app",
              "/Applications/Microsoft Edge.app"),
    "linux": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"),
}


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def config_file() -> Path:
    configured = os.environ.get("CARLEGID_CONFIG")
    path = Path(configured).expanduser() if configured else PROJECT_DIR / "config" / "settings.yaml"
    return path if path.is_absolute() else (Path.cwd() / path).resolve()


def load_config(path: Path | None = None) -> dict:
    """The configuration as the engine reads it: the file with its local overlay (settings.local.yaml) merged over it."""
    from engine.core.settings import load_raw_config

    try:
        return load_raw_config(path or config_file())
    except OSError:
        return {}


def data_dir(config: dict) -> Path:
    raw = Path(os.path.expanduser(str((config.get("paths") or {}).get("data_dir", "data"))))
    return raw if raw.is_absolute() else (PROJECT_DIR / raw).resolve()


def server_value(config: dict, key: str, default):
    return (config.get("server") or {}).get(key, default)


def scheme(config: dict) -> str:
    lan = str(server_value(config, "lan_access", False)).lower() == "true"
    https = str(server_value(config, "https", True)).lower() == "true"
    return "https" if lan and https else "http"


def interface_url(config: dict) -> str:
    return f"{scheme(config)}://127.0.0.1:{server_value(config, 'interface_port', 8781)}"


def health_url(config: dict) -> str:
    return f"{scheme(config)}://127.0.0.1:{server_value(config, 'engine_port', 8780)}/api/health"


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

def pid_file(config: dict, name: str) -> Path:
    return data_dir(config) / "run" / f"{name}.pid"


def read_pid(config: dict, name: str) -> int | None:
    try:
        text = pid_file(config, name).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None


def is_carlegid_process(name: str, pid: int | None) -> bool:
    """Alive AND really that CarlEgid process (a stale PID may have been reused by another program)."""
    if not pid or not os_support.pid_alive(pid):
        return False
    argv = os_support.process_cmdline(pid)
    if argv is None:
        return True                     # command line unreadable (Windows without psutil): alive is all we know
    return PROCESSES[name][1] in " ".join(argv)


def start_process(config: dict, name: str) -> str:
    pid = read_pid(config, name)
    if is_carlegid_process(name, pid):
        return f"  {name} already running (PID {pid})"
    logs = data_dir(config) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    pid_file(config, name).parent.mkdir(parents=True, exist_ok=True)
    log_path = logs / f"{name}.log"
    with open(log_path, "ab") as log:
        process = subprocess.Popen([sys.executable, *PROCESSES[name][0]], cwd=PROJECT_DIR, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, **os_support.detached_options())
    pid_file(config, name).write_text(str(process.pid), encoding="utf-8")
    return f"  {name} started (PID {process.pid}), log: {log_path}"


def stop_process(config: dict, name: str, timeout_s: float) -> str:
    pid = read_pid(config, name)
    path = pid_file(config, name)
    if is_carlegid_process(name, pid):
        try:
            if os_support.is_windows():
                os_support.kill_tree(pid)                   # taskkill /T /F: console programs have no polite stop
            else:
                os.kill(pid, 15)                            # SIGTERM: uvicorn shuts down cleanly
        except (ProcessLookupError, PermissionError):
            pass
        deadline = time.monotonic() + timeout_s
        while os_support.pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(POLL_S)
        if os_support.pid_alive(pid):
            try:
                os_support.kill_tree(pid) if os_support.is_windows() else os.kill(pid, 9)
            except (ProcessLookupError, PermissionError):
                pass
            text = f"{name} did not stop within {timeout_s:.0f}s: killed"
        else:
            text = f"{name} stopped"
    elif pid and os_support.pid_alive(pid):
        text = f"{name} was not running (PID {pid} now belongs to another process: left alone)"
    else:
        text = f"{name} was not running"
    try:
        path.unlink()
    except OSError:
        pass
    return text


def wait_for(url: str, timeout_s: float = READY_TIMEOUT_S) -> bool:
    context = ssl._create_unverified_context()              # the local self-signed certificate
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=2) as response:
                if response.status < 500:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _post_local(config: dict, path: str) -> dict | None:
    """POST to this engine with the local owner key (SEC-16b); None when it does not answer or refuses."""
    import json

    from engine.security.auth import local_proof

    key = local_proof.read_key(data_dir(config))
    if not key:
        return None
    base = health_url(config).rsplit("/api/", 1)[0]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    request = urllib.request.Request(base + path, data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", local_proof.HEADER: key})
    try:
        with opener.open(request, timeout=5) as response:          # the loopback only: never another host
            return json.loads(response.read() or b"{}")
    except Exception:
        return None


def owner_url(config: dict, url: str) -> str:
    """The interface's address to open on this computer: with a one-time code when the engine asks for the local
    owner proof (server.local_owner_proof), in the fragment (never sent to a server, removed by the page)."""
    from types import SimpleNamespace

    from engine.security.auth.local_proof import CODE_FRAGMENT, is_required

    if not is_required(SimpleNamespace(**(config.get("server") or {}))):
        return url                                 # the proof is not asked: the address as before, no request
    answer = _post_local(config, "/api/auth/local/code") or {}
    code = answer.get("code") if isinstance(answer.get("code"), str) else None
    return f"{url.rstrip('/')}/#{CODE_FRAGMENT}={code}" if code else url


def rotate_key(config: dict) -> int:
    """A new local owner key: through the running engine (used at once), else written for its next start."""
    from engine.security.auth import local_proof

    if (_post_local(config, "/api/auth/local/rotate") or {}).get("rotated"):
        print("New local owner key: the local programs read it by themselves; open CarlEgid again with its launcher")
        return 0
    if wait_for(health_url(config), 1):
        print("The engine refused the new key (is this its folder? CARLEGID_CONFIG): nothing changed")
        return 1
    local_proof.write_new_key(data_dir(config))
    print("New local owner key written: the engine uses it from its next start")
    return 0


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------

def app_browser_command(url: str) -> list[str] | None:
    """argv that opens the URL in an app window (no tabs, no address bar), None when no such browser is installed."""
    system = os_support.current_os()
    for candidate in APP_BROWSERS[system]:
        if system == "linux":
            found = shutil.which(candidate)
            if found:
                return [found, f"--app={url}", "--class=carlegid"]
        elif system == "macos":
            bundle = Path(os.path.expanduser(candidate))
            if bundle.is_dir():
                return ["open", "-na", str(bundle), "--args", f"--app={url}"]
        else:
            program = os_support.windows_path(candidate)
            if program is not None and program.is_file():
                return [str(program), f"--app={url}"]
    return None


def open_app_window(url: str) -> None:
    command = app_browser_command(url)
    if command is None:
        webbrowser.open(url)
        return
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     **os_support.detached_options())


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def start(config: dict, browser: bool = True) -> int:
    print("Starting CarlEgid...")
    if scheme(config) == "https":
        subprocess.run([sys.executable, "-m", "engine.core.platform.tls"], cwd=PROJECT_DIR, check=False)
    for name in ("engine", "interface"):
        print(start_process(config, name))
    if wait_for(health_url(config)):
        base = health_url(config).rsplit('/api/', 1)[0]
        # /api/health is liveness only: what each component is doing (models, MCP, embeddings...) is /api/ready
        print(f"  engine answering on {base} (components: {base}/api/ready)")
    else:
        print(f"  WARNING: the engine is not responding, check {data_dir(config) / 'logs' / 'engine.log'}")
    url = interface_url(config)
    wait_for(url, 10)
    print(f"CarlEgid is ready: {url}")
    if browser:
        webbrowser.open(owner_url(config, url))
    return 0


def stop(config: dict, force: bool = False) -> int:
    if is_carlegid_process("engine", read_pid(config, "engine")):
        from engine.app import stop_guard

        refused = stop_guard.check(config, ["--force"] if force else [])
        if refused:
            return refused
    timeout_s = float(os.environ.get("CARLEGID_STOP_TIMEOUT") or STOP_TIMEOUT_S)
    for name in ("interface", "engine"):
        print(stop_process(config, name, timeout_s))
    return 0


def status(config: dict) -> int:
    running = 0
    for name in ("engine", "interface"):
        pid = read_pid(config, name)
        alive = is_carlegid_process(name, pid)
        running += alive
        print(f"  {name}: {'running (PID %s)' % pid if alive else 'not running'}")
    print(f"Address: {interface_url(config)}")
    return 0 if running == 2 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.launch", description="Start, stop or open CarlEgid.")
    parser.add_argument("command", choices=("start", "stop", "open", "status", "url", "rotate-key"))
    parser.add_argument("--no-browser", action="store_true", help="start: do not open the browser")
    parser.add_argument("--force", action="store_true", help="stop: even while a chat runs or a person sleeps")
    arguments = parser.parse_args(argv)
    configured = os.environ.get("CARLEGID_CONFIG")
    if configured:
        os.environ["CARLEGID_CONFIG"] = str(config_file())     # the processes start from the project folder
    config = load_config()
    if arguments.command == "start":
        return start(config, browser=not arguments.no_browser)
    if arguments.command == "stop":
        return stop(config, force=arguments.force)
    if arguments.command == "status":
        return status(config)
    if arguments.command == "url":                 # the address the .sh launchers open (with its one-time code)
        print(owner_url(config, interface_url(config)))
        return 0
    if arguments.command == "rotate-key":
        return rotate_key(config)
    start(config, browser=False)
    open_app_window(owner_url(config, interface_url(config)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
