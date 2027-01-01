"""
The throwaway engine of the interface smoke (tests/interface/smoke_app.py), as its own process:

    python -I smoke_engine_child.py <copied export tree>

It runs the engine of the COPIED tree (never the checkout's, never this machine's data/) offline: the fresh-install
guard refuses every connection but loopback, so the first start reaches nothing outside this computer. The settings
come from CARLEGID_CONFIG (the copied config/settings.yaml with the scratch ports and the fake Ollama's address).
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1] / "integration" / "fresh_install"


def main(root: Path) -> None:
    sys.path.insert(0, str(GUARD))
    import fresh_guard

    fresh_guard.install()
    sys.path.insert(0, str(root))                     # the copied tree, never the checkout
    os.chdir(root)
    runpy.run_module("engine.app.main", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
