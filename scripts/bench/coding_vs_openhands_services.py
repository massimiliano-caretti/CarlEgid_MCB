"""
The services of a coding_vs_openhands.py run (split out by size): the staging copy of CarlEgid, the OpenAI proxy over
Ollama and the OpenHands container, started in order and stopped in reverse (also on SIGTERM); each stop only touches
what the run started.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_staging_ab as staging  # noqa: E402
import openhands_runs as oh  # noqa: E402
from coding_vs_openhands_plan import DEFAULT_NUM_CTX, IMAGE, MODEL, OPENHANDS_ENV, staging_sets  # noqa: E402
from engine.maintenance.evaluation import ledger  # noqa: E402

CONTAINER = "pc13-openhands"
OH_PORT = 8799                          # 8797 is Strata's in the live configuration
PROXY_LISTEN = "172.17.0.1:11435"       # Docker's bridge gateway: containers and this machine only
LIVE_LOCAL_CONFIG = Path.home() / "PYTHON CODE" / "CarlEgid_MCB" / "config" / "settings.local.yaml"


def wait_port(host: str, port: int, timeout_s: float = 120.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        with socket.socket() as probe:
            probe.settimeout(2)
            if probe.connect_ex((host, port)) == 0:
                return True
        time.sleep(2)
    return False


class Services:
    """Started in order, stopped in reverse (also on SIGTERM); each stop only touches what this run started."""

    def __init__(self, root: Path, key: str, log, model: str = MODEL):
        self.root, self.key, self.log, self.model = root, key, log, model
        self.stage = ""
        self.proxy: subprocess.Popen | None = None
        self.container = False
        self.engine, self.env, self.config_digest = "", dict(os.environ), ""
        self.sets: tuple[str, ...] | None = None          # the extra settings the running staging copy holds
        self.starts = 0

    def start_staging(self, extra_sets: tuple[str, ...] = ()) -> None:
        sets = (*staging_sets(self.model), *extra_sets)    # frozen.carlegid_sets: the plan's settings under trial
        arm = staging.Arm(("PC-1.3",), self.model, (), sets)
        empty = self.root / "empty_data"
        empty.mkdir(parents=True, exist_ok=True)
        self.stage = f"pc13-{datetime.now().strftime('%Y%m%d_%H%M%S')}" + (f"-{self.starts}" if self.starts else "")
        self.starts += 1
        command = staging.staging_command(sys.executable, ROOT, self.root / "stages", self.stage, empty,
                                          LIVE_LOCAL_CONFIG if LIVE_LOCAL_CONFIG.is_file() else None, arm)
        started = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        if started.returncode != 0:
            raise RuntimeError(f"the staging copy did not start:\n{started.stdout[-1500:]}{started.stderr[-1500:]}")
        report = json.loads(started.stdout[started.stdout.index("{"):])
        config_path = Path(report["config"])
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        missing = staging.missing_sets(config, sets)
        if missing:
            raise RuntimeError(f"the staging configuration does not hold {missing}")
        self.config_digest = ledger.digest_named([(config_path.name, config_path.read_bytes())])
        self.engine, self.sets = report["engine"]["url"], tuple(extra_sets)
        self.env = {**os.environ, "CARLEGID_CONFIG": str(config_path),
                    "CARLEGID_LOCAL_CONFIG": str(config_path.with_name("settings.local.yaml")),
                    "CARLEGID_STAGING": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        self.log(f"staging engine {self.engine} ({self.root / 'stages' / self.stage})")

    def start_proxy(self, num_ctx: int = DEFAULT_NUM_CTX) -> None:
        host, port = PROXY_LISTEN.rsplit(":", 1)
        self.num_ctx = num_ctx
        out = (self.root / "proxy.out").open("a")
        self.proxy = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "bench" / "ollama_openai_proxy.py"),
                                       "--listen", PROXY_LISTEN, "--num-ctx", str(num_ctx),
                                       "--log", str(self.root / "proxy.jsonl"),
                                       "--bodies", str(self.root / "proxy_bodies.jsonl")],
                                      stdout=out, stderr=subprocess.STDOUT)
        if not wait_port(host, int(port), 30):
            raise RuntimeError(f"the proxy does not listen on {PROXY_LISTEN}")
        self.log(f"proxy on {PROXY_LISTEN} (pid {self.proxy.pid})")

    def set_context(self, num_ctx: int) -> None:
        """The staging engine starts the model's context from num_ctx, as the proxy does for OpenHands."""
        response = httpx.post(f"{self.engine}/api/models/context", json={"model": self.model, "context": num_ctx},
                              timeout=30)
        response.raise_for_status()
        self.log(f"staging context of {self.model}: {num_ctx}")

    def start_container(self, projects: Path) -> None:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)       # a leftover of this campaign only
        projects.mkdir(parents=True, exist_ok=True)
        os.chmod(projects, 0o777)
        command = ["docker", "run", "-d", "--name", CONTAINER, "-p", f"127.0.0.1:{OH_PORT}:8000",
                   "-e", f"OH_SESSION_API_KEYS_0={self.key}", *(item for env in OPENHANDS_ENV for item in ("-e", env)),
                   "-v", f"{projects}:{oh.CONTAINER_PROJECTS}", IMAGE]
        started = subprocess.run(command, capture_output=True, text=True)
        if started.returncode != 0:
            raise RuntimeError(f"the OpenHands container did not start: {started.stderr[-500:]}")
        self.container = True
        end = time.monotonic() + 300
        while time.monotonic() < end:
            try:
                if httpx.get(f"http://127.0.0.1:{OH_PORT}/openapi.json", timeout=5).status_code == 200:
                    self.log(f"OpenHands on 127.0.0.1:{OH_PORT} ({CONTAINER})")
                    return
            except httpx.HTTPError:
                pass
            time.sleep(3)
        raise RuntimeError("the OpenHands container does not answer")

    def ensure_alive(self, projects: Path) -> None:
        """Before an OpenHands task: the proxy and the container still answer, else started again (logged)."""
        if self.proxy is None or self.proxy.poll() is not None:
            self.log("the proxy had stopped: started again")
            self.start_proxy(getattr(self, "num_ctx", DEFAULT_NUM_CTX))
        try:
            alive = httpx.get(f"http://127.0.0.1:{OH_PORT}/openapi.json", timeout=10).status_code == 200
        except httpx.HTTPError:
            alive = False
        if not alive:
            self.log("the OpenHands container did not answer: started again")
            self.start_container(projects)

    def stop(self) -> None:
        if self.container:
            logs = subprocess.run(["docker", "logs", "--tail", "400", CONTAINER], capture_output=True, text=True)
            (self.root / "openhands_container.log").write_text(logs.stdout + logs.stderr, encoding="utf-8")
            subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
            self.container = False
            self.log("OpenHands container removed")
        if self.proxy is not None and self.proxy.poll() is None:
            self.proxy.terminate()
            try:
                self.proxy.wait(15)
            except subprocess.TimeoutExpired:
                self.proxy.kill()
            self.log("proxy stopped")
        self.proxy = None
        self.stop_staging()

    def restage(self, extra_sets: tuple[str, ...], num_ctx: int | None) -> None:
        """The staging copy with another CarlEgid arm's settings (frozen.carlegid_arms): stopped, started again with
        an empty data folder of its own, its context set as at the start."""
        if self.sets == tuple(extra_sets):
            return
        self.stop_staging()
        self.start_staging(extra_sets)
        if num_ctx:
            self.set_context(num_ctx)

    def stop_staging(self) -> None:
        if self.stage:
            stopped = subprocess.run([sys.executable, str(ROOT / staging.STAGING_TOOL), "stop", "--root",
                                      str(self.root / "stages"), "--name", self.stage], cwd=ROOT, capture_output=True,
                                     text=True)
            self.log(f"staging copy stopped ({'ok' if stopped.returncode == 0 else stopped.stderr[-300:]})")
            self.stage = ""
