"""Run the whole test suite one file at a time and compare two runs (restructure rehearsal and real run).

    python scripts/dev/restructure/run_suite.py run --root . --out /tmp/after.json [--timeout 900] [--only PATTERN]
                                                [--shard K/N]
    python scripts/dev/restructure/run_suite.py compare /tmp/before.json /tmp/after.json [--lock MOVE_LOCK.tsv]

`run` starts ONE pytest process per test file (never two at the same time, so a shared machine is not overloaded),
kills a file after `--timeout` seconds (the jedi-based tests can hang) and records, per file, the exit code, the
duration and the outcome of every test case read from a JUnit XML report. The JSON is rewritten after every file, so
an interrupted run resumes where it stopped (`--resume`, the default).

`compare` matches the test cases of two runs. Test files that moved are matched through the move lock written by
`restructure.py plan` (old path -> new path); a test case is identified by its classes and name, never by the module
path, so a moved test file compares with its old self. It prints the cases that passed before and do not pass now,
the files that timed out, and the totals; the exit code is 1 when anything regressed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

PYTHON = os.environ.get("CARLEGID_PY", str(Path.home() / "miniforge3/envs/chatbot_llm/bin/python"))


def parse_shard(shard: str) -> tuple[int, int]:
    """"K/N" -> (K, N), 1 <= K <= N; "" -> (1, 1) (the whole suite)."""
    if not shard:
        return 1, 1
    try:
        index, count = (int(part) for part in shard.split("/"))
    except ValueError:
        raise ValueError(f"--shard {shard!r}: K/N with 1 <= K <= N") from None
    if not 1 <= index <= count:
        raise ValueError(f"--shard {shard!r}: K/N with 1 <= K <= N")
    return index, count


def test_files(root: Path, only: str = "", shard: str = "") -> list[str]:
    """
    Every test module under tests/ (relative paths, sorted), optionally filtered by a substring; with shard "K/N"
    only the K-th of N disjoint parts (every N-th file from the K-th: the folders' slow files are spread out).
    """
    index, count = parse_shard(shard)
    files = sorted(str(path.relative_to(root)) for path in (root / "tests").rglob("test_*.py")
                   if "__pycache__" not in path.parts and "fixtures" not in path.parts)
    return [name for number, name in enumerate(f for f in files if only in f) if number % count == index - 1]


def _case_key(case: ET.Element) -> str:
    """Classes + name of a test case, without the module path (stable when the file moves)."""
    classes = [part for part in (case.get("classname") or "").split(".") if part[:1].isupper()]
    return "::".join([*classes, case.get("name") or ""])


def _outcomes(report: Path, skips: dict[str, dict] | None = None) -> dict[str, str]:
    """
    The outcome of every case of a JUnit report. `skips`, when given, receives each skipped case's reason and whether
    it is a core test (the "core" property tests/conftest.py writes for the marker of that name; TEST-PORT-1).
    """
    outcomes: dict[str, str] = {}
    try:
        tree = ET.parse(report)
    except (OSError, ET.ParseError):
        return outcomes
    for case in tree.iter("testcase"):
        state, reason = "passed", ""
        for child in case:
            if child.tag in ("failure", "error"):
                state = "failed"
                break
            if child.tag == "skipped":
                state, reason = "skipped", child.get("message") or ""
        outcomes[_case_key(case)] = state
        if state == "skipped" and skips is not None:
            core = any(prop.get("name") == "core" for prop in case.iter("property"))
            skips[_case_key(case)] = {"reason": reason[:300], "core": core}
    return outcomes


def run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    out = Path(args.out)
    data: dict = {"root": str(root), "files": {}}
    if args.resume and out.exists():
        data = json.loads(out.read_text())
    files = test_files(root, args.only, getattr(args, "shard", ""))
    with tempfile.TemporaryDirectory(prefix="carlegid_suite_") as tmp:
        for index, name in enumerate(files, 1):
            if name in data["files"]:
                continue
            report = Path(tmp) / "report.xml"
            report.unlink(missing_ok=True)
            command = [PYTHON, "-m", "pytest", name, "-q", "-p", "no:cacheprovider", f"--junitxml={report}"]
            start = time.monotonic()
            try:
                completed = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=args.timeout,
                                           stdin=subprocess.DEVNULL)
                code, tail = completed.returncode, (completed.stdout + completed.stderr)[-1500:]
            except subprocess.TimeoutExpired:
                code, tail = "timeout", ""
            skips: dict[str, dict] = {}
            entry = {"code": code, "seconds": round(time.monotonic() - start, 1), "cases": _outcomes(report, skips)}
            if skips:
                entry["skips"] = skips
            if code not in (0, 5):
                entry["tail"] = tail
            data["files"][name] = entry
            out.write_text(json.dumps(data, indent=1, sort_keys=True))
            print(f"[{index}/{len(files)}] {name}: {code} ({entry['seconds']} s, {len(entry['cases'])} cases)",
                  flush=True)
    return 0


def _load_lock(path: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if path:
        for line in Path(path).read_text().splitlines():
            if line and not line.startswith("#"):
                old, new = line.split("\t")[:2]
                mapping[old] = new
    return mapping


def totals_of(files: dict) -> dict[str, int]:
    """Test cases per outcome (passed / failed / skipped) and the files that timed out, of one run's "files"."""
    totals: dict[str, int] = {}
    for entry in files.values():
        for state in entry["cases"].values():
            totals[state] = totals.get(state, 0) + 1
        if entry["code"] == "timeout":
            totals["timeout_files"] = totals.get("timeout_files", 0) + 1
    return totals


def skips_of(files: dict) -> dict:
    """The skip reasons of one run's "files" (reason -> count, most frequent first) and every skipped core test."""
    reasons: dict[str, int] = {}
    core: list[str] = []
    for name, entry in sorted(files.items()):
        for case, skip in (entry.get("skips") or {}).items():
            reasons[skip.get("reason") or "(no reason)"] = reasons.get(skip.get("reason") or "(no reason)", 0) + 1
            if skip.get("core"):
                core.append(f"{name}::{case}: {skip.get('reason') or '(no reason)'}")
    return {"reasons": dict(sorted(reasons.items(), key=lambda pair: (-pair[1], pair[0]))), "core": core}


def diff(before: dict, after: dict, lock: dict[str, str] | None = None) -> dict[str, list[str]]:
    """The differences of two runs' "files": regressions, missing files, new timeouts, renamed ids, now passing."""
    lock = lock or {}
    regressions, missing, timeouts, fixed, renamed_ids = [], [], [], [], []
    for old_name, old_entry in sorted(before.items()):
        new_name = lock.get(old_name, old_name)
        new_entry = after.get(new_name)
        if new_entry is None:
            missing.append(f"{old_name} -> {new_name}")
            continue
        if new_entry["code"] == "timeout" and old_entry["code"] != "timeout":
            timeouts.append(new_name)
        # parametrize ids that named a moved module change with it: a file whose vanished cases are matched one for
        # one by new cases that pass has only renamed ids (reported, not a regression)
        gone = [case for case in old_entry["cases"] if case not in new_entry["cases"]]
        added = [case for case in new_entry["cases"] if case not in old_entry["cases"]]
        if gone and len(gone) == len(added) and all(new_entry["cases"][case] == old_entry["cases"].get(old, "")
                                                   or new_entry["cases"][case] == "passed"
                                                   for case, old in zip(sorted(added), sorted(gone))):
            renamed_ids.append(f"{new_name}: {len(gone)} parametrized case(s) with renamed ids, all passing")
            gone = set(gone)
        else:
            gone = set()
        for case, state in old_entry["cases"].items():
            now = new_entry["cases"].get(case)
            if case in gone:
                continue
            if state == "passed" and now != "passed":
                regressions.append(f"{new_name}::{case}: passed -> {now}")
            elif state == "failed" and now == "passed":
                fixed.append(f"{new_name}::{case}")
    return {"regressions": regressions, "missing": missing, "timeouts": timeouts, "renamed_ids": renamed_ids,
            "fixed": fixed}


def compare(args: argparse.Namespace) -> int:
    before = json.loads(Path(args.before).read_text())["files"]
    after = json.loads(Path(args.after).read_text())["files"]
    found = diff(before, after, _load_lock(args.lock))
    print("totals before:", totals_of(before))
    print("totals after: ", totals_of(after))
    for title, key in (("REGRESSIONS", "regressions"), ("MISSING FILES", "missing"), ("NEW TIMEOUTS", "timeouts"),
                       ("renamed parametrize ids", "renamed_ids"), ("now passing", "fixed")):
        print(f"\n{title} ({len(found[key])})")
        for item in found[key]:
            print("  " + item)
    return 1 if found["regressions"] or found["missing"] or found["timeouts"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    runner = sub.add_parser("run")
    runner.add_argument("--root", default=".")
    runner.add_argument("--out", required=True)
    runner.add_argument("--timeout", type=int, default=900)
    runner.add_argument("--only", default="")
    runner.add_argument("--shard", default="", help="K/N: only the K-th of N disjoint parts of the files")
    runner.add_argument("--no-resume", dest="resume", action="store_false")
    comparer = sub.add_parser("compare")
    comparer.add_argument("before")
    comparer.add_argument("after")
    comparer.add_argument("--lock", default="")
    args = parser.parse_args(argv)
    return run(args) if args.command == "run" else compare(args)


if __name__ == "__main__":
    sys.exit(main())
