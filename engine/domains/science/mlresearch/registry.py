"""
Experiment registry of a project, in the MLflow FILE-STORE layout (so `mlflow ui --backend-store-uri <project>/mlruns`
and any MLflow reader open it, while CarlEgid needs no MLflow at all):

  <project>/mlruns/<experiment id>/meta.yaml                    experiment name and id
  <project>/mlruns/<experiment id>/<run id>/meta.yaml           run name, status, start / end times
                                          /params/<key>          one value per file (the run's config, flattened)
                                          /metrics/<key>         lines "timestamp value step"
                                          /tags/<key>            git commit, dirty flag, seed, data hash, source
                                          /artifacts/            manifest.json (artefact paths + sha256),
                                                                 reproducibility.json (engine/domains/science/mlresearch/repro.py)

Every run records its config, git commit (and whether the tree had uncommitted changes), seed, the hash of its data,
its metrics and the list of its artefacts. Runs are only ADDED: nothing in the store is ever rewritten or deleted.

Groups: runs with the same params except the seed are one configuration; compare() tests configurations against a
baseline with engine/domains/science/mlresearch/stats.py (paired by seed when the seeds match), ablation() lists the configurations
that differ from the base in exactly ONE param with their effect, curves() returns metric series for the charts.
TensorBoard event files (engine/domains/science/mlresearch/formats.py) and wandb offline runs (files/config.yaml +
files/wandb-summary.json) are imported as new runs.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

import yaml

from engine.domains.science.mlresearch import stats

STORE = "mlruns"
SEED_KEYS = ("seed", "random_seed", "rng_seed")
MAX_RUNS = 5000
_SAFE_KEY = "".join(chr(c) for c in range(128) if chr(c).isalnum()) + "_-. /"


class RegistryError(ValueError):
    """The registry or a run is missing / invalid (the message says what)."""


def _key(name: str) -> str:
    cleaned = "".join(ch if ch in _SAFE_KEY else "_" for ch in str(name)).strip(" /.")
    if not cleaned or ".." in cleaned:
        raise RegistryError(f"invalid name {name!r}")
    return cleaned.replace(" ", "_")


def flatten(config: Any, prefix: str = "") -> dict[str, str]:
    """{"optim": {"lr": 0.001}} -> {"optim.lr": "0.001"} (MLflow params are strings)."""
    out: dict[str, str] = {}
    if isinstance(config, dict):
        for key, value in config.items():
            out.update(flatten(value, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(config, (list, tuple)):
        out[prefix] = json.dumps(config, ensure_ascii=False)
    elif prefix:
        out[prefix] = "" if config is None else str(config)
    return out


def file_hash(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while data := handle.read(chunk):
            digest.update(data)
    return digest.hexdigest()


def data_hash(paths: Iterable[str | Path]) -> str:
    """One sha256 over the files (folders walked in sorted order): names relative to each root + contents."""
    digest = hashlib.sha256()
    count = 0
    for raw in paths:
        root = Path(raw)
        files = sorted(p for p in root.rglob("*") if p.is_file()) if root.is_dir() else [root]
        for file in files:
            if not file.is_file():
                raise RegistryError(f"data file not found: {file}")
            relative = file.relative_to(root).as_posix() if root.is_dir() else file.name
            digest.update(relative.encode() + b"\0" + file_hash(file).encode())
            count += 1
    if not count:
        raise RegistryError("no data file to hash")
    return digest.hexdigest()


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def store_of(project: Path, name: str = STORE) -> Path:
    return Path(project) / name


def _experiments(store: Path) -> dict[str, Path]:
    found = {}
    if not store.is_dir():
        return found
    for folder in sorted(store.iterdir()):
        meta = folder / "meta.yaml"
        if folder.is_dir() and meta.is_file():
            try:
                data = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                continue
            found[str(data.get("name") or folder.name)] = folder
    return found


def experiment_folder(store: Path, name: str, create: bool = False) -> Path:
    existing = _experiments(store)
    if name in existing:
        return existing[name]
    if not create:
        raise RegistryError(f"no experiment named {name!r} in {store} (known: {', '.join(existing) or 'none'})")
    numbers = [int(p.name) for p in existing.values() if p.name.isdigit()]
    experiment_id = str(max(numbers, default=0) + 1)
    folder = store / experiment_id
    folder.mkdir(parents=True, exist_ok=False)
    now = int(time.time() * 1000)
    (folder / "meta.yaml").write_text(yaml.safe_dump({
        "artifact_location": (folder.resolve()).as_uri(), "creation_time": now, "experiment_id": experiment_id,
        "last_update_time": now, "lifecycle_stage": "active", "name": name}, sort_keys=False), encoding="utf-8")
    return folder


def _write_new(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8") as handle:                     # never replaces a file
        handle.write(text)


def _metric_lines(values: Any, timestamp: int) -> list[str]:
    """A number, a list of numbers (one per step), or a list of [step, value] pairs."""
    if isinstance(values, (int, float)):
        values = [values]
    lines = []
    for index, item in enumerate(values or []):
        if isinstance(item, (list, tuple)) and len(item) == 2:
            step, value = int(item[0]), float(item[1])
        else:
            step, value = index, float(item)
        lines.append(f"{timestamp} {value!r} {step}")
    if not lines:
        raise RegistryError("a metric without values")
    return lines


def log_run(store: Path, experiment: str, run_name: str, config: dict | None = None,
            metrics: dict[str, Any] | None = None, seed: int | None = None, tags: dict[str, str] | None = None,
            artifacts: Iterable[str | Path] = (), repro: dict | None = None, status: str = "FINISHED") -> dict:
    """A NEW run (never modifies an existing one). Returns its id and folder."""
    folder = experiment_folder(store, experiment, create=True)
    run_id = uuid.uuid4().hex
    run = folder / run_id
    for sub in ("params", "metrics", "tags", "artifacts"):
        (run / sub).mkdir(parents=True)
    now = int(time.time() * 1000)
    params = flatten(config or {})
    if seed is not None:
        params.setdefault("seed", str(int(seed)))
    for key, value in params.items():
        _write_new(run / "params" / _key(key), value)
    for key, values in (metrics or {}).items():
        _write_new(run / "metrics" / _key(key), "\n".join(_metric_lines(values, now)) + "\n")
    all_tags = {"mlflow.runName": run_name, "carlegid.logged_by": "CarlEgid ml_registry", **(tags or {})}
    for key, value in all_tags.items():
        _write_new(run / "tags" / _key(key), str(value))
    manifest = []
    for raw in artifacts:
        path = Path(raw)
        if path.is_file():
            manifest.append({"path": str(path), "size_bytes": path.stat().st_size, "sha256": file_hash(path)})
        else:
            manifest.append({"path": str(path), "missing": True})
    _write_new(run / "artifacts" / "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    if repro:
        _write_new(run / "artifacts" / "reproducibility.json", json.dumps(repro, indent=2, ensure_ascii=False,
                                                                          default=str))
    _write_new(run / "meta.yaml", yaml.safe_dump({
        "artifact_uri": (run / "artifacts").resolve().as_uri(), "end_time": now, "entry_point_name": "",
        "experiment_id": folder.name, "lifecycle_stage": "active", "run_id": run_id, "run_name": run_name,
        "run_uuid": run_id, "source_name": "", "source_type": 4, "source_version": all_tags.get(
            "mlflow.source.git.commit", ""), "start_time": now, "status": {"RUNNING": 1, "FINISHED": 3,
                                                                             "FAILED": 4, "KILLED": 5}.get(status, 3),
        "tags": [], "user_id": ""}, sort_keys=False))
    return {"run_id": run_id, "experiment": experiment, "folder": str(run), "params": len(params),
            "metrics": sorted((metrics or {}).keys()), "artifacts": len(manifest)}


def _read_values(folder: Path) -> dict[str, str]:
    if not folder.is_dir():
        return {}
    return {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8", errors="replace").strip()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def read_metric(path: Path) -> list[tuple[int, float]]:
    points = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                points.append((int(parts[2]) if len(parts) > 2 else len(points), float(parts[1])))
            except ValueError:
                continue
    return points


def runs(store: Path, experiment: str | None = None) -> list[dict]:
    """Every run of the store (or of one experiment): params, tags, last value of each metric, series lengths."""
    found = []
    for name, folder in _experiments(store).items():
        if experiment and name != experiment:
            continue
        for run in sorted(p for p in folder.iterdir() if p.is_dir() and (p / "meta.yaml").is_file()):
            try:
                meta = yaml.safe_load((run / "meta.yaml").read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                continue
            if meta.get("lifecycle_stage") == "deleted":
                continue
            metrics = {}
            series_lengths = {}
            metrics_dir = run / "metrics"
            if metrics_dir.is_dir():
                for file in sorted(p for p in metrics_dir.rglob("*") if p.is_file()):
                    points = read_metric(file)
                    if points:
                        key = file.relative_to(metrics_dir).as_posix()
                        metrics[key] = points[-1][1]
                        series_lengths[key] = len(points)
            found.append({"run_id": run.name, "experiment": name, "run_name": meta.get("run_name") or "",
                          "status": meta.get("status"), "start_time": meta.get("start_time"),
                          "params": _read_values(run / "params"), "tags": _read_values(run / "tags"),
                          "metrics": metrics, "series_points": series_lengths, "folder": str(run)})
            if len(found) >= MAX_RUNS:
                return found
    if experiment and not found and experiment not in _experiments(store):
        raise RegistryError(f"no experiment named {experiment!r} in {store}")
    return found


def _seed(run: dict) -> str | None:
    for key in SEED_KEYS:
        if key in run["params"]:
            return run["params"][key]
    return run["tags"].get("seed")


def configuration(run: dict, group_by: list[str] | None = None) -> str:
    params = {k: v for k, v in run["params"].items() if k not in SEED_KEYS}
    if group_by:
        params = {k: params.get(k, "") for k in group_by}
    return ", ".join(f"{k}={v}" for k, v in sorted(params.items())) or "(no params)"


def matching(wanted: str, names: list[str]) -> list[str]:
    """
    The configurations a text names: the exact name, else every configuration holding all its "key=value" pairs
    (any order), else the ones containing the text.
    """
    if wanted in names:
        return [wanted]
    pairs = {p.strip() for p in str(wanted).split(",") if "=" in p}
    if pairs:
        found = [n for n in names if pairs <= {p.strip() for p in n.split(",")}]
        if found:
            return found
    return [n for n in names if wanted and wanted in n]


def groups(all_runs: list[dict], metric: str, group_by: list[str] | None = None) -> dict[str, dict[str, float]]:
    """configuration -> {seed (or run id): metric value} (runs without the metric or with a non-finite value skipped)."""
    out: dict[str, dict[str, float]] = {}
    for run in all_runs:
        value = run["metrics"].get(metric)
        if value is None or not math.isfinite(value):
            continue
        out.setdefault(configuration(run, group_by), {})[_seed(run) or run["run_id"]] = value
    if not out:
        raise RegistryError(f"no run has the metric {metric!r}")
    return out


def compare(all_runs: list[dict], metric: str, baseline: str | None = None, group_by: list[str] | None = None,
            alpha: float = 0.05, confidence: float = 0.95, higher_is_better: bool = True) -> dict:
    grouped = groups(all_runs, metric, group_by)
    names = list(grouped)
    if baseline is None or baseline not in grouped:
        matches = matching(baseline, names) if baseline else []
        if baseline and len(matches) == 1:
            baseline = matches[0]
        elif baseline:
            raise RegistryError(f"baseline {baseline!r} matches {len(matches)} configurations: " + " | ".join(names))
        else:
            baseline = names[0]
    seeds_of_base = sorted(grouped[baseline])
    paired_ok = all(sorted(g) == seeds_of_base for g in grouped.values())
    values = {name: [grouped[name][s] for s in sorted(grouped[name])] for name in names}
    singles = [n for n, v in values.items() if len(v) < 2]
    if singles:
        return {"metric": metric, "error": "one run only for: " + " | ".join(singles) +
                ": statistics need several seeds per configuration (run more seeds)",
                "values": values}
    result = stats.compare(values, baseline, paired_seeds=paired_ok, alpha=alpha, confidence=confidence)
    result["metric"] = metric
    result["paired_by_seed"] = paired_ok
    ranking = sorted(names, key=lambda n: result["summary"][n]["mean"], reverse=higher_is_better)
    result["ranking"] = [{"configuration": n, "mean": result["summary"][n]["mean"],
                          "ci": result["summary"][n]["ci"], "seeds": result["summary"][n]["n_seeds"]}
                         for n in ranking]
    return result


def ablation(all_runs: list[dict], metric: str, base: str, alpha: float = 0.05) -> dict:
    """The configurations that differ from the base in exactly one param, with their effect on the metric."""
    by_config: dict[str, dict] = {}
    for run in all_runs:
        if run["metrics"].get(metric) is None:
            continue
        params = {k: v for k, v in run["params"].items() if k not in SEED_KEYS}
        entry = by_config.setdefault(configuration(run), {"params": params, "values": {}})
        entry["values"][_seed(run) or run["run_id"]] = run["metrics"][metric]
    matches = matching(base, list(by_config))
    if len(matches) != 1:
        raise RegistryError(f"the base {base!r} matches {len(matches)} configurations: " + " | ".join(by_config))
    base_name = matches[0]
    base_entry = by_config[base_name]
    base_values = [base_entry["values"][s] for s in sorted(base_entry["values"])]
    rows = [{"change": "(base)", "configuration": base_name, **_summary(base_values)}]
    for name, entry in by_config.items():
        if name == base_name:
            continue
        keys = set(entry["params"]) | set(base_entry["params"])
        changed = [k for k in sorted(keys) if entry["params"].get(k) != base_entry["params"].get(k)]
        if len(changed) != 1:
            continue
        key = changed[0]
        values = [entry["values"][s] for s in sorted(entry["values"])]
        row = {"change": f"{key}: {base_entry['params'].get(key, '-')} -> {entry['params'].get(key, '-')}",
               "configuration": name, **_summary(values)}
        if len(values) >= 2 and len(base_values) >= 2:
            same_seeds = sorted(entry["values"]) == sorted(base_entry["values"])
            test = (stats.paired if same_seeds else stats.unpaired)(values, base_values, alpha)
            row["delta"] = test["mean_difference"]
            row["p_value"] = test["paired_t" if same_seeds else "welch_t"].get("p_value")
            row["verdict"] = test["verdict"]
        rows.append(row)
    return {"metric": metric, "base": base_name, "rows": rows,
            "note": "only configurations that differ from the base in exactly one param are ablations"}


def _summary(values: list[float]) -> dict:
    if len(values) >= 2:
        s = stats.seeds(values)
        return {"seeds": s["n_seeds"], "mean": s["mean"], "ci": s["ci"]}
    return {"seeds": len(values), "mean": values[0] if values else None, "ci": None}


def curves(all_runs: list[dict], metric: str) -> list[dict]:
    """[{label, x (steps), y}] of the metric's series in each run that logged it."""
    series = []
    for run in all_runs:
        file = Path(run["folder"]) / "metrics" / metric
        if file.is_file():
            points = read_metric(file)
            if points:
                label = run["run_name"] or run["run_id"][:8]
                series.append({"label": label, "x": [p[0] for p in points], "y": [p[1] for p in points]})
    if not series:
        raise RegistryError(f"no run logged a series for {metric!r}")
    return series


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

def import_tensorboard(store: Path, experiment: str, run_name: str, events: dict, tags: dict | None = None) -> dict:
    """A TensorBoard read (formats.read_tensorboard) stored as a new run: every scalar tag becomes a metric."""
    metrics = {tag: [[step, value] for step, value in points] for tag, points in events["series"].items()}
    return log_run(store, experiment, run_name, {}, metrics, tags={"carlegid.imported_from": "tensorboard",
                                                                   **(tags or {})})


def read_wandb_offline(folder: Path) -> dict:
    """A wandb offline run folder (offline-run-*/files): config (values only) and the final summary."""
    files = folder / "files" if (folder / "files").is_dir() else folder
    config_file, summary_file = files / "config.yaml", files / "wandb-summary.json"
    if not config_file.is_file() and not summary_file.is_file():
        raise RegistryError(f"{folder}: no files/config.yaml or files/wandb-summary.json (not a wandb run folder)")
    config = {}
    if config_file.is_file():
        raw = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
        config = {k: (v.get("value") if isinstance(v, dict) and "value" in v else v) for k, v in raw.items()
                  if not str(k).startswith("_") and k != "wandb_version"}
    summary = {}
    if summary_file.is_file():
        data = json.loads(summary_file.read_text(encoding="utf-8"))
        summary = {k: v for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool)
                   and not str(k).startswith("_")}
    return {"config": config, "summary": summary}


def import_wandb(store: Path, experiment: str, run_name: str, folder: Path) -> dict:
    found = read_wandb_offline(folder)
    seed = found["config"].get("seed")
    return log_run(store, experiment, run_name, found["config"], {k: v for k, v in found["summary"].items()},
                   seed=int(seed) if isinstance(seed, int) else None,
                   tags={"carlegid.imported_from": f"wandb offline: {folder}"})
