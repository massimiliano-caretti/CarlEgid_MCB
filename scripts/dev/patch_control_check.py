"""
Patch control, as a live script (coding audit A5, TODO CA-5): the agent's patch edited by the user, a conflict, one
hunk accepted, the engine restarted over the same data, the accepted tree tested, the turn undone -- every step
asserted and printed.

It runs tests/integration/coding/test_patch_control_live_script.py: an app of its own (in-process, TestClient) over a
temporary data folder and a temporary project, driven by a scripted model. It never connects to a running CarlEgid:
the restart and the state changes it makes would harm a live instance, so there is no --base-url.

    python scripts/dev/patch_control_check.py
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST = "tests/integration/coding/test_patch_control_live_script.py"

if __name__ == "__main__":
    raise SystemExit(subprocess.run([sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", TEST],
                                    cwd=ROOT).returncode)
