"""
The pieces shared by the deskd measurements (scripts/bench/desktop_deskd_bench.py, desktop_deskd_checks.py and the
DESK-00 deskd arm, desktop_bench_deskd.py). Everything runs in the bench's PRIVATE Xvfb (desktop_bench_display.py):
the owner's screen, keyboard and mouse are never touched.

  build()        cargo build --release --locked of the helper AND of its measuring rig (examples/rig.rs, never
                 shipped) into native/carlegid_deskd/target (gitignored); None + the reason when cargo is missing
  Rig            the rig process: "the owner" (a second master device pair in the private Xvfb, its XTEST slaves
                 injecting; the helper must call it foreign) and "another program" (XTest on the helper's own master),
                 plus an observer of the server (raw events with server times, device key state, keysyms)
  Desk           a private display + the GTK4 fixture app A + a running helper (DeskdClient), closed together
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CRATE = ROOT / "native" / "carlegid_deskd"
TARGET = CRATE / "target" / "release"
CARGO = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
XTEST_KEYBOARD, XTEST_POINTER = 5, 4                 # Xvfb's virtual core XTEST devices (checked by Desk)


def build() -> tuple[Path | None, Path | None, str]:
    """(helper, rig, why not): an offline release build with the committed lock file."""
    if not Path(CARGO).exists():
        return None, None, "cargo is not installed"
    done = subprocess.run([CARGO, "build", "--release", "--locked", "--offline", "--bins", "--examples"],
                          cwd=CRATE, capture_output=True, text=True, timeout=900)
    if done.returncode != 0:
        return None, None, "cargo build failed: " + done.stderr.strip()[-400:]
    return TARGET / "carlegid-deskd", TARGET / "examples" / "rig", ""


class Rig:
    def __init__(self, binary: Path, display):
        display.assert_private()
        self.process = subprocess.Popen([str(binary)], env=display.child_env(), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def __call__(self, *command) -> dict:
        self.process.stdin.write(" ".join(str(part) for part in command) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"the rig stopped at {command}")
        return json.loads(line)

    def keys_down(self, device: int = XTEST_KEYBOARD) -> list[str]:
        return self("state", device)["down"]

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)


class Desk:
    """A private display, the fixture app A and a helper; `async with Desk(...) as desk`."""

    def __init__(self, helper: Path, rig: Path | None = None, start_helper: bool = True, **client_options):
        self.helper_path, self.rig_path, self.start_helper = helper, rig, start_helper
        self.client_options = client_options
        self.display = self.app = self.client = self.rig = None

    async def __aenter__(self) -> "Desk":
        from desktop_bench_display import FixtureApp, PrivateDisplay

        self.display = PrivateDisplay().__enter__()
        try:
            self.app = FixtureApp(self.display, "A", (0, 0))
            await asyncio.to_thread(self.app.start)
            if self.rig_path is not None:
                self.rig = Rig(self.rig_path, self.display)
                devices = {d["id"]: d["name"] for d in self.rig("devices")["devices"]}
                assert devices.get(XTEST_KEYBOARD, "").endswith("XTEST keyboard"), devices
            if self.start_helper:
                self.client = await asyncio.to_thread(self.start_client)
        except BaseException:
            await self.__aexit__()
            raise
        return self

    def start_client(self):
        from engine.tools.desktop.deskd_client import DeskdClient

        self.display.assert_private()
        return DeskdClient.start(self.helper_path, display=self.display.display, ring=(1920, 1080),
                                 **self.client_options)

    async def __aexit__(self, *_exc) -> None:
        if self.client is not None:
            await asyncio.to_thread(self.client.close)
        if self.rig is not None:
            self.rig.close()
        if self.app is not None:
            self.app.stop()
        if self.display is not None:
            self.display.close()

    def centre(self, widget: str, row: int | None = None) -> tuple[int, int]:
        return self.app.centre(widget, row)

    async def focus_editor(self) -> None:
        x, y = self.centre("editor")
        await self.client.click(x, y)
        await self.clear()

    async def clear(self) -> None:
        await self.client.keys("ctrl+a BackSpace")
        await self.settled("editor", "")

    async def settled(self, field: str, value, timeout_s: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.app.state().get(field) == value:
                return True
            await asyncio.sleep(0.005)
        return False


def quantiles(values: list[float]) -> dict:
    """n, p50, p95, p99, max of a sample (nearest rank, as timing.py's p95)."""
    if not values:
        return {"n": 0}
    ordered = sorted(values)

    def rank(q: float) -> float:
        return round(ordered[min(len(ordered) - 1, max(0, round(q * len(ordered) + 0.5) - 1))], 3)
    return {"n": len(ordered), "p50": rank(0.50), "p95": rank(0.95), "p99": rank(0.99), "max": round(ordered[-1], 3)}
