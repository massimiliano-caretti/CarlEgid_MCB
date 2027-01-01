"""
    python -m engine.tools.desktop.platforms [--json] [--fakes]

The capability matrix of this desktop (read only: nothing started, captured, installed or asked), or with --fakes
the matrix every platform's fake desktop reports.
"""

from __future__ import annotations

import argparse
import json

from engine.tools.desktop.platforms import choose, fakes
from engine.tools.desktop.platforms.matrix import STATE_WORDS, Matrix

SYMBOLS = {"real": "✔", "simulated": "≈", "absent": "✖", "not_verified": "?"}


def render(matrix: Matrix) -> str:
    out = [f"{matrix.label} ({matrix.platform}): modes offered: {', '.join(matrix.offered())}"]
    for item in matrix.capabilities:
        out.append(f"  {SYMBOLS[item.state]} {item.title}: {STATE_WORDS[item.state]}"
                   f"{' (' + item.detail + ')' if item.detail else ''}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The desktop agent's capability matrix per platform (read only).")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--fakes", action="store_true", help="every platform's fake desktop instead of this one")
    options = parser.parse_args(argv)
    if options.fakes:
        matrices = [choose.backend_for(platform.make()).matrix() for platform in fakes.PLATFORMS.values()]
    else:
        matrices = [choose.current(fresh=True)]
    if options.json:
        print(json.dumps([matrix.to_dict() for matrix in matrices], indent=1, ensure_ascii=False))
    else:
        print("\n\n".join(render(matrix) for matrix in matrices))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
