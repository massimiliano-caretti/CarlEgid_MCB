"""
Validates skill folders against the Agent Skills standard with CarlEgid's own validator (engine/memory/skill_spec.py).

    python scripts/validate.py <skill folder> [<skill folder>...]

Prints "ok" or "NOT VALID" with the errors and warnings of each folder; exit code 1 when one has errors. Reads the
files only: nothing of the skill is run.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]        # CarlEgid's folder (engine/memory/builtin_skills/<skill>/scripts)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 2
    sys.path.insert(0, str(ROOT))
    try:
        from engine.memory.skill_spec import main as validate
    except ImportError as exc:
        print(f"CarlEgid's validator is not available here ({exc}): check the folder with references/standard.md")
        return 2
    return validate(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
