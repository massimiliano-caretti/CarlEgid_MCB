"""
PC-8.15: the failing CI checks of a PR told apart (already failing on the base, or brought by the PR) and the
bounded, targeted fix attempt after a CI failure. Off by default: integrations.forge.ci_fix_loop.

  options(config)              {"loop": ci_fix_loop (false), "attempts": ci_fix_attempts (2, 1..5)}; the round limit
                               of the loop is min(max_ci_rounds, attempts + 1): the PR's own head plus the attempts
  base_head(repo, remote, base)   the base branch's commit as this clone knows it (refs/remotes/<remote>/<base>, else
                               the local branch); "" when unknown
  base_results(client, sha)    {check name: state} of the same checks on that commit, read from the forge (gh / glab,
                               the latest run of each); {} when the forge has none or cannot say
  classify(failing, base, locations, baseline_failures)
                               per failing check: introduced (it passes on the base), pre_existing (it fails on the
                               base too, or every failing test it names already failed in the local baseline of the
                               verification) or unknown (no result on the base to compare with)
  brief(rows, ...)             the text of the targeted fix attempt: only the introduced failures, their tests and
                               files, the commit the checks ran on; the pre-existing ones are left alone (named for
                               the PR); nothing is pushed, commented or marked ready by this: every publishing step
                               stays a tool that asks (git_push, forge_pr)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine.integrations.forge.base import FAIL, PASS, Check, ForgeClient, ForgeError

INTRODUCED, PRE_EXISTING, UNKNOWN = "introduced", "pre_existing", "unknown"
MAX_ATTEMPTS = 5
DEFAULT_ATTEMPTS = 2
MAX_LISTED = 8


def options(config: dict) -> dict[str, Any]:
    try:
        attempts = int(config.get("ci_fix_attempts") or DEFAULT_ATTEMPTS)
    except (TypeError, ValueError):
        attempts = DEFAULT_ATTEMPTS
    return {"loop": config.get("ci_fix_loop") is True, "attempts": max(1, min(MAX_ATTEMPTS, attempts))}


def round_limit(config: dict) -> int:
    """Failing CI heads before the loop stops: max_ci_rounds, lowered by the attempts of the targeted loop when on."""
    limit = int(config.get("max_ci_rounds") or 3)
    chosen = options(config)
    return min(limit, chosen["attempts"] + 1) if chosen["loop"] else limit


def base_head(repo: Path, remote: str, base: str) -> str:
    from engine.integrations.forge.workflow import git

    for ref in (f"refs/remotes/{remote}/{base}", f"refs/heads/{base}"):
        code, out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if code == 0 and out.strip():
            return out.strip()
    return ""


async def base_results(client: ForgeClient, sha: str) -> dict[str, str]:
    if not sha:
        return {}
    try:
        checks = await client.commit_checks(sha)
    except (ForgeError, NotImplementedError):
        return {}
    results: dict[str, str] = {}
    for check in checks:
        results.setdefault(check.name, check.state)       # the latest run of each check comes first
    return results


def baseline_failures(context: Any) -> set[str]:
    """The tests that failed before the turn's edits (the verification's baseline), when this chat has one."""
    try:
        from engine.coding.verification.loop_hooks import session_for
        evidence = getattr(session_for(context), "evidence", None)
    except Exception:
        evidence = None
    return set(getattr(evidence, "baseline_failures", None) or ())


def classify(failing: list[Check], base: dict[str, str], locations: dict[str, dict],
             known_failures: set[str]) -> list[dict[str, Any]]:
    rows = []
    for check in failing:
        found = locations.get(check.name) or {}
        tests = list(found.get("tests") or [])
        old = [test for test in tests if test in known_failures]
        state = base.get(check.name, "")
        if state == FAIL:
            origin, why = PRE_EXISTING, "fails on the base too"
        elif state == PASS:
            origin, why = INTRODUCED, "passes on the base"
        elif tests and len(old) == len(tests):
            origin, why = PRE_EXISTING, "its failing tests already failed before the change (local baseline)"
        else:
            origin, why = UNKNOWN, "no result on the base to compare with"
        rows.append({"name": check.name, "workflow": check.workflow, "link": check.link, "origin": origin,
                     "why": why, "base_state": state or "none", "tests": tests[:10],
                     "tests_pre_existing": old[:10], "files": list(found.get("files") or [])[:10]})
    return rows


def _label(row: dict) -> str:
    name = f"{row['workflow']} / {row['name']}" if row.get("workflow") else row["name"]
    details = []
    if row.get("tests"):
        details.append("tests: " + ", ".join(row["tests"][:MAX_LISTED]))
    if row.get("files"):
        details.append("files: " + ", ".join(row["files"][:MAX_LISTED]))
    return f"- {name} ({row['why']})" + (f" - {'; '.join(details)}" if details else "")


def brief(rows: list[dict], *, commit: str, base: str, base_sha: str, rounds: int, limit: int) -> list[str]:
    """The lines of the targeted fix attempt (or why there is none)."""
    introduced = [r for r in rows if r["origin"] == INTRODUCED]
    unknown = [r for r in rows if r["origin"] == UNKNOWN]
    old = [r for r in rows if r["origin"] == PRE_EXISTING]
    where = f"base {base}" + (f" @ {base_sha[:12]}" if base_sha else " (its commit is not known here)")
    lines = ["", f"Checks of commit {commit[:12] or '?'} compared with the {where}:"]
    for title, group in (("Brought by this change", introduced), ("Not compared", unknown),
                         ("Already failing on the base: leave them, name them in the PR", old)):
        if group:
            lines += [f"{title}:", *[_label(row) for row in group]]
    if not introduced and not unknown:
        return lines + ["", "Every failing check also fails on the base: nothing to fix in this PR. Do not push; "
                            "tell the user (forge_pr action=evidence can put this on the PR, it asks)."]
    if rounds >= limit:
        return lines + ["", f"LIMIT REACHED ({limit} failing CI rounds, ci_fix_attempts): do not push more fixes. "
                            "Report what still fails, what you tried and your best hypothesis."]
    targets = [t for r in introduced or unknown for t in r["tests"] if t not in r["tests_pre_existing"]]
    reproduce = (f"run_tests target={targets[0]}" if len(targets) == 1 else
                 f"run_tests on {', '.join(targets[:4])}" if targets else "run_tests on the files above")
    return lines + ["", f"TARGETED FIX ATTEMPT {rounds} of {limit - 1}: fix ONLY the failures brought by this change "
                        f"(the 'not compared' ones only if the log shows the change caused them). Reproduce them "
                        f"locally first ({reproduce}), fix the cause, run them again, commit, then git_push (it "
                        "asks) and forge_ci action=wait. Do not touch the pre-existing failures and do not mark "
                        "the PR ready."]


async def compare(client: ForgeClient, repo: Path, context: Any, config: dict, base: str, failing: list[Check],
                  locations: dict[str, dict]) -> tuple[list[dict], str]:
    """(rows, base sha): the failing checks classified against the base branch."""
    remote = str(config.get("remote") or "origin")
    sha = await asyncio.to_thread(base_head, repo, remote, base) if base else ""
    results = await base_results(client, sha)
    return classify(failing, results, locations, baseline_failures(context)), sha


__all__ = ["INTRODUCED", "PRE_EXISTING", "UNKNOWN", "base_head", "base_results", "brief", "classify", "compare",
           "options", "round_limit"]
