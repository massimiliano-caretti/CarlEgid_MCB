"""
Builds the reasoning layer's learning data set (RSN-DATA, engine/agents/reasoning/learning_data.py) from the user's
lab run records (<data>/lab/<user>/runs.jsonl): one versioned row per seeded lab or pilot run, the privacy scrubber
applied, the signed effect of each hint against its silent pair. No model, no GPU. Fine-tuning is DEFERRED (TODO
RSN-DATA): this only writes the data and its manifest.

    python scripts/eval/reasoning_data.py [--user ID] [--out DIR] [--dry-run]

Writes DIR/rows.v<version>.jsonl and DIR/manifest.v<version>.json (default DIR: <data>/reasoning/learning/). Exit 0
built, 1 refused: an unseen lab task or a held-out reasoning problem entered the rows (nothing is written).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user", default=None)
    parser.add_argument("--data-dir", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--out", default=None)
    parser.add_argument("--dry-run", action="store_true", help="build and check, write nothing")
    args = parser.parse_args(argv)
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.reasoning import learning_data as data
    from engine.core.ids import utc_now_iso

    if args.data_dir is None:
        from engine.core.settings import get_settings

        args.data_dir = str(get_settings().paths.data_dir)
    try:
        rows, manifest = data.build(LabFiles(args.data_dir, args.user).runs())
    except data.LeakError as exc:
        print(f"Learning data refused: {exc}")
        return 1
    out = Path(args.out) if args.out else Path(args.data_dir) / "reasoning" / "learning"
    print(f"Learning data v{data.DATA_VERSION}: {manifest['rows']} rows, {manifest['informative']} informative, "
          f"hints {manifest['hint_kinds']}" + (" (dry run: nothing written)" if args.dry_run else f" -> {out}"))
    if args.dry_run:
        return 0
    out.mkdir(parents=True, exist_ok=True)
    version = data.DATA_VERSION
    (out / f"rows.v{version}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                                                        for r in rows), encoding="utf-8")
    (out / f"manifest.v{version}.json").write_text(json.dumps({**manifest, "built_at": utc_now_iso()}, indent=1),
                                                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
