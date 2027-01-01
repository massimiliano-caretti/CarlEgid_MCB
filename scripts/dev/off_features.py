"""
Writes docs/OFF_FEATURES.md, the registry of every setting that is off by default (TODO.md LAUNCH PLAN rule R8,
L0.4; engine/maintenance/evaluation/off_features.py). --check: exit 1 when the committed file is not current (CI).

    python scripts/dev/off_features.py [--check]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.maintenance.evaluation import off_features  # noqa: E402

if __name__ == "__main__":
    fresh = off_features.render()
    if "--check" in sys.argv:
        current = off_features.OUTPUT.read_text(encoding="utf-8") if off_features.OUTPUT.is_file() else ""
        if current != fresh:
            print("docs/OFF_FEATURES.md is not current: run python scripts/dev/off_features.py", file=sys.stderr)
            raise SystemExit(1)
        raise SystemExit(0)
    off_features.OUTPUT.write_text(fresh, encoding="utf-8")
    print(f"{off_features.OUTPUT}: {fresh.count(chr(10))} lines")
