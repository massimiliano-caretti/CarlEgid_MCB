"""
import_dataset(): sources in, a NEW training-ready folder out (or, with dry_run, only the report).

Safety: an existing folder is never written into or replaced; nothing is written inside a source folder unless
allow_inside_source; the result is built in a hidden sibling folder and renamed into place at the end, so a failed
import leaves nothing half-written. A cached import (cache.py) is returned as it is, or copied into the new folder
asked for.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch import datasets
from engine.domains.science.mlresearch.dataset_import import cache, convert, outputs, sources, tokens
from engine.domains.science.mlresearch.dataset_import.options import ImportOptions

DATASETS = "datasets"
COPIED = (outputs.TRAIN, outputs.VALIDATION, outputs.SAMPLE, outputs.CARD, cache.MANIFEST)


class ImportTargetError(ValueError):
    """The output folder cannot be used (it exists, or it is inside a source folder)."""


@dataclass
class ImportResult:
    folder: Path | None              # the dataset folder (None: a dry run without a cached result)
    report: dict
    cached: bool = False             # the conversion was not redone
    written: bool = False            # a new folder was written by this call

    def to_dict(self) -> dict:
        return {"folder": str(self.folder) if self.folder else None, "cached": self.cached, "written": self.written,
                "report": self.report}


def default_root(settings: Any) -> Path:
    """Where imported datasets go by default: <training_dir>/datasets (beside the runs in <training_dir>/lora)."""
    from engine.domains.science.mlresearch.training.run_record import training_root

    return training_root(settings) / DATASETS


# --------------------------------------------------------------------------- #
# The entry point
# --------------------------------------------------------------------------- #

def import_dataset(source: str | Path | list, options: ImportOptions | None = None, *, out: str | Path | None = None,
                   root: str | Path | None = None, dry_run: bool = False, arrow_python: str = "",
                   allow_inside_source: bool = False) -> ImportResult:
    """
    Converts `source` (a file, a list of files, or a folder) into train.jsonl / validation.jsonl + report, card,
    sample and manifest. `out` names the new folder; without it the folder is <root>/<name>-<key>. `root` (the
    datasets folder, default_root()) also holds the cache index. `arrow_python`: a Python with pyarrow for Parquet
    when this one lacks it.
    """
    options = options or ImportOptions()
    options.check()
    started = time.perf_counter()
    files = sources.resolve(source)
    fingerprint = cache.fingerprint([f.path for f in files])
    key = cache.import_key(fingerprint, options.to_dict(),
                           cache.fingerprint(tokens.tokenizer_files(options.tokenizer)))
    hashed = time.perf_counter() - started
    root_path = Path(root).expanduser() if root else None
    hit = cache.find(root_path, key)
    if hit is not None:
        return _from_cache(hit, out, root_path, key, dry_run, files, allow_inside_source, started)
    target = None if dry_run else _target(out, root_path, options, key, files, allow_inside_source)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.partial-", dir=target.parent)) if target else None
    try:
        report, done = _convert(files, options, staging, key, fingerprint, arrow_python)
        report["timings_s"] = {"hash": round(hashed, 3), **done.timings}
        if staging is not None:
            _finish(staging, report, done, key, options, source, files)
            if target.exists():
                raise ImportTargetError(f"{target} appeared during the import: nothing replaced")
            staging.rename(target)
        report["timings_s"]["total"] = round(time.perf_counter() - started, 3)
    except BaseException:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)      # only the import's own unfinished folder
        raise
    if target is not None:
        outputs.write_json(target / outputs.REPORT, report)
        if root_path is not None:
            cache.remember(root_path, key, target)
    return ImportResult(target, report, cached=False, written=target is not None)


# --------------------------------------------------------------------------- #
# Target folder
# --------------------------------------------------------------------------- #

def _slug(options: ImportOptions, files: list[sources.SourceFile]) -> str:
    name = options.name or (files[0].path.parent.name if len(files) > 1 else files[0].path.stem)
    return re.sub(r"[^\w.-]+", "_", name).strip("._")[:60] or "dataset"


def _target(out, root: Path | None, options: ImportOptions, key: str, files: list[sources.SourceFile],
            allow_inside_source: bool) -> Path:
    if out:
        target = Path(out).expanduser().resolve()
        if target.exists():
            raise ImportTargetError(f"{target} exists: an import never writes into or replaces a folder; give a new "
                                    "one")
    elif root is not None:
        base = root.resolve() / f"{_slug(options, files)}-{key[:12]}"
        target, index = base, 2
        while target.exists():                            # an edited earlier import stays as it is
            target, index = base.with_name(f"{base.name}-{index}"), index + 1
    else:
        raise ImportTargetError("say where the dataset goes: out (a new folder) or root (the datasets folder)")
    if not allow_inside_source:
        for file in files:
            if target.is_relative_to(file.path.parent):
                raise ImportTargetError(f"{target} is inside the source folder {file.path.parent}: nothing is written "
                                        "there unless allow_inside_source")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


# --------------------------------------------------------------------------- #
# Conversion and the files beside it
# --------------------------------------------------------------------------- #

def _split_files(files: list[sources.SourceFile], options: ImportOptions) -> tuple[list, list, bool]:
    """(files imported, test files left out, whether the source's own split is kept)."""
    if not options.keep_given_splits or not any(f.split in ("validation", "test") for f in files):
        return files, [], False
    held_out = [f for f in files if f.split == "test"]
    kept = [f for f in files if f.split != "test"]
    return kept, held_out, any(f.split == "validation" for f in kept)


def _convert(files: list[sources.SourceFile], options: ImportOptions, staging: Path | None, key: str,
             fingerprint: list[dict], arrow_python: str) -> tuple[dict, convert.Converted]:
    used, held_out, given = _split_files(files, options)
    done = convert.run(used, options, staging, given, arrow_python)
    counter = done.counter
    report = {
        "converter": cache.CONVERTER_VERSION, "import_key": key, "dry_run": staging is None,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": [{**fp, "kind": f.kind, "split": f.split} for fp, f in zip(fingerprint, files) if f in used],
        "left_out": [{"path": str(f.path), "why": "test split: kept out for evaluation"} for f in held_out],
        "format": {"detected": done.layout.format, "kind": done.layout.kind, "evidence": done.layout.evidence,
                   "forced": done.layout.forced, "columns": done.layout.columns},
        "rows": done.tally.to_dict(),
        "splits": {**done.writer.counts, "method": done.split_method},
        "dedupe": done.dedupe,
        "tokens": {"method": counter.method, "exact": counter.exact, "note": done.counter_note,
                   "template_failures": counter.template_failures,
                   **tokens.summary(done.lengths, options.max_seq)},
        "warnings": done.tally.warnings, "options": options.to_dict(), "cache": {"hit": False},
    }
    report["leakage_verdict"] = done.leak["verdict"]
    return report, done


def _finish(folder: Path, report: dict, done: convert.Converted, key: str, options: ImportOptions, source,
            files: list[sources.SourceFile]) -> None:
    outputs.write_text(folder / outputs.SAMPLE, outputs.sample_text(done.sample, done.tally.kept))
    single = Path(source).expanduser() if not isinstance(source, (list, tuple)) else None
    licence = datasets.read_licence(single) if single is not None and single.is_dir() else None
    name = options.name or _slug(options, files)
    outputs.write_text(folder / outputs.CARD, outputs.card_text(name, folder, done.writer.counts, done.leak,
                                                                licence, report))
    manifest = outputs.write_manifest(folder, key, report)
    report["output"] = {"files": manifest["files"], "dataset_version": manifest["dataset_version"]}


def _from_cache(hit: Path, out, root: Path | None, key: str, dry_run: bool, files, allow_inside_source: bool,
                started: float) -> ImportResult:
    """The earlier import of the same input and options: returned as it is, or copied into the new `out`."""
    report = json.loads((hit / outputs.REPORT).read_text(encoding="utf-8"))
    report["cache"] = {"hit": True, "from": str(hit), "lookup_s": round(time.perf_counter() - started, 3)}
    if dry_run or not out:
        return ImportResult(hit, report, cached=True, written=False)
    target = _target(out, root, ImportOptions(), key, files, allow_inside_source)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.partial-", dir=target.parent))
    try:
        for name in COPIED:
            shutil.copyfile(hit / name, staging / name)
            outputs.owner_only(staging / name)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    report["cache"]["copy_s"] = round(time.perf_counter() - started, 3)
    outputs.write_json(target / outputs.REPORT, report)
    if root is not None:
        cache.remember(root, key, target)
    return ImportResult(target, report, cached=True, written=True)
