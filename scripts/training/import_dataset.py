"""
Import a local dataset or documents for LoRA fine-tuning (UNS-3): JSONL / JSON / CSV / TSV / Parquet tables in the
alpaca, sharegpt, messages (chatml / OpenAI) or prompt / response layouts, or PDF / DOCX / TXT / Markdown documents as
text-only rows, into a NEW folder of train.jsonl / validation.jsonl that train_lora.py --data reads.

  python scripts/training/import_dataset.py data.csv --map user=question --map assistant=answer --dry-run
  python scripts/training/import_dataset.py chats.jsonl --base-model ~/models/Qwen3-8B --max-seq 4096
  python scripts/training/import_dataset.py manuals/ --name manuals --out ~/datasets/manuals
  python scripts/training/import_dataset.py --dataset-info LlamaFactory/data --dataset alpaca_en_demo

--dry-run prints the report and the token preview and writes nothing. The same input with the same options is
converted once: the next run returns the cached folder at once. An existing folder is never written into. Before the
first training, read the folder's sample.md, then: train_lora.py --data <folder> --sample-read.
The engine: engine/domains/science/mlresearch/dataset_import.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))

from engine.domains.science.mlresearch.dataset_import import (  # noqa: E402
    FORMATS,
    ImportOptions,
    default_root,
    import_dataset,
)
from engine.domains.science.mlresearch.dataset_import.options import DEDUPE_MODES  # noqa: E402

ERRORS = (ValueError, OSError)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import a dataset or documents for LoRA fine-tuning (a new folder "
                                                 "of train.jsonl / validation.jsonl)")
    parser.add_argument("source", nargs="*", help="data files, documents or a folder")
    parser.add_argument("--dataset-info", default="", help="LlamaFactory's dataset_info.json (or its folder): the "
                        "source, format, columns and tags of --dataset come from it (CA-6)")
    parser.add_argument("--dataset", default="", help="the name in --dataset-info (without it: the names listed)")
    parser.add_argument("--out", help="the NEW dataset folder (default: <root>/<name>-<key>)")
    parser.add_argument("--root", help="the datasets folder with the cache index (default: <training_dir>/datasets)")
    parser.add_argument("--format", choices=FORMATS, default="auto")
    parser.add_argument("--map", action="append", default=[], metavar="TARGET=COLUMN",
                        help="column mapping: system / user / assistant, instruction / input / output, or one of "
                             "messages / conversations / text (repeat it)")
    parser.add_argument("--system-prompt", default="", help="a system message put first in every conversation")
    parser.add_argument("--start", type=int, default=0, help="first source row (0-based)")
    parser.add_argument("--end", type=int, help="row after the last one (exclusive)")
    parser.add_argument("--validation-ratio", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-given-splits", action="store_true", help="pool the source's own train / validation "
                        "files and split them by ratio")
    parser.add_argument("--dedupe", choices=DEDUPE_MODES, default="report", help="report duplicates (default), or "
                        "drop the exact / the exact and near ones")
    parser.add_argument("--near-threshold", type=float, default=0.8)
    parser.add_argument("--near-max-rows", type=int, default=200_000, help="the near-duplicate check runs up to "
                        "this many rows (0: off)")
    parser.add_argument("--max-seq", type=int, default=2048, help="the token preview counts the rows over this")
    parser.add_argument("--base-model", default="", help="LOCAL base model folder: its tokenizer measures the rows")
    parser.add_argument("--chunk-chars", type=int, default=0, help="documents: characters per text row")
    parser.add_argument("--sample-size", type=int, default=20)
    parser.add_argument("--name", default="")
    parser.add_argument("--arrow-python", default="", help="a Python with pyarrow for Parquet (default: the training "
                        "Python, mlresearch.python)")
    parser.add_argument("--allow-inside-source", action="store_true", help="allow the output inside a source folder")
    parser.add_argument("--dry-run", action="store_true", help="print the report and the preview, write nothing")
    parser.add_argument("--json", action="store_true", help="print the whole report as JSON")
    return parser


def _settings():
    try:
        from engine.core.settings import get_settings
        return get_settings()
    except Exception:                                   # no readable configuration: the documented defaults
        from types import SimpleNamespace

        from engine.core.settings import MlResearchSettings
        return SimpleNamespace(mlresearch=MlResearchSettings(), paths=SimpleNamespace(data_dir=PROJECT_DIR / "data"),
                               agent=SimpleNamespace(python_executable=""))


def options_of(args: argparse.Namespace, preset: dict | None = None) -> ImportOptions:
    preset = preset or {}
    mapping = dict(preset.get("mapping") or {})
    for item in args.map:
        target, _, column = item.partition("=")
        if not column:
            raise ValueError(f"--map {item}: write TARGET=COLUMN")
        mapping[target.strip()] = column.strip()
    fmt = preset.get("format", args.format) if args.format == "auto" else args.format
    return ImportOptions(format=fmt, mapping=mapping, tags=dict(preset.get("tags") or {}),
                         system_prompt=args.system_prompt, start=args.start,
                         end=args.end, validation_ratio=args.validation_ratio, seed=args.seed,
                         keep_given_splits=not args.no_given_splits, dedupe=args.dedupe,
                         near_threshold=args.near_threshold, near_max_rows=args.near_max_rows, max_seq=args.max_seq,
                         tokenizer=args.base_model, chunk_chars=args.chunk_chars, sample_size=args.sample_size,
                         name=args.name)


def summary_lines(result) -> list[str]:
    report = result.report
    rows, splits, tokens, dedupe = report["rows"], report["splits"], report["tokens"], report["dedupe"]
    lines = [f"Format: {report['format']['detected']} ({report['format']['evidence']}), {report['format']['kind']} rows",
             f"Rows: {rows['read']} read, {rows['kept']} kept, {rows['dropped']} dropped"
             f"{', ' + str(rows['before_start']) + ' before the range' if rows['before_start'] else ''}"
             f"{', stopped at the range end' if rows['stopped_at_range_end'] else ''}"]
    lines += [f"  dropped, {reason}: {value['count']} (e.g. {value['examples'][:3]})"
              for reason, value in rows["dropped_by_reason"].items()]
    lines.append(f"Split: train {splits['train']}, validation {splits['validation']} ({splits['method']})")
    lines.append(f"Duplicates ({dedupe['mode']}): exact {dedupe['exact_found']} found, {dedupe['exact_dropped']} "
                 f"dropped; near: {dedupe.get('near_found', '-')} found, {dedupe.get('near_dropped', 0)} dropped "
                 f"[{dedupe['near'][:60]}]; {report.get('leakage_verdict', '')}")
    if tokens.get("rows"):
        lines.append(f"Tokens ({tokens['method']}{'' if tokens['exact'] else ', NOT exact'}): min {tokens['min']}, "
                     f"median {tokens['median']:g}, p95 {tokens['p95']:g}, max {tokens['max']}; "
                     f"{tokens['over_max_seq_total']} rows over max_seq {tokens['max_seq']}")
    if tokens.get("note"):
        lines.append(f"  tokenizer note: {tokens['note']}")
    lines += [f"Warning: {text}" for text in report["warnings"]]
    timings = report.get("timings_s") or {}
    if report["cache"].get("hit"):
        lines.append(f"Cached: the same import is in {report['cache']['from']} ({report['cache']['lookup_s']} s)")
    elif timings:
        lines.append("Time: " + ", ".join(f"{k} {v} s" for k, v in timings.items()))
    if result.folder and not report.get("dry_run"):
        lines.append(f"Folder: {result.folder}")
        lines.append(f"Before the first training read {Path(result.folder) / 'sample.md'}, then: python "
                     f"scripts/training/train_lora.py --data {result.folder} --sample-read")
    elif report.get("dry_run"):
        lines.append("Dry run: nothing written.")
    return lines


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = _settings()
    try:
        preset: dict = {}
        if args.dataset_info:
            from engine.domains.science.mlresearch.dataset_import import llamafactory
            if not args.dataset:
                for row in llamafactory.entries(args.dataset_info):
                    print(f"{row['name']}: {row['formatting']} {row['file']}"
                          + (f"  (not imported: {row['problem']})" if row["problem"] else ""))
                return 0
            files, preset = llamafactory.read_entry(args.dataset_info, args.dataset)
            args.source = [str(path) for path in files] + list(args.source)
            args.name = args.name or args.dataset
        if not args.source:
            raise ValueError("give the data files (or --dataset-info with --dataset)")
        options = options_of(args, preset)
        root = Path(args.root).expanduser() if args.root else default_root(settings)
        arrow_python = args.arrow_python
        if not arrow_python:
            from engine.domains.science.mlresearch import training_python
            arrow_python = training_python(settings)
        result = import_dataset(args.source if len(args.source) > 1 else args.source[0], options, out=args.out,
                                root=root, dry_run=args.dry_run, arrow_python=arrow_python,
                                allow_inside_source=args.allow_inside_source)
    except ERRORS as exc:
        print(f"Not imported: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result.to_dict(), indent=1, ensure_ascii=False, default=str) if args.json
          else "\n".join(summary_lines(result)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
