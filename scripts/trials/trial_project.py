"""
Trial PC-7 (scripts/trials/run_all.py): a real project run by several agents, through the terminal client exactly as
the owner would type it, on the trials' staging engine and a scratch git repository (nothing else is written):

    carlegid project new "add slugify(text) with a test" --folder <scratch repo> --budget-seconds 900 --run

then `carlegid project show` until it ends, and the checks: every task done, each done task with evidence, the apply
asked and refused (nothing written), then accepted (`apply --yes`) on the scratch repository only, where slugify and
its test must be present and the repository's tests must pass. While the GPU is busy the project is stopped
(`carlegid project stop`) and resumed after (`carlegid project run`: done tasks never run again).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

GOAL = "add slugify(text) with a test"
POLL_S = 10.0


def cli(engine: str, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
    command = [sys.executable, "-m", "carlegid_cli", "project", *args, "--engine", engine]
    return subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=300)


def show(engine: str, project: str) -> dict:
    done = cli(engine, "show", project, "--json")
    return json.loads(done.stdout) if done.returncode == 0 else {}


def checks_of(view: dict) -> dict:
    tasks = view.get("tasks") or []
    done = [task for task in tasks if task.get("status") == "done"]
    return {"tasks": len(tasks), "tasks_done": len(done),
            "with_evidence": sum(1 for task in done if ((task.get("result") or {}).get("evidence"))),
            "patch": (view.get("integration") or {}).get("status"), "status": view.get("status")}


def repo_checks(repo: Path) -> dict:
    changed = common.git(repo, "status", "--porcelain").strip().splitlines()
    sources = [p for p in repo.rglob("*.py") if ".git" not in p.parts]
    has = lambda text, test: any(text in p.read_text(encoding="utf-8", errors="replace") for p in sources  # noqa: E731
                                 if p.name.startswith("test_") == test)
    tests = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=str(repo),
                           capture_output=True, text=True, timeout=300)
    return {"files_changed": len(changed), "slugify_defined": has("def slugify", False),
            "slugify_tested": has("slugify", True), "tests_pass": tests.returncode == 0}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0])
    parser.add_argument("--budget-seconds", type=int, default=900)
    args = parser.parse_args(argv)
    common.check_engine(args.engine)
    common.finish_on_sigterm()
    from supervise import gpu_busy_reason

    numbers: dict = {}
    status, text = "failed", ""
    try:
        repo = common.scratch_repo(args.work / "textkit", common.SLUGIFY_FILES)
        created = cli(args.engine, "new", GOAL, "--folder", str(repo), "--budget-seconds", str(args.budget_seconds),
                      "--model", args.model, "--run", "--json")
        if created.returncode != 0:
            raise RuntimeError(f"project new: {created.stderr.strip()[-300:]}")
        project = json.loads(created.stdout)["id"]
        numbers["project"] = project[:8]
        started = time.monotonic()
        while True:
            common.wait_while_busy(gpu_busy_reason, lambda: cli(args.engine, "stop", project),
                                   lambda: cli(args.engine, "run", project))
            view = show(args.engine, project)
            if view and not view.get("running") and view.get("status") != "running":
                break
            time.sleep(POLL_S)
        numbers.update(checks_of(view), minutes=round((time.monotonic() - started) / 60, 1))
        before = common.git(repo, "status", "--porcelain")
        refused = cli(args.engine, "apply", project, stdin="n\n")
        numbers["apply_refused"] = refused.returncode != 0 and common.git(repo, "status", "--porcelain") == before
        accepted = cli(args.engine, "apply", project, "--yes")
        numbers["apply_accepted"] = accepted.returncode == 0
        numbers.update(repo_checks(repo))
        good = (numbers["tasks"] and numbers["tasks_done"] == numbers["tasks"]
                and numbers["with_evidence"] == numbers["tasks_done"] and numbers["apply_refused"]
                and numbers["apply_accepted"] and numbers["slugify_defined"] and numbers["slugify_tested"]
                and numbers["tests_pass"])
        status = "passed" if good else "failed"
        text = (f"{numbers['tasks_done']}/{numbers['tasks']} tasks done, {numbers['with_evidence']} with evidence; "
                f"apply refused {numbers['apply_refused']}, accepted {numbers['apply_accepted']}; "
                f"slugify {numbers['slugify_defined']}, tested {numbers['slugify_tested']}, "
                f"tests pass {numbers['tests_pass']}")
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
