"""
A staging copy for the trials (scripts/dev/staging.py): its own name, an EMPTY data folder (the owner's chats and data
are never read), the settings given with --set, ports 8783-8785, started and stopped by the caller. Used by run_all.py
(the trials' shared copy) and by the switch screens (one copy per arm: screen_runner.py). Folders are never deleted
(staging.py never deletes either): they stay in ~/CarlEgid_staging.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

# Every trial copy measures its own turns: it never waits for another program using the same Ollama
# (residency.external_wait_s=0, as the benches' copies). Live 2026-12-12: the screens' first turns waited out their
# whole cap for the idle keep-alive connections of other applications and of CarlEgid itself; supervise.py pauses
# for the owner's chats.
BENCH_SETS = ("residency.external_wait_s=0",)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGING_TOOL = ROOT / "scripts" / "dev" / "staging.py"
STAGING_ROOT = Path.home() / "CarlEgid_staging"           # staging.DEFAULT_ROOT: a folder with no hidden part


class StagingCopy:
    def __init__(self, name: str, sets: tuple[str, ...] | list[str], log_path: Path, python: str = sys.executable,
                 run=subprocess.run, root: Path = STAGING_ROOT):
        self.name, self.sets, self.log_path, self.python, self.run, self.root = name, tuple(sets), log_path, python, \
            run, root
        self.started = False
        self.env: dict = {}
        self.data_dir: Path | None = None              # the copy's data folder (the screens' synthetic triggers)
        self.url = ""

    def _tool(self, *args: str, timeout: float = 600) -> subprocess.CompletedProcess:
        command = [self.python, str(STAGING_TOOL), *args, "--root", str(self.root), "--name", self.name]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(f"$ {' '.join(command)}\n")
            log.flush()
            return self.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, cwd=str(ROOT))

    def start(self) -> str:
        """'' when it runs (self.url and self.env set), else why not."""
        empty = self.root / f"{self.name}-empty-data"
        empty.mkdir(parents=True, exist_ok=True)
        sets = [part for item in (*BENCH_SETS, *self.sets) for part in ("--set", item)]
        try:
            done = self._tool("start", "--no-interface", "--source-data", str(empty), *sets)
        except (OSError, subprocess.SubprocessError) as exc:
            return str(exc)
        if done.returncode != 0:
            return f"staging.py start exited {done.returncode} (see {self.log_path.name})"
        stage = self.root / self.name
        if str(STAGING_TOOL.parent) not in sys.path:
            sys.path.insert(0, str(STAGING_TOOL.parent))
        import staging
        marker = json.loads((stage / staging.MARKER).read_text(encoding="utf-8"))
        self.env = staging.environment(stage, marker)
        self.url = self.env["CARLEGID_ENGINE_URL"]
        self.data_dir = Path(marker["data_dir"]) if marker.get("data_dir") else None
        self.started = True
        return ""

    def stop(self) -> None:
        if self.started:
            try:
                self._tool("stop", timeout=120)
            except (OSError, subprocess.SubprocessError):
                pass
            self.started = False
