"""
Trial PC-2.3 (scripts/trials/run_all.py): the GitHub Action's two example steps run again as a runner runs them
(integrations/github-action/run_action.py with the INPUT_* variables of examples/review-pr.yml and issue-to-pr.yml),
from a scratch repository in a folder with NO hidden part (docs/research/2026-12-09-github-action.md: under a hidden
folder every read asked a permission, so both steps ended with exit code 2). The goal: exit code 0 for both.

Also: whether the v1 tag exists (here and on origin, read only). When it does not, the tag command is printed for the
owner; this trial never tags or pushes. GitHub itself is not involved: no runner, push, pull request or comment.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

ACTION = common.ROOT / "integrations" / "github-action" / "run_action.py"
CALC = "def add(a, b):\n    return a + b\n\n\ndef average(values):\n    return sum(values) / len(values)\n"
BUGGY = "def add(a, b):\n    return a + b\n\n\ndef average(values):\n    total = 0\n    for v in values[1:]:\n" \
        "        total += v\n    return total / len(values)\n"
TEST = "from calc import add, average\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n" \
       "def test_average():\n    assert average([2, 4]) == 3\n"
ISSUE = "average([]) raises ZeroDivisionError; it should return 0.0\n"
REVIEW = {"prompt": "Review this pull request diff: bugs, risky changes, missing tests. Be concrete, cite file and "
                    "line, and finish with a one-line verdict.", "permission-mode": "plan",
          "allowed-tools": "read_file,search_code,list_directory", "max-turns": "25"}
FIX = {"command": "run", "prompt": "Fix the issue given as context in this repository. Keep the change small, add or "
                                   "update a test for it, and finish with a short summary of what you changed and why.",
       "permission-mode": "accept_edits", "allowed-tools": "read_file,search_code,list_directory,edit_file,write_file,"
                                                           "apply_patch", "max-turns": "40"}


def tag_state() -> dict:
    local = subprocess.run(["git", "tag", "-l", "v1"], cwd=str(common.ROOT), capture_output=True, text=True)
    try:
        remote = subprocess.run(["git", "ls-remote", "--tags", "origin", "refs/tags/v1"], cwd=str(common.ROOT),
                                capture_output=True, text=True, timeout=30)
        on_origin = bool(remote.stdout.strip()) if remote.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        on_origin = None
    found = {"v1_local": bool(local.stdout.strip()), "v1_origin": on_origin}
    if not found["v1_local"] and not on_origin:
        found["tag_command"] = "git tag v1 <the release commit> && git push origin v1   (the owner runs it)"
    return found


def step(inputs: dict, engine: str, model: str, repo: Path, context: Path, outputs: Path) -> dict:
    env = {**os.environ, "GITHUB_OUTPUT": str(outputs)}
    values = {"engine-url": engine, "model": model, "cwd": str(repo), "context-file": str(context),
              "output-format": "json", "python": sys.executable, "fail-on-error": "false", **inputs}
    env.update({f"INPUT_{name.upper().replace('-', '_')}": value for name, value in values.items()})
    started = time.monotonic()
    done = subprocess.run([sys.executable, str(ACTION)], cwd=str(repo), env=env, capture_output=True, text=True)
    print(done.stdout[-3000:], done.stderr[-2000:], sep="\n", flush=True)
    return {"exit": done.returncode, "seconds": round(time.monotonic() - started, 1),
            "outputs": outputs.read_text(encoding="utf-8", errors="replace") if outputs.exists() else ""}


def main(argv: list[str] | None = None) -> int:
    args = common.parser(__doc__.split("\n\n")[0]).parse_args(argv)
    common.check_engine(args.engine)
    common.finish_on_sigterm()
    numbers: dict = tag_state()
    status, text = "failed", ""
    try:
        repo = common.scratch_repo(args.work / "gha-demo", {"calc.py": CALC, "test_calc.py": TEST})
        common.git(repo, "checkout", "-q", "-b", "skip-first")
        (repo / "calc.py").write_text(BUGGY, encoding="utf-8")
        common.git(repo, "commit", "-q", "-am", "average: a loop")
        diff = args.work / "pr.diff"
        diff.write_text(common.git(repo, "diff", "main...HEAD"), encoding="utf-8")
        review = step(REVIEW, args.engine, args.model, repo, diff, args.work / "review.out")
        common.git(repo, "checkout", "-q", "main")
        issue = args.work / "issue.md"
        issue.write_text(ISSUE, encoding="utf-8")
        fix = step(FIX, args.engine, args.model, repo, issue, args.work / "fix.out")
        changed = "calc.py" in common.git(repo, "status", "--porcelain")
        named = "values[1:]" in review["outputs"] or "first" in review["outputs"].lower()
        numbers.update(review_exit=review["exit"], review_s=review["seconds"], review_names_the_bug=named,
                       fix_exit=fix["exit"], fix_s=fix["seconds"], calc_changed=changed)
        status = "passed" if review["exit"] == 0 and fix["exit"] == 0 else "failed"
        text = (f"review exit {review['exit']} ({review['seconds']} s, names the bug: {named}); fix exit "
                f"{fix['exit']} ({fix['seconds']} s, calc.py changed: {changed}); v1 tag here {numbers['v1_local']}, "
                f"on origin {numbers['v1_origin']}")
        if "tag_command" in numbers:
            text += f"; {numbers['tag_command']}"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
