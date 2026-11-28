"""The worker's Python (an environment with torch + transformers) and the WorkerProcess that runs the model."""

from __future__ import annotations

import asyncio
import glob
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

from engine.core.i18n import msg

from engine.llm.activation_steering.backend.models import PROJECT_ROOT, SteeringError, TOKEN_HEADER


# ---------------------------------------------------------------------------
# Worker Python
# ---------------------------------------------------------------------------

def _version(text: str) -> tuple[int, ...]:
    parts = []
    for piece in text.split("."):
        match = re.match(r"\d+", piece)
        if not match:
            break
        parts.append(int(match.group()))
        if match.group() != piece:
            break
    return tuple(parts)


def _transformers_version(python: Path) -> tuple[int, ...] | None:
    """Cheap filesystem check: version of transformers next to torch in that interpreter's prefix (None = missing)."""
    prefix = python.parent.parent
    for site in glob.glob(str(prefix / "lib" / "python3*" / "site-packages")):
        site_path = Path(site)
        if (site_path / "torch").is_dir() and (site_path / "transformers").is_dir():
            versions = [_version(d.name[len("transformers-"):-len(".dist-info")])
                        for d in site_path.glob("transformers-*.dist-info")]
            return max(versions) if versions else (0,)
    return None


def find_worker_python(configured: str = "") -> str | None:
    """
    steering.python, else this interpreter or a sibling conda/mamba environment with torch + transformers
    (an environment named carlegid* first, then the newest transformers).
    """
    if configured:
        path = Path(os.path.expanduser(configured))
        return str(path) if path.is_file() else None
    current = Path(sys.executable)
    if _transformers_version(current) is not None:
        return str(current)
    prefix = Path(sys.prefix)
    candidates = list((prefix.parent if prefix.parent.name == "envs" else prefix / "envs").glob("*/bin/python"))
    if prefix.parent.name == "envs":
        candidates.append(prefix.parent.parent / "bin" / "python")          # the base environment
    ranked = []
    for candidate in candidates:
        version = _transformers_version(candidate) if candidate.is_file() else None
        if version is not None:
            ranked.append((candidate.parent.parent.name.lower().startswith("carlegid"), version, str(candidate)))
    return max(ranked)[2] if ranked else None


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]


class WorkerProcess:
    """One worker child process (only ever started by CarlEgid)."""

    def __init__(self, python: str, log_file: Path, port: int = 0):
        self.python = python
        self.port = port or free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.token = secrets.token_urlsafe(24)
        self._log_file = log_file
        self._process: subprocess.Popen | None = None
        self.loaded: dict | None = None
        self.device = "cpu"

    @property
    def headers(self) -> dict:
        return {TOKEN_HEADER: self.token}

    def start(self) -> None:
        env = {**os.environ, "CARLEGID_STEERING_TOKEN": self.token, "PYTHONPATH": str(PROJECT_ROOT),
               "PYTHONUNBUFFERED": "1"}
        from engine.core.temporary_scope import outside
        with outside():                                 # it serves every chat: never a temporary chat's folders
            self._log_file.parent.mkdir(parents=True, exist_ok=True)
            with self._log_file.open("ab") as log_handle:
                self._process = subprocess.Popen(
                    [self.python, "-m", "engine.llm.activation_steering.worker", "--port", str(self.port)],
                    cwd=str(PROJECT_ROOT), env=env, stdout=log_handle, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, start_new_session=True)

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    async def wait_ready(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        async with httpx.AsyncClient(timeout=3) as client:
            while time.monotonic() < deadline:
                if not self.alive:
                    raise SteeringError(msg("The steering worker exited at startup: see {log}", log=self._log_file))
                try:
                    if (await client.get(f"{self.base_url}/health", headers=self.headers)).status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.5)
        await asyncio.shield(self.stop())       # stop() drops the handle first: a cancel must not orphan it (review 2026-10-29)
        raise SteeringError(msg("The steering worker did not start within {seconds} s: see {log}",
                                seconds=int(timeout_s), log=self._log_file))

    async def stop(self) -> None:
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                await client.post(f"{self.base_url}/shutdown", headers=self.headers)
            await asyncio.wait_for(asyncio.to_thread(process.wait), timeout=10)
        except (httpx.HTTPError, asyncio.TimeoutError):
            process.terminate()
            try:
                await asyncio.wait_for(asyncio.to_thread(process.wait), timeout=15)
            except asyncio.TimeoutError:
                process.kill()
                await asyncio.to_thread(process.wait)
