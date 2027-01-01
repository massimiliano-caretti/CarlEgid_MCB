"""
CA-6: the data of a LlamaFactory recipe (lora_recipe_yaml.py). Each dataset of its dataset_info.json is imported by
CarlEgid's own importer (dataset_import/llamafactory.py, cached like any import); every row is checked against the
sets CarlEgid never trains on, the rows kept go into one folder train_lora.py --data reads, and the facts of each step
go into the run manifest.

  HeldOut.load(frozen_dir, bench_dir)  the held-out sets: the frozen evaluation set (frozen_holdout.py: the
                                       example's content hash, export_trajectories.example_digest), the coding-bench
                                       tasks (trajectory_filters.BenchIndex: prompt hash, contained prompt, task id)
                                       and their repositories (every text file of a task's repo/ and hidden/, by the
                                       sha256 of its normalised text, matched against each message and each fenced
                                       code block of a row)
  held.reason(messages)                why a row is held out ("" when it is not)
  prepare(spec, settings, name)        (the data folder, its facts: provenance, split, template, transforms,
                                       held_out). The folder <datasets>/recipe-<name>-<version> holds train.jsonl,
                                       validation.jsonl, sample.md (read it before --train, as for any import),
                                       manifest.json and recipe_data.json; the same rows reuse the same folder.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[2]
BENCH_DIR = PROJECT_DIR / "bench"
FROZEN = ("training", "frozen_evaluation")             # under paths.data_dir, as export_trajectories.py writes it
MIN_FILE_CHARS = 40                                     # a shorter repository file (an empty __init__.py) matches nothing
MAX_FILE_BYTES = 512 * 1024
FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
SAMPLE_ROWS = 20
TEMPLATE_NOTE = ("CarlEgid renders every example with the base model's own chat template (tokenizer_config.json); "
                 "LlamaFactory's named templates are not used")


class HeldOut:
    """The rows a recipe must never train on."""

    def __init__(self, digests: set[str] | None = None, files: dict[str, str] | None = None, bench: Any = None,
                 summary: dict | None = None):
        from export_trajectories import example_digest

        self.digests, self.files, self.bench = digests or set(), files or {}, bench
        self.summary, self._digest = summary or {}, example_digest

    @classmethod
    def load(cls, frozen_dir: Path | None, bench_dir: Path | None) -> "HeldOut":
        from frozen_holdout import FrozenSet
        from trajectory_filters import BENCH_SUITES, BenchIndex, normalised, text_sha256

        frozen = FrozenSet.load(Path(frozen_dir)) if frozen_dir else None
        root = Path(bench_dir) if bench_dir and Path(bench_dir).is_dir() else None
        bench = BenchIndex.load(root) if root else None
        files: dict[str, str] = {}
        for suite in BENCH_SUITES.values() if root else ():
            for spec in sorted((root / suite).glob("*/task.yaml")):
                for part in ("repo", "hidden"):
                    for path in sorted((spec.parent / part).rglob("*")):
                        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                            continue
                        try:
                            text = path.read_text(encoding="utf-8")
                        except (UnicodeDecodeError, OSError):
                            continue
                        if len(normalised(text)) >= MIN_FILE_CHARS:
                            files.setdefault(text_sha256(text), f"{suite}/{path.relative_to(root / suite)}")
        summary = {"frozen_evaluation": frozen.summary("used") if frozen else
                   {"status": "none written yet", "folder": str(frozen_dir or "")},
                   "bench": {"folder": str(root or bench_dir or ""), "tasks": len(bench.tasks) if bench else 0,
                             "repository_files": len(files)}}
        return cls(frozen.digests if frozen else set(), files, bench, summary)

    def reason(self, messages: list[dict]) -> str:
        from trajectory_filters import text_sha256

        if not messages:
            return ""
        if self.digests and self._digest(messages) in self.digests:
            return "frozen_evaluation"
        if self.bench is not None and self.bench.match(messages):
            return "bench_task"
        if self.files:
            for message in messages:
                content = message.get("content")
                if isinstance(content, str) and any(text_sha256(unit) in self.files
                                                    for unit in (content, *FENCE.findall(content))):
                    return "bench_repository"
        return ""


# --------------------------------------------------------------------------- #
# The recipe's data folder
# --------------------------------------------------------------------------- #

def _version(bodies: dict[str, str]) -> str:
    """trajectory_dataset.dataset_version's formula over the two split files."""
    digest = hashlib.sha256()
    for name in ("train.jsonl", "validation.jsonl"):
        digest.update(name.encode() + b"\0" + bodies[name].encode("utf-8") + b"\0")
    return digest.hexdigest()


def _arrow_python(settings: Any) -> str:
    try:
        from engine.domains.science.mlresearch import training_python
        return training_python(settings)
    except Exception:                                   # no agent settings: this Python reads Parquet or says so
        return ""


def _entry(dataset_dir: Path, name: str) -> dict:
    info = dataset_dir / "dataset_info.json"
    return {"path": str(info), "sha256": hashlib.sha256(info.read_bytes()).hexdigest(),
            "entry": json.loads(info.read_text(encoding="utf-8")).get(name)}


def _write(folder: Path, bodies: dict[str, str], facts: dict) -> None:
    """The folder, built in a hidden sibling and renamed into place (a failed write leaves nothing)."""
    from engine.domains.science.mlresearch.dataset_import import outputs

    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{folder.name}.partial-", dir=folder.parent))
    try:
        for name, body in bodies.items():
            outputs.write_text(staging / name, body)
        train = [json.loads(line) for line in bodies["train.jsonl"].splitlines()[:SAMPLE_ROWS]]
        outputs.write_text(staging / "sample.md", outputs.sample_text(train, facts["split"]["train"]))
        outputs.write_json(staging / "recipe_data.json", facts)
        hashed = {name: outputs.file_sha256(staging / name) for name in (*bodies, "sample.md")}
        outputs.write_json(staging / "manifest.json", {"kind": "recipe", "files": hashed,
                                                        "dataset_version": facts["dataset_version"],
                                                        "counts": {"train": facts["split"]["train"],
                                                                   "validation": facts["split"]["validation"]}})
        staging.rename(folder)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def prepare(spec: dict, settings: Any, name: str, frozen_dir: Path | None = None,
            bench_dir: Path | None = None) -> tuple[Path, dict]:
    """spec: lora_recipe_yaml.translate's "data" (datasets, dataset_dir, val_size, seed, max_samples, cutoff_len,
    template). ValueError from the import (a name not in dataset_info.json, a remote source...)."""
    from engine.domains.science.mlresearch.dataset_import import ImportOptions, default_root, import_dataset
    from engine.domains.science.mlresearch.dataset_import import llamafactory

    root, dataset_dir = default_root(settings), Path(spec["dataset_dir"])
    if frozen_dir is None:
        frozen_dir = Path(settings.paths.data_dir).joinpath(*FROZEN)
    held = HeldOut.load(frozen_dir, BENCH_DIR if bench_dir is None else bench_dir)
    lines: dict[str, list[str]] = {"train": [], "validation": []}
    excluded: dict[str, int] = {}
    provenance, transforms, by_dataset, over = [], [], [], 0
    for dataset in spec["datasets"]:
        files, fields = llamafactory.read_entry(dataset_dir, dataset)
        options = ImportOptions(validation_ratio=spec["val_size"], seed=spec["seed"], end=spec["max_samples"],
                                max_seq=spec["cutoff_len"] or 2048, name=dataset, **fields)
        result = import_dataset(files[0] if len(files) == 1 else files, options, root=root,
                                arrow_python=_arrow_python(settings))
        report = result.report
        provenance.append({"name": dataset, "dataset_info": _entry(dataset_dir, dataset),
                           "files": [{"path": s["path"], "bytes": s.get("bytes"), "sha256": s.get("sha256")}
                                     for s in report["sources"]],
                           "import_folder": str(result.folder), "import_key": report["import_key"],
                           "cached": result.cached})
        rows = report["rows"]
        transforms.append({"step": "import", "dataset": dataset, "formatting": fields["format"],
                           "mapping": fields["mapping"], "tags": fields["tags"], "to": "chat messages",
                           "rows": {"read": rows["read"], "kept": rows["kept"], "dropped": rows["dropped"]},
                           "max_samples": spec["max_samples"], "dedupe": report["dedupe"]["mode"]})
        over += int((report.get("tokens") or {}).get("over_max_seq_total") or 0)
        counts = {"name": dataset, "method": report["splits"]["method"]}
        for split in lines:
            path = Path(result.folder) / f"{split}.jsonl"
            kept = 0
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                why = held.reason(json.loads(line).get("messages") or [])
                if why:
                    excluded[why] = excluded.get(why, 0) + 1
                else:
                    lines[split].append(line)
                    kept += 1
            counts[split] = kept
        by_dataset.append(counts)
    bodies = {f"{split}.jsonl": "".join(line + "\n" for line in rows) for split, rows in lines.items()}
    version = _version(bodies)
    slug = re.sub(r"[^\w.-]+", "_", name).strip("._")[:40] or "recipe"
    folder = root.resolve() / f"recipe-{slug}-{version[:12]}"
    total = sum(excluded.values())
    facts = {
        "data_folder": str(folder), "dataset_version": version,
        "provenance": {"dataset_dir": str(dataset_dir), "datasets": provenance},
        "split": {"val_size": spec["val_size"], "seed": spec["seed"], "train": len(lines["train"]),
                  "validation": len(lines["validation"]), "by_dataset": by_dataset},
        "template": {"recipe": spec["template"] or "", "applied": TEMPLATE_NOTE},
        "held_out": {"excluded": total, "by_reason": excluded, "sets": held.summary},
        "transforms": [*transforms,
                       {"step": "held_out_exclusion", "excluded": total, "by_reason": excluded},
                       {"step": "chat_template", "template": spec["template"] or "", "applied": TEMPLATE_NOTE},
                       {"step": "truncation", "cutoff_len": spec["cutoff_len"] or None,
                        "rows_over_cutoff": over if spec["cutoff_len"] else None,
                        "how": "each example rendered, then cut to the run's sequence length (its first tokens kept)"}],
    }
    if not (folder / "manifest.json").is_file():
        _write(folder, bodies, facts)
    return folder, facts


__all__ = ["HeldOut", "prepare"]
