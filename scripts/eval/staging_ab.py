"""
An A/B of a setting that has no per-turn switch, on staging copies of CarlEgid: one fresh copy per arm with the arm's
settings (scripts/dev/staging.py --set), the same measuring command run against each, every copy stopped after its
arm. The live CarlEgid, its data and its ports are never touched.

    python scripts/eval/staging_ab.py --root DIR --prefix t11 \\
        --arm ic-on:agent.intent_contract=true --arm ic-off:agent.intent_contract=false \\
        --lock DIR/staging.lock --source-data LIVE/data --local-config LIVE/config/settings.local.yaml -- \\
        python scripts/eval/run_comprehension_eval.py --engine {engine} --model qwen3.5:9b --category constraint \\
            --label t11-{arm} --results-dir {results} --yield-live

Each arm: `staging.py start --no-interface --set ...` on a NEW copy named <prefix>_<arm>_<time> (so the arm's
settings are the copy's; --source-data and --local-config name the live data folder and settings.local.yaml when
this checkout has none, e.g. a git worktree: both are only read), a check that the copy's settings file holds every
value of the arm, the command with {engine} (the copy's URL), {arm}, {results} (DIR/<prefix>_results, shared by the
arms) and {stage} (the copy's folder) replaced, run with the copy's environment (staging.py env: CARLEGID_CONFIG, CARLEGID_ENGINE_URL, ...), then
`staging.py stop` whatever happened. --lock files (flock, e.g. the staging and the GPU lock) are held for the whole
A/B: one staging instance at a time (never wrap staging_ab.py in an outer flock on the same files: it would wait
for itself). The summary (arms, settings checked, exit codes, minutes) is printed and written
to {results}/<prefix>_ab_<time>.json. Staging folders are never deleted (staging.py never deletes either).
A SIGTERM or SIGHUP (a queue's timeout, a closed terminal) ends the arm like Ctrl+C: the measuring command is killed
and the copy is still stopped, so no staging engine is left on the ports.
Exit code: 0 every arm's command succeeded, 1 a command failed, 2 a copy could not be made or started.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
STAGING_TOOL = PROJECT_DIR / "scripts" / "dev" / "staging.py"


def parse_arm(text: str) -> tuple[str, list[str]]:
    """'ic-on:agent.intent_contract=true,agent.x=1' -> ('ic-on', ['agent.intent_contract=true', 'agent.x=1']);
    a bare NAME is an arm with the staging copy's settings unchanged (one copy for a whole-model comparison)."""
    name, _, settings = text.partition(":")
    name = name.strip()
    if not name or not name.replace("-", "").replace("_", "").isalnum():
        raise argparse.ArgumentTypeError(f"--arm {text!r}: expected NAME[:KEY=VALUE[,KEY=VALUE]] (NAME letters, digits, - _)")
    pairs = [item.strip() for item in settings.split(",") if item.strip()]
    if any("=" not in item for item in pairs):
        raise argparse.ArgumentTypeError(f"--arm {text!r}: every setting is KEY=VALUE")
    return name, pairs


def dotted(config: dict, key: str):
    node = config
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def settings_hold(config_file: Path, pairs: list[str]) -> list[str]:
    """The arm's settings the copy's settings file does NOT hold ([] = all of them, as YAML values)."""
    import yaml

    config = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
    wrong = []
    for pair in pairs:
        key, _, raw = pair.partition("=")
        if dotted(config, key.strip()) != yaml.safe_load(raw):
            wrong.append(f"{key.strip()}={dotted(config, key.strip())!r} (wanted {raw})")
    return wrong


def parse_env(text: str) -> dict[str, str]:
    """`staging.py env` lines (export KEY="json string") as a dict."""
    found = {}
    for line in text.splitlines():
        if line.startswith("export ") and "=" in line:
            key, _, value = line[len("export "):].partition("=")
            found[key.strip()] = json.loads(value)
    return found


@contextlib.contextmanager
def held(locks: list[Path], say=print):
    """Every lock file held (flock, exclusive, waiting when another run holds it) until the block ends."""
    handles = []
    try:
        for path in locks:
            handle = open(path, "a+")                    # noqa: SIM115 - closed below
            handles.append(handle)
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                say(f"staging_ab: waiting for {path}", file=sys.stderr, flush=True)
                fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        for handle in reversed(handles):
            fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()


def substitute(command: list[str], values: dict[str, str]) -> list[str]:
    out = []
    for part in command:
        for key, value in values.items():
            part = part.replace("{" + key + "}", value)
        out.append(part)
    return out


def run_arm(tool: Path, root: Path, name: str, arm: str, pairs: list[str], command: list[str], results: Path,
            python: str = sys.executable, runner=subprocess.run, say=print, making: list[str] | None = None) -> dict:
    """One arm: a new copy started, its settings checked, the command run against it, the copy stopped."""
    base = [python, str(tool)]
    where = ["--root", str(root), "--name", name]
    began = time.monotonic()
    row: dict = {"arm": arm, "stage": str(root / name), "set": pairs}
    sets = [item for pair in pairs for item in ("--set", pair)]
    try:
        started = runner([*base, "start", *where, "--no-interface", *(making or []), *sets],
                         capture_output=True, text=True)
        if started.returncode != 0:
            row.update(status="not started", detail=(started.stderr or started.stdout)[-2000:])
            return row
        env_lines = runner([*base, "env", *where], capture_output=True, text=True)
        env = parse_env(env_lines.stdout)
        wrong = settings_hold(Path(env["CARLEGID_CONFIG"]), pairs)
        row["settings_checked"] = not wrong
        if wrong:
            row.update(status="wrong settings", detail="; ".join(wrong))
            return row
        engine = env["CARLEGID_ENGINE_URL"]
        final = substitute(command, {"engine": engine, "arm": arm, "results": str(results),
                                     "stage": str(root / name)})
        say(f"staging_ab: arm {arm} on {engine}: {' '.join(final)}", file=sys.stderr, flush=True)
        done = runner(final, env={**os.environ, **env}, cwd=PROJECT_DIR)
        row.update(engine=engine, command=final, exit_code=done.returncode,
                   status="ok" if done.returncode == 0 else "command failed")
        return row
    finally:
        stopped = runner([*base, "stop", *where], capture_output=True, text=True)
        row["stopped"] = stopped.returncode == 0
        row["minutes"] = round((time.monotonic() - began) / 60, 1)


def parse_args(argv: list[str] | None = None) -> tuple[argparse.Namespace, list[str]]:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" not in argv:
        raise SystemExit("staging_ab: the measuring command follows `--`")
    split = argv.index("--")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", required=True, type=Path, help="folder of the staging copies and of the results")
    parser.add_argument("--prefix", required=True, help="name prefix of the copies and of the results folder")
    parser.add_argument("--arm", action="append", required=True, type=parse_arm, metavar="NAME:KEY=VALUE[,...]")
    parser.add_argument("--lock", action="append", default=[], type=Path, help="flock file held for the whole A/B")
    parser.add_argument("--staging-tool", type=Path, default=STAGING_TOOL)
    parser.add_argument("--source-data", type=Path, help="the live data folder to copy (only read; staging.py's default "
                        "is paths.data_dir of this checkout)")
    parser.add_argument("--local-config", type=Path, help="the live settings.local.yaml (only read)")
    args = parser.parse_args(argv[:split])
    command = argv[split + 1:]
    if not command:
        raise SystemExit("staging_ab: the measuring command after `--` is empty")
    return args, command


def interrupt_on_termination(signals=(signal.SIGTERM, signal.SIGHUP)) -> None:
    """SIGTERM / SIGHUP raise KeyboardInterrupt: subprocess.run kills the command and run_arm's `finally` stops the
    copy (by default a terminated Python runs no `finally`, and the staging engine would stay up)."""
    def stop(signum, frame):
        raise KeyboardInterrupt(f"signal {signum}")

    for number in signals:
        signal.signal(number, stop)


def main(argv: list[str] | None = None, runner=subprocess.run) -> int:
    args, command = parse_args(argv)
    if not args.staging_tool.is_file():
        print(f"staging_ab: {args.staging_tool} is missing (the staging tool, docs/STAGING.md)", file=sys.stderr)
        return 2
    if len({name for name, _ in args.arm}) != len(args.arm):
        print("staging_ab: two arms with the same name", file=sys.stderr)
        return 2
    root = args.root.expanduser().resolve()
    results = root / f"{args.prefix}_results"
    results.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    making = [*(["--source-data", str(args.source_data.expanduser())] if args.source_data else []),
              *(["--local-config", str(args.local_config.expanduser())] if args.local_config else [])]
    rows = []
    with held(args.lock):
        for arm, pairs in args.arm:
            row = run_arm(args.staging_tool, root, f"{args.prefix}_{arm}_{stamp}", arm, pairs, command, results,
                          runner=runner, making=making)
            rows.append(row)
            if row["status"] in {"not started", "wrong settings"}:
                break
    summary = {"prefix": args.prefix, "started": stamp, "command": command, "arms": rows}
    (results / f"{args.prefix}_ab_{stamp}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    if any(row["status"] in {"not started", "wrong settings"} for row in rows):
        return 2
    return 0 if all(row["status"] == "ok" for row in rows) else 1


if __name__ == "__main__":
    interrupt_on_termination()
    raise SystemExit(main())
