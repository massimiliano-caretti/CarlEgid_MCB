"""
Trial PC-1.3 / PC-8.17, the comparison against OpenHands (scripts/trials/run_all.py, GPU lane): runs
scripts/bench/coding_vs_openhands.py --plan ca0-trials4 (eval/plans/ca0-trials4.yaml: ca0-1h's 4 tasks of suite v2 at
240 s each instead of 900, the same qwen3.5:9b for both; --plan ca0-pilot2 is the earlier 2-task pilot at 420 s).
That harness starts its own staging copy on 8783-8785 with the plan's settings, so the
runner stops its own copy first (Trial.own_staging). The OpenHands image must already be here: nothing is pulled.
Its session key is a random one written in the work folder; the container listens on 127.0.0.1 only and is removed
at the end. Started again in the same work folder (the owner's --free-gpu, an interruption), it resumes the unfinished
run there when the harness allows it (same plan, same clean commit): the tasks already measured are not run again. Still reduced: the numbers are described, never a claim (four pairs at a short budget detect only a
gross difference).
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
from coding_vs_openhands_state import resumable_run  # noqa: E402  (scripts/bench, on the path by trial_common)

ROOT = Path(__file__).resolve().parents[2]
PLAN = "ca0-trials4"                    # the 4 tasks of ca0-1h at 240 s each (owner 2026-12-11)


def summary_text(described: dict, per_task: dict) -> str:
    parts = []
    for arm in ("carlegid", "openhands"):
        item = described.get(arm)
        if item:
            missing = f", {item['not_measured']} not measured" if item.get("not_measured") else ""
            parts.append(f"{arm} {item['resolved']}/{item['tasks']} resolved{missing}, median {item['seconds_median']} s")
    extra = described.get("carlegid", {}).get("false_done")
    if extra is not None:
        parts.append(f"CarlEgid false done {extra}")
    return "; ".join(parts) + (f" ({', '.join(per_task)})" if per_task else "") if parts else "no graded task"


def read_result(work: Path) -> tuple[dict, Path | None, dict]:
    """(state, result path or None, the recorded numbers) of the harness' run in `work`. The harness records through
    engine/maintenance/evaluation/ledger.py, whose file is {"provenance": ..., "data": <summary>}: the numbers are
    under "data" (the trials of 2026-12-12 read them at the top level, found nothing and called a finished run
    failed). A bare summary is read too."""
    state_file = work / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    result = Path(state["result"]) if state.get("result") else None
    found = json.loads(result.read_text(encoding="utf-8")) if result is not None and result.is_file() else {}
    if isinstance(found.get("data"), dict) and "provenance" in found:
        found = found["data"]
    return state, result, found


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--plan", default=PLAN, help="eval/plans/<id>.yaml (ca0-pilot2: the earlier 2-task pilot)")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    numbers: dict = {}
    status, text = "failed", ""
    try:
        args.work.mkdir(parents=True, exist_ok=True)
        key = args.work / "openhands.key"
        if not key.exists():
            key.write_text(secrets.token_hex(24), encoding="utf-8")
            key.chmod(0o600)
        from engine.maintenance.evaluation import ledger

        resumed = resumable_run(args.work, args.plan, ledger.commit())
        run = resumed or f"trials-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "bench" / "coding_vs_openhands.py"), "--plan",
                               args.plan, "--run", run, "--root", str(args.work), "--key-file", str(key),
                               *(["--resume"] if resumed else [])], cwd=str(ROOT))
        state, result, found = read_result(args.work)
        described, per_task = found.get("descriptive") or {}, found.get("per_task") or {}
        numbers = {"exit_code": done.returncode, "run": run, "resumed": bool(resumed), "phase": state.get("phase"),
                   "descriptive": described, "per_task": per_task, "result": str(result) if result is not None else ""}
        graded = all(arm in described for arm in ("carlegid", "openhands"))
        status = "passed" if done.returncode == 0 and graded else "failed"
        text = summary_text(described, per_task) if graded else \
            f"ended at '{state.get('phase', 'not started')}', exit {done.returncode} (see {args.work}/campaign.log)"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
