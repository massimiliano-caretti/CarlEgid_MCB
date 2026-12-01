"""
A throwaway CarlEgid for the headless browser smoke of the interface (tests/interface/test_new_features_smoke.py).

    app = SmokeApp(base).start()     # the export tree copied into `base`, a fake Ollama, the engine and the page
    app.base_url                     # http://127.0.0.1:<scratch port>/  (the page, /api/ forwarded to the engine)
    app.token                        # the owner's session (the first account, signed up through the API)
    app.stop()

It never touches the live app: the export tree (scripts/dev/sync_export.py's files) is copied into a temporary
folder, so the engine's data/ is that folder's; the settings are the versioned config/settings.yaml with only the
ports (free ones, never 8770-8789) and Ollama's address changed; HOME is a new empty folder; the engine runs offline
(smoke_engine_child.py). Ollama is the fake of the fresh-installation check, in this process, so a test can hide the
chat model (`app.fake.chat_installed = False`: a new computer with no chat model, the first-run guide's case).

The staging copy of the first real use (tests/interface/first_use_browser.py) starts the same way with:
    SmokeApp(base, ollama_url="http://127.0.0.1:11434",       # the shared Ollama (read only) instead of the fake
             ports=STAGING_PORTS,                             # the owner-approved staging ports 8783-8785
             overlay={...},                                   # settings.local.yaml beside the copied settings
             home_links=[~/vosk-model-small-it-0.22, ...])    # shared models seen read only from the new HOME
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRESH = ROOT / "tests" / "integration" / "fresh_install"
if str(FRESH) not in sys.path:
    sys.path.insert(0, str(FRESH))

from fresh_fake_ollama import FakeOllama  # noqa: E402
from fresh_session import PASSWORD, write_settings  # noqa: E402
from tests.integration.fresh_install.export_tree import copy_export  # noqa: E402

CHAT_MODEL = "qwen3.5:4b"            # config/settings.yaml ollama.default_model
EMBEDDING_MODEL = "bge-m3"           # config/settings.yaml memory.embedding_model
USERNAME = "smoke.owner"
RESERVED_PORTS = range(8770, 8790)   # the live CarlEgid's and its source's ports: never these
# The owner-approved staging ports (2026-12-01): the only fixed ports a copy may take, one copy at a time
STAGING_PORTS = {"engine_port": 8783, "interface_port": 8784, "artifacts_port": 8785}
START_TIMEOUT_S = 90
PORT_LINE = r"^(  {key}: )\d+"


def free_port(taken: set[int]) -> int:
    """A free loopback port outside the reserved range and not already chosen."""
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port not in RESERVED_PORTS and port not in taken:
            taken.add(port)
            return port


def set_ports(config: Path, ports: dict[str, int]) -> None:
    text = config.read_text(encoding="utf-8")
    for key, port in ports.items():
        text, found = re.subn(PORT_LINE.format(key=key), rf"\g<1>{port}", text, count=1, flags=re.M)
        assert found == 1, f"server.{key} not found in {config}"
    config.write_text(text, encoding="utf-8")


def port_taken(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def check_fixed_ports(ports: dict[str, int]) -> None:
    """Fixed ports only for the staging copy: 8783-8785 exactly, and none already answering."""
    for key, port in ports.items():
        if STAGING_PORTS.get(key) != port:
            raise ValueError(f"{key} {port}: a fixed port must be the staging one ({STAGING_PORTS})")
        if port_taken(port):
            raise RuntimeError(f"port {port} is already in use: another staging copy runs (one at a time)")


class SmokeApp:
    def __init__(self, base: Path, *, ollama_url: str | None = None, ports: dict[str, int] | None = None,
                 overlay: dict | None = None, home_links: list[Path] = ()):
        self.base = base
        self.root = base / "CarlEgid smoke"
        self.home = base / "home"
        self.logs = base / "logs"
        self.ollama_url = ollama_url                   # None: the fake Ollama of this process
        self.fake = None if ollama_url else FakeOllama(CHAT_MODEL, EMBEDDING_MODEL, {})
        self.fixed_ports = dict(ports or {})
        self.overlay = overlay
        self.home_links = [Path(link).expanduser() for link in home_links]
        self.processes: list[subprocess.Popen] = []
        self.token: str | None = None
        self.ports: dict[str, int] = {}

    # ------------------------------------------------------------------ start / stop
    def start(self) -> SmokeApp:
        if self.fixed_ports:
            check_fixed_ports(self.fixed_ports)
        copy_export(ROOT, self.root)
        for folder in (self.home, self.logs):
            folder.mkdir(parents=True, exist_ok=True)
        for link in self.home_links:                  # shared folders seen from the new HOME, never copied or written
            target = self.home / link.relative_to(Path.home())
            if link.exists() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(link, target_is_directory=link.is_dir())
        ollama = self.ollama_url or self.fake.start()
        config = write_settings(self.root, self.base / "settings", ollama, chat_spaces=False)
        if self.overlay:                              # settings.local.yaml beside it: the engine merges it over
            (config.parent / "settings.local.yaml").write_text(json.dumps(self.overlay, indent=1), encoding="utf-8")
        taken: set[int] = set()
        self.ports = dict(self.fixed_ports) or {key: free_port(taken)
                                                for key in ("engine_port", "interface_port", "artifacts_port")}
        set_ports(config, self.ports)
        environment = {"PATH": f"{Path(sys.executable).parent}{os.pathsep}/usr/bin{os.pathsep}/bin",
                       "HOME": str(self.home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                       "PYTHONDONTWRITEBYTECODE": "1", "CARLEGID_CONFIG": str(config),
                       "CARLEGID_PROGRAM_AUTODETECT": "0"}
        self._spawn("engine", [sys.executable, "-I", str(HERE / "smoke_engine_child.py"), str(self.root)], environment)
        self._wait(f"http://127.0.0.1:{self.ports['engine_port']}/api/health", "engine")
        self._spawn("interface", [sys.executable, "-I", str(self.root / "interface" / "serve_interface.py")], environment)
        self._wait(f"{self.base_url}runtime-config.json", "interface")
        self.token = self.api("POST", "/api/auth/register", {"username": USERNAME, "password": PASSWORD,
                                                             "display_name": "Smoke Owner"})["token"]
        return self

    def stop(self) -> None:
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
        for process in self.processes:
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(5)
        if self.fake is not None:
            self.fake.stop()

    def _spawn(self, name: str, command: list[str], environment: dict) -> None:
        log = open(self.logs / f"{name}.log", "wb")                 # noqa: SIM115 - closed with the process
        self.processes.append(subprocess.Popen(command, cwd=self.root, env=environment, stdin=subprocess.DEVNULL,
                                               stdout=log, stderr=subprocess.STDOUT))

    def _wait(self, url: str, name: str) -> None:
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            if any(process.poll() is not None for process in self.processes):
                break
            try:
                with urllib.request.urlopen(url, timeout=2):
                    return
            except (urllib.error.URLError, OSError):
                time.sleep(0.3)
        raise RuntimeError(f"the {name} did not start:\n{self.log(name)[-4000:]}")

    def log(self, name: str) -> str:
        try:
            return (self.logs / f"{name}.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    # ------------------------------------------------------------------ the engine's API, as the owner
    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.ports['interface_port']}/"

    def api(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(f"{self.base_url.rstrip('/')}{path}", method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(request, timeout=30) as answer:
            data = answer.read()
        return json.loads(data) if data else {}

    def install_chat_model(self, installed: bool = True) -> None:
        """The chat model pulled (or removed) in the fake Ollama, and the engine's model list read again."""
        if self.fake is not None:
            self.fake.chat_installed = installed
        self.api("POST", "/api/models/refresh")
