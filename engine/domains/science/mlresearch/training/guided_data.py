"""
PC-5.4, the Data step of the Training page's guided path ("from my data to a model",
interface/js/components/training_guided*.js): a dataset picked or dropped, checked by the dataset importer's own dry
run, made training-ready by the importer, and its sample confirmed as read (what train_lora.py --sample-read does).
Nothing here trains, downloads or touches the GPU; the only writes are a NEW dataset folder (prepare, the importer's
own safety: never into an existing folder) and the sample confirmation beside a dataset (sample_read.json).

  facts(path)                     cheap: a folder with train.jsonl or not, its rows, manifest.json, the sample and
                                  whether it was confirmed as read (train_lora.py's own sample_unread)
  check(path, tokenizer)          the importer's dry run (dataset_import.import_dataset, dry_run): nothing written; the
                                  problems as codes with their numbers, which the page says in plain words with the fix
  prepare(settings, source, name) the importer into a NEW folder of <training_root>/datasets (exact duplicates
                                  dropped, a 10 % validation split when the source has none, sample.md and
                                  manifest.json written); a ready folder is read through its split files only
  confirm_sample(path)            the sample read: scripts/training/trajectory_dataset.py confirm_sample

A ready folder (train.jsonl, validation.jsonl) is read through a temporary folder that links its two split files, so
the importer keeps the folder's own split and never reads the sample, card or reports beside them as data.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.dataset_import.outputs import SAMPLE, TRAIN, VALIDATION

MANIFEST = "manifest.json"
SAMPLE_TEXT_CHARS = 20_000           # the sample shown on the page (sample.md is a few kB)
FEW_ROWS = 100                       # fewer examples than this: the model may learn little
CHECK_MAX_SEQ = 2048                 # the token preview counts the rows longer than this
VALIDATION_RATIO = 0.1


def _lora():
    """scripts/training/train_lora.py as a module (its sample_unread / confirm_sample, never copied)."""
    from engine.domains.science.mlresearch import load_train_lora

    return load_train_lora()


def _rows(path: Path) -> int:
    from engine.domains.science.mlresearch.training import page_catalog

    return page_catalog.lines(path) if path.is_file() else 0


# --------------------------------------------------------------------------- #
# Facts (cheap)
# --------------------------------------------------------------------------- #

def facts(path: str | Path) -> dict[str, Any]:
    """What the Data step shows at once: exists, ready (train.jsonl), rows, manifest, the sample and its reading."""
    target = Path(str(path or "")).expanduser()
    if not str(path or "").strip() or not target.exists():
        return {"path": str(target), "name": target.name, "exists": False, "ready": False}
    folder = target if target.is_dir() else None
    ready = folder is not None and (folder / TRAIN).is_file()
    out: dict[str, Any] = {"path": str(target), "name": target.name, "exists": True,
                           "kind": "folder" if folder else "file", "ready": ready}
    if not ready:
        return out
    sample = folder / SAMPLE
    unread = _lora().sample_unread(folder)
    text = ""
    if sample.is_file():
        with sample.open(encoding="utf-8", errors="replace") as handle:
            text = handle.read(SAMPLE_TEXT_CHARS)
    out.update({"train": _rows(folder / TRAIN), "validation": _rows(folder / VALIDATION),
                "manifest": (folder / MANIFEST).is_file(), "sample": text, "has_sample": sample.is_file(),
                "sample_read": not unread, "unread": unread})
    return out


# --------------------------------------------------------------------------- #
# The check (the importer's dry run)
# --------------------------------------------------------------------------- #

def _link(source: Path, target: Path) -> None:
    """A link to a split file (a hard link where symbolic links need rights, a copy as the last resort)."""
    try:
        os.symlink(source, target)
    except (OSError, NotImplementedError):
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)


@contextmanager
def _source_of(path: Path) -> Iterator[Path]:
    """What the importer reads: a ready folder through its split files only, anything else as it is."""
    if not (path.is_dir() and (path / TRAIN).is_file()):
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="carlegid-guided-") as folder:
        for name in (TRAIN, VALIDATION):
            if (path / name).is_file():
                _link((path / name).resolve(), Path(folder) / name)
        yield Path(folder)


def _problem(code: str, level: str, fix: str = "", **numbers: Any) -> dict[str, Any]:
    return {"code": code, "level": level, "fix": fix, **numbers}


def problems_of(report: dict, ready: bool, known: dict) -> list[dict[str, Any]]:
    """The import report in codes the page words (level block / warn / info; fix: what the page offers)."""
    rows = report.get("rows") or {}
    dedupe, tokens = report.get("dedupe") or {}, report.get("tokens") or {}
    across = int(dedupe.get("exact_kept_across_splits") or 0)
    leaking = str(report.get("leakage_verdict") or "").startswith("LEAKAGE")
    kept = int(rows.get("kept") or 0)
    found = []
    if not ready:
        found.append(_problem("not_ready", "block", "prepare"))
    elif not known.get("manifest"):
        found.append(_problem("no_manifest", "block", "prepare"))
    elif not known.get("sample_read"):
        found.append(_problem("sample_unread", "block", "read_sample"))
    if not kept:
        found.append(_problem("no_rows", "block", "format"))
    if rows.get("dropped"):
        reasons = [{"reason": reason, "count": item.get("count", 0)}
                   for reason, item in list((rows.get("dropped_by_reason") or {}).items())[:3]]
        found.append(_problem("dropped", "warn", "prepare", count=int(rows["dropped"]), reasons=reasons))
    if dedupe.get("exact_found"):
        found.append(_problem("duplicates", "warn", "prepare", count=int(dedupe["exact_found"])))
    if across or leaking:
        found.append(_problem("leakage", "warn", "prepare", count=across))
    if ready and kept and not known.get("validation"):           # the folder's own split, not the dry run's
        found.append(_problem("no_validation", "warn", "prepare"))
    if 0 < kept < FEW_ROWS:
        found.append(_problem("few_rows", "warn", "more_data", count=kept, wanted=FEW_ROWS))
    if (report.get("format") or {}).get("kind") == "text":
        found.append(_problem("text_only", "warn", "full_form"))
    if tokens.get("over_max_seq_total"):
        found.append(_problem("long_rows", "info", "", count=int(tokens["over_max_seq_total"]),
                              max_seq=int(tokens.get("max_seq") or CHECK_MAX_SEQ)))
    return found


def check(path: str | Path, tokenizer: str = "") -> dict[str, Any]:
    """The importer's dry run of a dataset (nothing written): format, rows, splits, tokens, the problems."""
    from engine.domains.science.mlresearch.dataset_import import ImportOptions, import_dataset

    target = Path(str(path or "")).expanduser()
    if not str(path or "").strip() or not target.exists():
        raise ValueError(f"{target}: no such file or folder")
    known = facts(target)
    model = Path(tokenizer).expanduser() if tokenizer else None
    options = ImportOptions(validation_ratio=VALIDATION_RATIO, max_seq=CHECK_MAX_SEQ, sample_size=0,
                            tokenizer=str(model) if model is not None and model.is_dir() else "")
    with _source_of(target) as source:
        result = import_dataset(source, options, dry_run=True)
    report = result.report
    rows, tokens = report.get("rows") or {}, report.get("tokens") or {}
    return {"path": str(target), "ready": known["ready"], "facts": known,
            "format": {key: (report.get("format") or {}).get(key) for key in ("detected", "kind")},
            "rows": {key: rows.get(key, 0) for key in ("read", "kept", "dropped")},
            "splits": {key: (report.get("splits") or {}).get(key, 0) for key in ("train", "validation")},
            "tokens": {key: tokens.get(key) for key in ("method", "median", "p95", "max", "max_seq",
                                                        "over_max_seq_total") if tokens.get(key) is not None},
            "problems": problems_of(report, known["ready"], known), "notes": list(report.get("warnings") or []),
            "seconds": (report.get("timings_s") or {}).get("total")}


# --------------------------------------------------------------------------- #
# Prepare, the sample read
# --------------------------------------------------------------------------- #

def _summary(report: dict) -> dict[str, Any]:
    rows, dedupe = report.get("rows") or {}, report.get("dedupe") or {}
    return {"kept": rows.get("kept", 0), "dropped": rows.get("dropped", 0),
            "duplicates_dropped": dedupe.get("exact_dropped", 0),
            "splits": {key: (report.get("splits") or {}).get(key, 0) for key in ("train", "validation")},
            "format": (report.get("format") or {}).get("detected")}


def prepare(settings: Any, source: str | Path, name: str = "", tokenizer: str = "") -> dict[str, Any]:
    """The importer into a NEW folder of the training datasets: (folder, cached, summary, its facts)."""
    from engine.domains.science.mlresearch.dataset_import import ImportOptions, default_root, import_dataset

    target = Path(str(source or "")).expanduser()
    if not str(source or "").strip() or not target.exists():
        raise ValueError(f"{target}: no such file or folder")
    root = default_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    model = Path(tokenizer).expanduser() if tokenizer else None
    options = ImportOptions(validation_ratio=VALIDATION_RATIO, dedupe="exact", max_seq=CHECK_MAX_SEQ,
                            name=(name or target.stem).strip()[:60],
                            tokenizer=str(model) if model is not None and model.is_dir() else "")
    with _source_of(target) as what:        # the new folder is always one of CarlEgid's datasets: never written into
        #                                     the source's folder, deep inside its own data when that is an ancestor
        result = import_dataset(what, options, root=root, allow_inside_source=True)
    return {"folder": str(result.folder), "cached": result.cached, "summary": _summary(result.report),
            "facts": facts(result.folder)}


def prepare_upload(settings: Any, filename: str, data: bytes, name: str = "") -> dict[str, Any]:
    """A dropped file: kept in a hidden staging folder of the datasets only while the importer reads it."""
    from engine.domains.science.mlresearch.dataset_import import default_root
    from engine.domains.science.mlresearch.dataset_import.sources import DOCUMENT_SUFFIXES, TABLE_SUFFIXES

    clean = Path(str(filename or "")).name.strip()
    if not clean or clean.startswith(".") or Path(clean).suffix.lower() not in (*TABLE_SUFFIXES, *DOCUMENT_SUFFIXES):
        raise ValueError(f"{clean or 'the file'}: not a dataset or document format CarlEgid reads")
    root = default_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".upload-", dir=root))
    try:
        (staging / clean).write_bytes(data)
        return prepare(settings, staging / clean, name or Path(clean).stem)
    finally:
        shutil.rmtree(staging, ignore_errors=True)          # only the upload's own staging copy


def confirm_sample(path: str | Path) -> dict[str, Any]:
    """Records that the sample of a ready dataset was read (sample_read.json): its sha256 and the facts after."""
    folder = Path(str(path or "")).expanduser()
    known = facts(folder)
    if not known["ready"]:
        raise ValueError(f"{folder}: not a training folder (train.jsonl)")
    if not known.get("manifest") or not known.get("has_sample"):
        raise ValueError(f"{folder}: no sample.md and manifest.json: prepare the dataset first")
    digest = _lora().confirm_sample(folder)
    return {"sha256": digest, "facts": facts(folder)}
