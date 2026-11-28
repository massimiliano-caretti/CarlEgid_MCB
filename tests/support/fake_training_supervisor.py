"""
The supervisor of a fine-tuning run as its own process, driving the FAKE worker (fake_training_worker.py) with no
sensor (no heat, no VRAM reading): what the safety tests kill or stop like CarlEgid's engine would.

    python fake_training_supervisor.py <run_dir>
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.domains.science.mlresearch.training import run_files as files            # noqa: E402
from engine.domains.science.mlresearch.training.supervisor import Probes, supervise   # noqa: E402

WORKER = Path(__file__).resolve().with_name("fake_training_worker.py")


def launcher(run_dir: Path):
    def launch(checkpoint: Path | None):
        return subprocess.Popen([sys.executable, str(WORKER), str(run_dir), *([str(checkpoint)] if checkpoint else [])])
    return launch


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    sys.exit(supervise(folder, files.read_json(folder / files.PLAN), launcher(folder),
                       Probes(heat=lambda: None, vram_free_mb=lambda: None)))
