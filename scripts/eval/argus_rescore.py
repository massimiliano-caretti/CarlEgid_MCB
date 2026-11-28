"""
Argus's saved reports re-scored offline, with NO model call (docs/ARGUS.md section 8): the model findings of a run
(argus_night.py results.jsonl) are kept as the model gave them; the rules, the merge, the guards, the budget and the
score run again with the CURRENT code. A change to any of those is measured on real model output in seconds.

    python scripts/eval/argus_rescore.py                                   # the night run, current settings
    python scripts/eval/argus_rescore.py --no-surface-guard --no-mention-guard --per-100 0   # as the run was scored
    python scripts/eval/argus_rescore.py --results data/results/argus-night-args/results.jsonl --out /tmp/m.json

Limits: the sceptic is not re-run (a fast-depth run has none); a saved report already budgeted (runs after
G:001.0379) lists its held-back findings in possible_signals, read back too.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))


def model_findings(report: dict) -> list:
    from engine.domains.humanities.argus.findings import EXACT, Finding, Quote
    from engine.domains.humanities.argus.taxonomy import CATALOGUE

    found = []
    for row in list(report.get("detected_techniques") or []) + list(report.get("possible_signals") or []):
        if row.get("source") != "model" or row.get("id") not in CATALOGUE or not row.get("quotes"):
            continue
        quotes = [Quote(q["text"], int(q["start"]), int(q["end"]), EXACT) for q in row["quotes"]]
        found.append(Finding(row["id"], float(row["confidence"]), quotes, row.get("explanation", ""),
                             row.get("legitimacy", "questionable"), row.get("benign_reading", ""), "model",
                             verdict=row.get("verdict", "kept"), argument=dict(row.get("argument") or {})))
    return found


def rescore(text: str, language: str, report: dict, config) -> dict:
    """The report's scored parts recomputed: detected_techniques, possible_signals, overall_manipulation_score."""
    from engine.domains.humanities.argus import rules, scoring
    from engine.domains.humanities.argus.findings import merge
    from engine.domains.humanities.argus.lexical import profile
    from engine.domains.humanities.argus.pipeline import settle

    lexical = profile(text, language)
    found = merge(model_findings(report) + rules.findings(lexical))
    found, held = settle(found, lexical, text, config)
    score, _ = scoring.overall(found, lexical, held)
    return {"overall_manipulation_score": score, "detected_techniques": [item.to_dict() for item in found],
            "possible_signals": [item.to_dict() for item in held], "method": report.get("method") or {}}


def main(argv: list[str] | None = None) -> int:
    from engine.domains.humanities.argus import evaluation, public_data
    from engine.domains.humanities.argus.pipeline import ArgusConfig

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", default=str(PROJECT / "data" / "results" / "argus-night" / "results.jsonl"))
    parser.add_argument("--corpus-file", default=str(PROJECT / "eval" / "argus" / "corpus.jsonl"))
    parser.add_argument("--public-dir", default="")
    parser.add_argument("--per-100", type=float, default=None, help="argus.model_only_per_100 (default: settings)")
    parser.add_argument("--no-surface-guard", action="store_true")
    parser.add_argument("--no-mention-guard", action="store_true")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    base = ArgusConfig()
    config = ArgusConfig(model_only_per_100=base.model_only_per_100 if args.per_100 is None else args.per_100,
                         surface_guard=not args.no_surface_guard, mention_guard=not args.no_mention_guard)
    saved = [json.loads(line) for line in Path(args.results).read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = {row["id"]: row for row in evaluation.load(args.corpus_file)}
    folder = Path(args.public_dir) if args.public_dir else public_data.default_folder()
    sets = sorted({item.get("set", "corpus") for item in saved})
    for name in sets:
        if name != "corpus" and (folder / ("logic" if name.startswith("logic") else name)).exists():
            rows.update({row["id"]: row for row in public_data.load(name, folder)})
    results: dict[str, list] = {name: [] for name in sets}
    for item in saved:
        row = rows.get(item["id"])
        if row is None:
            continue
        results[item.get("set", "corpus")].append((row, rescore(row["text"], row.get("lang", ""), item["report"], config)))
    metrics = {"config": {"model_only_per_100": config.model_only_per_100, "surface_guard": config.surface_guard,
                          "mention_guard": config.mention_guard}}
    for name, pairs in results.items():
        if not pairs:
            continue
        value = evaluation.score(pairs) if name == "corpus" else public_data.score(pairs, name)
        value.pop("per_technique", None)
        metrics[name] = value
    print(json.dumps(metrics, ensure_ascii=False, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
