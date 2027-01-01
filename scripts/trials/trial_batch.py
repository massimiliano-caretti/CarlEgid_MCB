"""
Trial PC-3.2, the live smoke of `carlegid batch` (scripts/trials/run_all.py), on the trials' staging engine and a
scratch git repository: PROMPTS as a tasks file, one at a time (--jobs 1), each in its own chat, worktree and branch,
ending with one local commit; no pull request (no --open-prs). --yes approves what a dialog would ask (never a
destructive action, as in `carlegid run`): the scratch repository is the only folder. The batch's JSON summary is read
back.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

PROMPTS = ("Add a function word_count(text) to textkit/strings.py and a test for it in tests/test_strings.py.",
           "Add a function initials(name) to textkit/strings.py that returns the upper-case initials, with a test.")


def item_numbers(summary: dict, repo: Path) -> dict:
    items = summary.get("items") or []
    commits = 0
    for item in items:
        branch = item.get("branch")
        if branch:
            try:
                commits += int(common.git(repo, "rev-list", "--count", f"main..{branch}").strip() or 0) > 0
            except subprocess.CalledProcessError:
                pass
    return {"items": len(items), "done": sum(1 for item in items if item.get("state") == "done"),
            "states": [item.get("state") for item in items], "branches_with_commit": commits}


def main(argv: list[str] | None = None) -> int:
    args = common.parser(__doc__.split("\n\n")[0]).parse_args(argv)
    common.check_engine(args.engine)
    common.finish_on_sigterm()
    numbers: dict = {}
    status, text = "failed", ""
    try:
        repo = common.scratch_repo(args.work / "textkit", common.SLUGIFY_FILES)
        tasks = args.work / "tasks.txt"
        tasks.write_text("\n".join(PROMPTS) + "\n", encoding="utf-8")
        out = args.work / "batch_summary.json"
        done = subprocess.run([sys.executable, "-m", "carlegid_cli", "batch", str(tasks), "--project", str(repo),
                               "--jobs", "1", "--summary", str(out), "--model", args.model,
                               "--permission-mode", "accept_edits", "--yes", "--engine", args.engine],
                              capture_output=True, text=True)
        print(done.stdout[-4000:], done.stderr[-2000:], sep="\n", flush=True)
        summary = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
        numbers = {"exit_code": done.returncode, **item_numbers(summary, repo)}
        good = done.returncode == 0 and numbers["items"] == len(PROMPTS) and numbers["done"] == len(PROMPTS) \
            and numbers["branches_with_commit"] == len(PROMPTS)
        status = "passed" if good else "failed"
        text = (f"{numbers['done']}/{len(PROMPTS)} items done, {numbers['branches_with_commit']} branch(es) with a "
                f"commit, exit {done.returncode}")
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
