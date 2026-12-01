"""
The results ledger (TODO.md LAUNCH PLAN rules R4 and R6, L0.2): every result of a pre-registered experiment is
recorded with what produced it -- the plan's digest, the git commit (dirty or not), the environment, the frozen model
digests and a digest of the settings -- or it does not count.

    data/results/<plan>/<run>.json     the full record (may hold the owner's data: data/ is never committed)
    eval/results/<plan>/<run>.json     the public summary (numbers only, committed): what docs/CLAIMS.md links to

The settings are recorded only as a digest (config/settings.yaml + the local settings file): never their content,
which can hold secrets.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import time
from pathlib import Path
from engine.maintenance.evaluation import plans

ROOT = plans.ROOT
PRIVATE = ROOT / "data" / "results"
PUBLIC = ROOT / "eval" / "results"
SETTINGS_FILES = (ROOT / "config" / "settings.yaml", ROOT / "config" / "settings.local.yaml")
REQUIREMENTS = ROOT / "requirements"


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def commit() -> str:
    head = _git("rev-parse", "--short=12", "HEAD")
    return f"{head}-dirty" if head and _git("status", "--porcelain", "--untracked-files=no") else head


def digest_named(items) -> str:
    """The short digest of (file name, content) pairs in order: what environment()["requirements"] records (the
    evaluation package computes it from a commit's files, scripts/release/eval_package.py)."""
    sha = hashlib.sha256()
    for name, content in items:
        sha.update(name.encode())
        sha.update(content)
    return sha.hexdigest()[:16]


def _digest_files(paths) -> str:
    return digest_named((path.name, path.read_bytes()) for path in paths if path.is_file())


def environment() -> dict:
    requirements = sorted(REQUIREMENTS.glob("*.txt")) if REQUIREMENTS.is_dir() else []
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "os": platform.system(), "release": platform.release(), "machine": platform.machine(),
            "requirements": _digest_files(requirements), "executable": Path(sys.executable).name}


def provenance(plan: dict, models: dict[str, str]) -> dict:
    """R4's fields of a result. models: {name: digest} of every model the run used (frozen versions)."""
    if not models:
        raise plans.PlanError("a result names the model digests it used (rule R4)")
    return {"plan": plan["id"], "plan_digest": plans.digest(plan), "commit": commit(), "environment": environment(),
            "models": dict(models), "settings_digest": _digest_files(SETTINGS_FILES),
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def record(plan_id: str, run: str, results: dict, summary: dict, models: dict[str, str],
           private: Path = PRIVATE, public: Path = PUBLIC, folder: Path = plans.PLANS) -> dict:
    """
    Records one run of a pre-registered plan: `results` (full, private), `summary` (numbers only, public). Raises
    PlanError without a valid plan or without the model digests. Returns the provenance written.
    """
    plan = plans.load(plan_id, folder)
    if not run or "/" in run or run.startswith("."):
        raise plans.PlanError("a run id is a plain name")
    origin = provenance(plan, models)
    for base, body in ((private, results), (public, summary)):
        path = base / plan_id / f"{run}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"provenance": origin, "data": body}, indent=1, sort_keys=True, default=str),
                        encoding="utf-8")
    return origin


def runs(plan_id: str, public: Path = PUBLIC) -> list[dict]:
    """The public summaries of a plan's runs, oldest first."""
    found = []
    for path in sorted((public / plan_id).glob("*.json")):
        found.append(json.loads(path.read_text(encoding="utf-8")) | {"run": path.stem})
    return sorted(found, key=lambda item: item["provenance"].get("recorded_at", ""))


def current(entry: dict, plan: dict) -> bool:
    """A recorded run still belongs to the plan as written now (its digest matches)."""
    return entry.get("provenance", {}).get("plan_digest") == plans.digest(plan)

