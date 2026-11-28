"""
The scripts/ folders a test imports from (scripts/bench, scripts/eval, ...), put on sys.path so a test imports a script
by its bare name, as the script's own siblings do when it runs.
"""

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"


def add_script_folders(*kinds: str) -> Path:
    """scripts/<kind> for each kind at the front of sys.path (once); returns the scripts/ folder."""
    for kind in kinds:
        folder = str(SCRIPTS_DIR / kind)
        if folder not in sys.path:
            sys.path.insert(0, folder)
    return SCRIPTS_DIR
