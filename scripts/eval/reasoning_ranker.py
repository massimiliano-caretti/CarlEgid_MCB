"""
Trains the reasoning layer's learned chooser offline (RSN-M3, engine/agents/reasoning/ranker/) on RSN-DATA's rows
(scripts/eval/reasoning_data.py writes them): the leak guard, the split by repository and family, the challengers in
order (fixed rule, best constant kind, nearest successful example, pairwise logistic, 64-unit MLP) and the winner on
validation. No model, no GPU, CPU only. Real training is DEFERRED until RSN-M2's pilot gives informative rows: with too
few comparisons it says so and writes no weights.

    python scripts/eval/reasoning_ranker.py [--rows FILE] [--out FILE] [--seed N] [--dry-run]

Default rows: <data>/reasoning/learning/rows.v1.jsonl; default weights: <data>/reasoning/ranker/weights.v1.json
(the file reasoning.method_ranker reads). Exit 0 trained (the winner may be the fixed rule), 1 refused (a held-out or
unseen id in the rows, or a split that would mix families), 2 waits for data (nothing written).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def read_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def summary(report: dict) -> str:
    lines = [f"groups {report['groups']} (training {report['training_groups']}, validation "
             f"{report['validation_groups']}), decisive comparisons {report['comparisons']}, ties {report['ties']}"]
    for name, found in report["validation"].items():
        margin = f", margin {found['margin']:g}" if "margin" in found else ""
        lines.append(f"  {name:9} net {found['net']:+.3f}  changed {found['changed']}  rescues {found['rescues']}  "
                     f"losses {found['losses']} (withheld hint {found['withheld_harm']})  unknown {found['unknown']}"
                     f"{margin}")
    lines.append(f"winner: {report['winner']} ({report['reason']})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rows", default=None)
    parser.add_argument("--data-dir", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--out", default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true", help="train and report, write nothing")
    args = parser.parse_args(argv)
    from engine.agents.reasoning import learning_data
    from engine.agents.reasoning.ranker import training, weights

    if args.data_dir is None and (args.rows is None or args.out is None):
        from engine.core.settings import get_settings

        args.data_dir = str(get_settings().paths.data_dir)
    rows_path = Path(args.rows) if args.rows else Path(args.data_dir) / "reasoning" / "learning" / \
        f"rows.v{learning_data.DATA_VERSION}.jsonl"
    if not rows_path.is_file():
        print(f"No learning rows at {rows_path}: run scripts/eval/reasoning_data.py after lab or pilot runs")
        return 2
    rows = read_rows(rows_path)
    try:
        used, counts = training.usable_rows(rows)
        fitted, report = training.train(training.groups_of(used), seed=args.seed)
    except (learning_data.LeakError, training.SplitError) as exc:
        print(f"Ranker training refused: {exc}")
        return 1
    report["rows"] = counts
    print(f"Rows {counts['rows']}: {counts['used']} development rows of feature version {counts['feature_version']} "
          f"used ({counts['not_development']} not development, {counts['older_features']} older features)")
    print(summary(report))
    if report["winner"] == "fixed" and report["reason"].startswith("waits for data"):
        print("Real training waits for data (RSN-M2's pilot): no weights written.")
        return 2
    payload = weights.build(fitted, report, feature_version=counts["feature_version"],
                            library_versions=[str((r.get("hint") or {}).get("library_version") or "") for r in used
                                              if (r.get("hint") or {}).get("library_version")],
                            primary_models=[str(r.get("model") or "") for r in used if r.get("model")],
                            data_digest=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
    if args.dry_run:
        print(f"Dry run: weights {payload['digest'][:12]} not written")
        return 0
    out = Path(args.out) if args.out else Path(args.data_dir) / weights.FILE
    weights.save(out, payload)
    print(f"Weights {payload['digest'][:12]} (winner {payload['winner']}) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
