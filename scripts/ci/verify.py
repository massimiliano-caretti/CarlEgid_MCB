"""
Local, versioned verification pipeline (no hosted CI: the owner's decision). scripts/ci/verify.sh and verify.ps1
call this file with the engine's Python; it runs on Linux, macOS and Windows.

    python scripts/ci/verify.py                 stage 1 (fast gate), then stage 2 (full suite)
    python scripts/ci/verify.py --stage fast    only the fast gate (~1-2 min)
    python scripts/ci/verify.py --stage measure only the structural measurement (~2 min)
    python scripts/ci/verify.py --stage suite [--shards 10] [--jobs N] [--only PATTERN] [--baseline FILE]
    python scripts/ci/verify.py --stage bench -- <release_gate arguments>      only when asked: GPU, hours

Stages:
  1 fast   offline gate: ruff, tests/test_structure.py (line limits, import contracts), the description lint, the
           schema-token ratchet and the other ratchet / contract tests of FAST_TESTS, the privacy check
           (scripts/ci/check_privacy.py: no body path, env file, secret or owner e-mail tracked), every eval/results
           folder with a row in CLAIMS.md or COMPARISONS.md (scripts/ci/check_results_rows.py) and the deterministic
           security cases (scripts/eval/run_security_guard_eval.py, 100 %). Each step's exit code, time and output
           tail are recorded; the stage fails when one step fails.
  1b measure  scripts/dev/structural_measure.py (I217 M0): schema tokens, fixture prompts, import / start time,
           engine modules and RSS, the engine micro-benchmarks; recorded in data/bench/structural/<commit>.json and
           compared with the previous record; a SIZE regression (tokens, modules, RSS) fails it, times are reported
           (a laptop's timings are noisy). Run before the suite, on a quiet machine; --stage measure alone.
  2 suite  the whole suite through scripts/dev/restructure/run_suite.py (one pytest process per file, a file killed
           after --timeout) in --shards disjoint shards, --jobs of them at once; every pytest process has the
           network guard of tests/conftest.py (AR-24: no outbound connection, Ollama a stopped port). The merged
           result is compared case by case with the last recorded suite run (data/ci/, any commit, the same
           environment first) or --baseline: a case that passed there and does not pass now, or a new timeout,
           fails the stage, and so does any skipped test marked "core" (.pytest.ini; every skip reason is recorded).
           The first run has nothing to compare with and becomes the baseline. An interrupted
           stage resumes from its shard files (data/ci/shards/<commit>-<env-hash>/), except with --fresh or with
           uncommitted changes; a run limited by --only is recorded as partial and is never a baseline.
  3 bench  the release benchmark (scripts/release/release_gate.py: coding, rag and eval suites against a baseline; the
           coding-only scripts/release/release_gate.sh stays as it is), never part of the default run.

Each run writes data/ci/<commit>-<env-hash>.json (rewritten after each stage, earlier stages of the same commit and
environment kept): the commit (+ "-dirty" with uncommitted changes), the environment (Python, OS, machine, the
installed distributions and the lock files, hashed into env-hash), and per stage its steps / totals / comparison.
Exit code: 0 when every stage run passed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "ci"
RUN_SUITE = ROOT / "scripts" / "dev" / "restructure" / "run_suite.py"
MEASURE = ROOT / "scripts" / "dev" / "structural_measure.py"
TAIL_CHARS = 3000
DEFAULT_SHARDS = 10

# Stage 1: (name, command after the Python executable). Ratchets and contracts that run in seconds, no model.
FAST_TESTS = (
    "tests/test_structure.py",                                   # line limits, backlog codes, import contracts
    "tests/unit/tools/framework/test_tool_descriptions.py",      # description lint
    "tests/unit/tools/framework/test_schema_tokens.py",          # schema-token ratchet (AR-23)
    "tests/unit/tools/framework/test_partial_results.py",        # partial-failure lint baseline (AR-21)
    "tests/unit/core/test_service_views.py",                     # context.services ratchet (AR-11)
    "tests/unit/core/platform/test_http_client.py",              # httpx construction sites ratchet (AR-20)
    "tests/unit/core/test_stream_event_types.py",                # stream event registry + schema (AR-14)
    "tests/unit/api/test_openapi_contract.py",                   # committed OpenAPI document (AR-13)
    "tests/unit/core/test_decisions_table.py",                   # decisions asserted by tests (AR-30)
    "tests/interface/test_js_types.py",                          # checked JS files ratchet + type check (AR-34)
)
FAST_STEPS = (
    ("ruff", ["-m", "ruff", "check", "."]),
    ("version", [str(ROOT / "scripts" / "ci" / "check_version.py")]),   # every change raises CarlEgid's version
    ("privacy", [str(ROOT / "scripts" / "ci" / "check_privacy.py")]),   # body paths, env files, secrets, e-mail (L6.2)
    ("results_rows", [str(ROOT / "scripts" / "ci" / "check_results_rows.py")]),   # every result published (PUB-NEG)
    ("security_guards", [str(ROOT / "scripts" / "eval" / "run_security_guard_eval.py"), "--min-pass", "1.0"]),
    *((Path(test).stem, ["-m", "pytest", test, "-q", "-p", "no:cacheprovider"]) for test in FAST_TESTS),
)


# --------------------------------------------------------------------------- #
# Commit and environment
# --------------------------------------------------------------------------- #

def git_commit(root: Path = ROOT) -> str:
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    commit = git("rev-parse", "--short=12", "HEAD") or "unknown"
    return commit + ("-dirty" if git("status", "--porcelain", "--untracked-files=no") else "")


def environment(root: Path = ROOT) -> dict:
    """What the result depends on besides the code: interpreter, OS, installed distributions, the lock files."""
    distributions = sorted({f"{dist.metadata['Name']}=={dist.version}".lower()
                            for dist in metadata.distributions() if dist.metadata["Name"]})
    locks = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:16]
             for path in sorted((root / "requirements").glob("*.lock.txt"))}
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "system": platform.system(), "release": platform.release(), "machine": platform.machine(),
            "distributions": len(distributions),
            "distributions_sha256": hashlib.sha256("\n".join(distributions).encode()).hexdigest()[:16],
            "locks": locks}


def env_hash(env: dict) -> str:
    keys = ("python", "implementation", "system", "machine", "distributions_sha256", "locks")
    return hashlib.sha256(json.dumps({key: env.get(key) for key in keys}, sort_keys=True).encode()).hexdigest()[:12]


def record_path(out_dir: Path, commit: str, env_id: str) -> Path:
    return out_dir / f"{commit}-{env_id}.json"


def load_record(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_record(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def last_suite_record(out_dir: Path, exclude: Path, env_id: str) -> Path | None:
    """The latest record holding a complete suite run that PASSED (the same environment preferred), other than
    `exclude`: a failing run as the baseline would let its own failures pass the next time (review 2026-10-29)."""
    found = []
    for path in out_dir.glob("*.json"):
        if path == exclude:
            continue
        suite = load_record(path).get("stages", {}).get("suite") or {}
        if suite.get("files") and not suite.get("partial") and suite.get("passed"):
            found.append((path.stem.endswith(env_id), suite.get("finished", ""), path))
    return max(found)[2] if found else None


# --------------------------------------------------------------------------- #
# Stages
# --------------------------------------------------------------------------- #

def run_step(name: str, command: list[str], cwd: Path = ROOT, timeout: float | None = 1800,
             env: dict | None = None) -> dict:
    start = time.monotonic()
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env,
                              stdin=subprocess.DEVNULL)
        code, output = done.returncode, done.stdout + done.stderr
    except subprocess.TimeoutExpired:
        code, output = "timeout", ""
    step = {"name": name, "code": code, "seconds": round(time.monotonic() - start, 1)}
    if code != 0:
        step["tail"] = output[-TAIL_CHARS:]
    return step


def stage_fast(python: str, root: Path = ROOT, runner=run_step) -> dict:
    steps = []
    for name, arguments in FAST_STEPS:
        step = runner(name, [python, *arguments], root)
        steps.append(step)
        print(f"  {name}: {'ok' if step['code'] == 0 else 'FAILED (' + str(step['code']) + ')'} ({step['seconds']} s)",
              flush=True)
    return {"passed": all(step["code"] == 0 for step in steps), "steps": steps,
            "seconds": round(sum(step["seconds"] for step in steps), 1)}


def stage_measure(python: str, root: Path = ROOT, runner=run_step) -> dict:
    """structural_measure.py: a size regression fails the stage, times are only reported (noisy on a laptop)."""
    step = runner("structural_measure", [python, str(MEASURE), "--repeat", "3", "--gate-resources"], root)
    print(f"  structural_measure: {'ok' if step['code'] == 0 else 'SIZE REGRESSION'} ({step['seconds']} s)", flush=True)
    return {"passed": step["code"] == 0, "steps": [step], "seconds": step["seconds"]}


def _suite_module():
    sys.path.insert(0, str(RUN_SUITE.parent))
    try:
        import run_suite
    finally:
        sys.path.remove(str(RUN_SUITE.parent))
    return run_suite


def stage_suite(python: str, shard_dir: Path, shards: int, jobs: int, only: str, timeout: int,
                baseline: Path | None, root: Path = ROOT, runner=run_step) -> dict:
    """The shards (resumable: a shard's JSON keeps what it ran), merged, compared with the baseline."""
    suite = _suite_module()
    shard_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "CARLEGID_PY": python}

    def shard(index: int) -> dict:
        out = shard_dir / f"shard-{index}-of-{shards}.json"
        command = [python, str(RUN_SUITE), "run", "--root", str(root), "--out", str(out), "--timeout", str(timeout),
                   "--shard", f"{index}/{shards}", "--only", only]
        step = runner(f"shard {index}/{shards}", command, root, None, env)     # run_suite times each file out
        print(f"  shard {index}/{shards}: exit {step['code']} ({step['seconds']} s)", flush=True)
        return step

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        steps = list(pool.map(shard, range(1, shards + 1)))
    files: dict = {}
    for index in range(1, shards + 1):
        files.update(load_record(shard_dir / f"shard-{index}-of-{shards}.json").get("files") or {})
    totals = suite.totals_of(files)
    skips = suite.skips_of(files)              # TEST-PORT-1: every skip reason recorded; a core test never skips
    result = {"files": files, "totals": totals, "skip_reasons": skips["reasons"], "core_skips": skips["core"],
              "shards": shards, "jobs": jobs, "steps": steps,
              "seconds": round(sum(step["seconds"] for step in steps), 1), "partial": bool(only),
              "finished": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if only:
        result["only"] = only
    if baseline is None:
        result["comparison"] = None
        # no baseline to compare with: any failure or timeout fails (run_suite.py records them and exits 0)
        result["passed"] = all(step["code"] == 0 for step in steps) and not (totals.get("failed") or
                                                                           totals.get("timeout_files")
                                                                           or skips["core"])
        return result
    before = load_record(baseline).get("stages", {}).get("suite", {}).get("files") \
        or load_record(baseline).get("files") or {}
    if only:                                             # a partial run compares only the files it ran
        before = {name: entry for name, entry in before.items() if name in files}
    found = suite.diff(before, files)
    result["comparison"] = {"baseline": str(baseline), "baseline_totals": suite.totals_of(before),
                            **{key: found[key] for key in ("regressions", "timeouts", "missing", "fixed")}}
    result["passed"] = (not (found["regressions"] or found["timeouts"] or skips["core"])
                        and all(step["code"] == 0 for step in steps))
    return result


def stage_bench(arguments: list[str], root: Path = ROOT) -> dict:
    """The release benchmark, only when asked: scripts/release/release_gate.py (every suite against a baseline, any OS)."""
    command = [sys.executable, str(root / "scripts" / "release" / "release_gate.py"), *arguments]
    start = time.monotonic()
    code = subprocess.run(command, cwd=root).returncode            # its own output goes to the terminal
    return {"passed": code == 0, "code": code, "arguments": arguments, "seconds": round(time.monotonic() - start, 1)}


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def default_jobs() -> int:
    """Shards run at once: a quarter of the cores, 1 to 4 (the suite's own processes use the rest)."""
    return max(1, min(4, (os.cpu_count() or 1) // 4))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--stage", choices=("all", "fast", "measure", "suite", "bench"), default="all",
                        help="all = fast, measure, then suite (bench only when named)")
    parser.add_argument("--shards", type=int, default=DEFAULT_SHARDS)
    parser.add_argument("--jobs", type=int, default=default_jobs())
    parser.add_argument("--only", default="", help="suite: only the test files whose path contains this")
    parser.add_argument("--timeout", type=int, default=900, help="suite: seconds before a test file is killed")
    parser.add_argument("--baseline", default="", help="suite: compare with this record instead of the last one")
    parser.add_argument("--fresh", action="store_true", help="suite: discard this commit's shard results first")
    parser.add_argument("--out-dir", default=str(OUT_DIR))
    parser.add_argument("bench_args", nargs=argparse.REMAINDER, help="bench: arguments of release_gate after --")
    args = parser.parse_args(argv)
    if args.shards < 1:
        parser.error("--shards must be 1 or more")

    out_dir = Path(args.out_dir)
    commit, env = git_commit(), environment()
    env_id = env_hash(env)
    path = record_path(out_dir, commit, env_id)
    record = load_record(path) or {"commit": commit, "env_hash": env_id, "env": env, "stages": {}}
    record["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"CarlEgid verification: commit {commit}, environment {env_id} -> {path}", flush=True)
    passed = True

    if args.stage in ("all", "fast"):
        print("Stage 1: fast offline gate", flush=True)
        record["stages"]["fast"] = stage_fast(sys.executable)
        save_record(path, record)
        passed &= record["stages"]["fast"]["passed"]
        if not passed and args.stage == "all":
            print("Stage 1 failed: the full suite is not run.", flush=True)
            return 1

    if args.stage in ("all", "measure"):
        print("Stage 1b: structural measurement", flush=True)
        record["stages"]["measure"] = stage_measure(sys.executable)
        save_record(path, record)
        passed &= record["stages"]["measure"]["passed"]

    if args.stage in ("all", "suite"):
        print(f"Stage 2: full suite in {args.shards} shards, {args.jobs} at once", flush=True)
        shard_dir = out_dir / "shards" / f"{commit}-{env_id}"
        if args.fresh or commit.endswith("-dirty"):      # uncommitted changes: an earlier shard result may be stale
            for old in shard_dir.glob("shard-*.json"):
                old.unlink()
        baseline = Path(args.baseline) if args.baseline else last_suite_record(out_dir, path, env_id)
        suite = stage_suite(sys.executable, shard_dir, args.shards, args.jobs, args.only, args.timeout, baseline)
        record["stages"]["suite"] = suite
        save_record(path, record)
        passed &= suite["passed"]
        comparison = suite["comparison"]
        print(f"  totals: {suite['totals']}", flush=True)
        for reason, count in list(suite.get("skip_reasons", {}).items())[:10]:
            print(f"  skipped {count}x: {reason[:120]}", flush=True)
        for item in suite.get("core_skips", []):
            print(f"  CORE TEST SKIPPED (fails the stage): {item}", flush=True)
        if comparison is None:
            print("  no earlier full suite run recorded: " + ("nothing to compare with" if suite["partial"]
                                                                else "this run is the baseline"), flush=True)
        else:
            print(f"  baseline {comparison['baseline']}: {comparison['baseline_totals']}", flush=True)
            for key in ("regressions", "timeouts", "missing", "fixed"):
                print(f"  {key}: {len(comparison[key])}", flush=True)
                for item in comparison[key][:50]:
                    print(f"    {item}", flush=True)

    if args.stage == "bench":
        print("Stage 3: release benchmark", flush=True)
        bench_args = [arg for arg in args.bench_args if arg != "--"]
        record["stages"]["bench"] = stage_bench(bench_args)
        save_record(path, record)
        passed &= record["stages"]["bench"]["passed"]

    print(f"Verification {'passed' if passed else 'FAILED'}: {path}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
