"""
`carlegid review`: the review panel of the engine (POST /api/editor/review-diff, engine/coding/strategies/review_panel.py)
from a script or a git hook, non-interactive.

  carlegid review                       the uncommitted changes of the current folder
  carlegid review --base origin/main    the commits of the checked-out branch since it left origin/main
  carlegid review --branch feature/x    another branch (against --base, default the main branch)
  carlegid review --pr 12               a pull / merge request (through gh / glab)
  --focus correctness,security          the reviewers (default: the engine's agent.review_on_demand_reviewers)
  --json                                the engine's whole result as JSON on stdout

Findings go to stdout, one per line, ranked (high first, confirmed first); progress and errors to stderr. The
engine re-checks every finding (deterministic checks, then one short model question): only CONFIRMED high findings
make the exit code non-zero, so a pre-push hook stops on real problems only:

  #!/bin/sh
  # .git/hooks/pre-push
  carlegid review --base origin/main || exit 1

Exit codes: 0 no confirmed high finding, 1 error (engine not reachable, not a git repository, no reviewer could
answer...), 3 confirmed high findings. The engine runs the review on this computer (owner only), in a temporary
chat; nothing is changed.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import TextIO

from carlegid_cli.client import EngineClient, EngineError
from carlegid_cli.render import terminal_safe

EXIT_OK, EXIT_ERROR, EXIT_FINDINGS = 0, 1, 3
RED, YELLOW, DIM, RESET = "\033[31m", "\033[33m", "\033[2m", "\033[0m"


def add_parser(commands) -> argparse.ArgumentParser:
    review = commands.add_parser(
        "review", help="review the changes of a project (for scripts and git hooks)",
        description="Reviews the uncommitted changes, a branch or a pull request with CarlEgid's review panel. "
                    "Findings on stdout; exit code 3 when a high finding is confirmed (a pre-push hook: "
                    "`carlegid review --base origin/main || exit 1`).",
        epilog="Exit codes: 0 no confirmed high finding, 1 error, 3 confirmed high findings.")
    review.add_argument("--project", metavar="PATH", default=".", help="project folder (default: the current one)")
    review.add_argument("--base", metavar="REF", help="compare the checked-out branch (or --branch) with this branch")
    review.add_argument("--branch", metavar="REF", help="review this branch instead of the checked-out code")
    review.add_argument("--pr", metavar="N", help="review this pull / merge request (needs gh or glab)")
    review.add_argument("--focus", metavar="NAMES", action="append",
                        help="reviewers: correctness, security, simplification (comma-separated or repeated)")
    review.add_argument("--max-seconds", type=float, metavar="S", help="time limit of the review")
    review.add_argument("--json", action="store_true", help="print the engine's result as JSON")
    review.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    return review


def request_body(args: argparse.Namespace) -> dict:
    """The body of POST /api/editor/review-diff: always a panel target, so the findings are re-checked."""
    folder = Path(args.project).expanduser().resolve()
    focus = [name.strip().lower() for group in args.focus or [] for name in group.split(",") if name.strip()]
    if args.pr:
        target, ref = "pr", str(args.pr)
    elif args.branch or args.base:
        target, ref = "branch", args.branch or "HEAD"
    else:
        target, ref = "working_tree", None
    body: dict = {"path": str(folder), "target": target, "ref": ref, "base": args.base, "reviewers": focus or None}
    if args.max_seconds:
        body["max_seconds"] = args.max_seconds
    return body


def confirmed_high(result: dict) -> list[dict]:
    return [row for row in result.get("findings") or []
            if row.get("severity") == "high" and row.get("verification") == "confirmed"]


def _where(row: dict, root: str) -> str:
    file = str(row.get("file") or "")
    if file and root:
        try:
            file = Path(file).relative_to(root).as_posix()
        except ValueError:
            pass
    if file and row.get("line"):
        return f"{file}:{row['line']}"
    return file or str(row.get("evidence") or "")


def finding_line(row: dict, root: str) -> str:
    """[high] calc.py:2 message (correctness; confirmed); model-written text without terminal control characters."""
    who = ", ".join(str(name) for name in row.get("reviewers") or []) or str(row.get("source") or "")
    state = row.get("verification") or "not checked"
    where = _where(row, root)
    message = " ".join(str(row.get("message") or "").split())
    return terminal_safe(f"[{row.get('severity', '?')}] {where + ' ' if where else ''}{message} ({who}; {state})")


def print_result(result: dict, out: TextIO, err: TextIO, color: bool) -> None:
    def paint(text: str, style: str) -> str:
        return f"{style}{text}{RESET}" if color else text

    target = result.get("target") or {}
    root = str(result.get("root") or "")
    err.write(paint(f"CarlEgid review of the {target.get('label') or 'changes'}"
                    f" ({result.get('model') or 'no model'}, {result.get('seconds', 0)} s)", DIM) + "\n")
    if target.get("note"):
        err.write(paint(f"note: {target['note']}", YELLOW) + "\n")
    for row in result.get("findings") or []:
        line = finding_line(row, root)
        out.write((paint(line, RED) if row.get("severity") == "high" else line) + "\n")
    dismissed = result.get("dismissed") or []
    if dismissed:
        err.write(paint(f"{len(dismissed)} finding(s) dismissed by the re-check (--json lists them)", DIM) + "\n")
    if result.get("error"):
        err.write(paint(f"warning: {result['error']}", YELLOW) + "\n")
    count, high = len(result.get("findings") or []), len(confirmed_high(result))
    err.write((f"{count} finding(s), {high} confirmed high" if result.get("ran") else
               str(result.get("summary") or "nothing reviewed")) + "\n")
    out.flush()
    err.flush()


def cmd_review(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, color: bool) -> int:
    body = request_body(args)
    if not Path(body["path"]).is_dir():
        err.write(f"error: folder not found: {body['path']}\n")
        return EXIT_ERROR
    try:
        result = client.review(body) or {}
    except EngineError as exc:
        err.write(f"error: {exc.detail}\n")
        return EXIT_ERROR
    if args.json:
        out.write(json.dumps(result, ensure_ascii=False) + "\n")
        out.flush()
    else:
        print_result(result, out, err, color and not os.environ.get("NO_COLOR"))
    if confirmed_high(result):
        return EXIT_FINDINGS
    reviewers = result.get("reviewers") or []
    if reviewers and all(r.get("error") for r in reviewers):
        return EXIT_ERROR                                   # no reviewer gave an answer: not a clean result
    return EXIT_OK
