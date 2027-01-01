"""
Settings A/B arms of the coding bench on a STAGING copy of CarlEgid (TODO_LIST T29, F114b, F110b, T37, CA-8).

A switch that is not a per-turn option of the bench (agent.localization_model_picks, agent.repro_finish_gate,
agent.failing_test_prefetch, agent.probe_nudge, agent.architect_editor + agent.editor_model) or a different version
of a module (CA-8: the localization ranking before CA-1) needs its own engine. One `run` measures ONE arm:

    python scripts/bench/coding_staging_ab.py list
    python scripts/bench/coding_staging_ab.py run ARM --root DIR [--dry-run] [--staging-lock F] [--gpu-lock F]
    python scripts/bench/coding_staging_ab.py report --root DIR [ARM ...] [--json FILE]     (scripts/bench/coding_staging_ab_report.py)

What a run does, in order:
  1. takes the staging lock (one staging copy at a time) and, unless --dry-run, the GPU lock (flock, blocking);
  2. waits while a chat is in progress on the live CarlEgid (its /api/chat-active/all; never starts beside one);
  3. exports the commit (`git archive`, default HEAD) into DIR/src-<sha>[-<arm>]: the staging engine and the bench run
     from that immutable copy, never from a checkout that may change during the run; an arm with `replace` gets the
     named files from another commit (CA-8: ranking.py of 321aae3c7, the ranking before CA-1);
  4. starts a staging copy with scripts/dev/staging.py (ports 8783-8785, a FRESH empty data folder, outward services
     off, no model warmed up) and the arm's settings (`--set`), and checks that the staging configuration holds them;
  5. runs each bench invocation of the arm against it (--engine, --results-dir DIR/bench, --label <arm>-<n>); before
     each task the bench prints "--> ": if a chat is then in progress on the live CarlEgid the bench is paused
     (SIGSTOP) until it ends, and every live chat seen is logged to DIR/bench/live_chats.jsonl so the report can
     flag the rows whose turn overlapped one (their times are not compared);
  6. stops the staging copy (also on SIGTERM / Ctrl-C) and appends the arm's record to DIR/bench/arms.jsonl.
--dry-run does all of it without the GPU: the bench gets --list (prints the tasks, sends no turn).

Exit codes: 0 done, 2 refused (busy GPU, staging tool missing, a setting not applied...), 3 not started (a live chat
lasted longer than --max-wait-s). Nothing is written into the live data/ folder: DIR must be outside it.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
STAGING_TOOL = Path("scripts") / "dev" / "staging.py"
BENCH = Path("scripts") / "bench" / "run_coding_bench.py"
COMMON = ("--harness-profile", "full")              # the default profile, named so that every row records it
MODEL_9B, MODEL_4B = "qwen3.5:9b", "qwen3.5:4b"
PRE_CA1 = "321aae3c7"                               # CA-1 (740bbdfd5) changed only ranking.py of the localization
RANKING = "engine/coding/analysis/localization/ranking.py"
MICRO_LOCALIZATION = ("m01", "m02", "m03", "m04", "m07")
MICRO_REST = ("m05", "m06", "m08")
V2_SHARED = ("01", "02", "03", "11", "12", "24")    # F110b's bug tasks + T37's failing-test tasks
# T29: eight Python v2 tasks of five kinds (bug fix single / multi, feature, refactor, failing test)
V2_T29 = ("01", "02", "04", "06", "11", "12", "22", "24")
# CA-8: the triggered v2 tasks whose first localized file differs between the two rankings
# (scripts/bench/localization_bench.py --baseline-ranking, docs/research/2026-12-01-coding_agent-staging-ab.md)
V2_CA8 = ("02", "03", "17", "19", "22", "23", "24")
POLL_S = 15.0


@dataclass(frozen=True)
class Arm:
    items: tuple[str, ...]                          # TODO_LIST items it serves
    model: str
    runs: tuple[tuple[str, ...], ...]               # bench invocations (suite, tasks, repeat)
    sets: tuple[str, ...] = ()                      # KEY=VALUE (YAML) of the staging configuration
    replace: dict[str, str] = field(default_factory=dict)   # path -> commit its content comes from
    baseline: str = ""                              # the arm it is compared with
    minutes: int = 0                                # estimated GPU minutes (typical turns)
    note: str = ""


def _micro(*tasks: str, repeat: int = 1) -> tuple[str, ...]:
    return ("--suite", "micro", *tasks, *(("--repeat", str(repeat)) if repeat > 1 else ()))


def _v2(*tasks: str) -> tuple[str, ...]:
    return ("--suite", "v2", *tasks)


ARMS: dict[str, Arm] = {
    "shared-a": Arm(("F114b", "F110b", "T37"), MODEL_9B,
                    (_micro(*MICRO_LOCALIZATION, repeat=2), _micro(*MICRO_REST), _v2(*V2_SHARED)), minutes=105,
                    note="defaults (both T37 switches on, model picks on, finish gate off): the A arm of the three"),
    "f114b-no-picks": Arm(("F114b",), MODEL_9B, (_micro(*MICRO_LOCALIZATION, repeat=2),),
                          ("agent.localization_model_picks=false",), baseline="shared-a", minutes=35),
    "f110b-gate-on": Arm(("F110b",), MODEL_9B, (_micro("m01", "m07"), _v2("01", "02", "03", "24")),
                         ("agent.repro_finish_gate=true",), baseline="shared-a", minutes=47),
    "t37-prefetch-off": Arm(("T37",), MODEL_9B, (_micro("m02", "m03"), _v2("11", "12")),
                            ('agent.failing_test_prefetch="off"',), baseline="shared-a", minutes=27),
    "t37-nudge-off": Arm(("T37",), MODEL_9B, (_micro(*MICRO_LOCALIZATION, *MICRO_REST),),
                         ('agent.probe_nudge="off"',), baseline="shared-a", minutes=28),
    # T29: auto can never engage here (no edit history, 9b + 4b cannot stay loaded together in 8 GB) and no
    # installed model has a coder name, so "on" needs the editor named: the global switch per arm (one model per arm)
    "t29-off-4b": Arm(("T29",), MODEL_4B, (_v2(*V2_T29),), minutes=40),
    "t29-on-4b": Arm(("T29",), MODEL_4B, (_v2(*V2_T29),),
                     ('agent.architect_editor="on"', f"agent.editor_model={MODEL_9B}"), baseline="t29-off-4b",
                     minutes=45, note="architect qwen3.5:4b -> editor qwen3.5:9b (one swap per turn)"),
    "t29-on-9b": Arm(("T29",), MODEL_9B, (_v2(*V2_T29),),
                     ('agent.architect_editor="on"', f"agent.editor_model={MODEL_4B}"), baseline="t29-off-9b",
                     minutes=45, note="architect qwen3.5:9b -> editor qwen3.5:4b (one swap per turn)"),
    "t29-off-9b": Arm(("T29",), MODEL_9B, (_v2(*V2_T29),), minutes=40,
                      note="skip when CA-0's CarlEgid rows of these tasks were measured on a staging copy of the "
                           "same commit (then report against them)"),
    "ca8-baseline-ranking": Arm(("CA-8",), MODEL_9B, (_v2(*V2_CA8),), replace={RANKING: PRE_CA1},
                                baseline="ca8-new-ranking", minutes=70),
    "ca8-new-ranking": Arm(("CA-8",), MODEL_9B, (_v2(*V2_CA8),), minutes=70,
                           note="skip when CA-0's CarlEgid arm (same commit, staging copy) holds these tasks"),
}


class Refused(RuntimeError):
    """The arm cannot run (exit code 2)."""


# --------------------------------------------------------------------------- #
# Commands of an arm
# --------------------------------------------------------------------------- #

def bench_commands(name: str, arm: Arm, python: str, src: Path, engine: str, results: Path,
                   dry_run: bool = False) -> list[tuple[str, list[str]]]:
    """(label, command) of every bench invocation of the arm."""
    commands = []
    for number, run in enumerate(arm.runs, 1):
        label = f"{name}-{number}"
        command = [python, str(src / BENCH), *run, "--model", arm.model, *COMMON, "--engine", engine,
                   "--results-dir", str(results), "--label", label]
        commands.append((label, command + (["--list"] if dry_run else [])))
    return commands


def staging_command(python: str, src: Path, root: Path, stage: str, empty_data: Path, local_config: Path | None,
                    arm: Arm) -> list[str]:
    command = [python, str(src / STAGING_TOOL), "start", "--root", str(root), "--name", stage, "--no-interface",
               "--source-data", str(empty_data)]
    if local_config is not None:
        command += ["--local-config", str(local_config)]
    for item in arm.sets:
        command += ["--set", item]
    return command


def missing_sets(config: dict, sets: tuple[str, ...]) -> list[str]:
    """The arm's settings the staging configuration does not hold (dotted KEY=VALUE, VALUE in YAML)."""
    import yaml

    missing = []
    for item in sets:
        key, _, raw = item.partition("=")
        node = config
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if node != yaml.safe_load(raw):
            missing.append(item)
    return missing


def inside(path: Path, folder: Path) -> bool:
    path, folder = path.resolve(), folder.resolve()
    return path == folder or folder in path.parents


# --------------------------------------------------------------------------- #
# Source export
# --------------------------------------------------------------------------- #

def git(*args: str, project: Path = PROJECT_DIR, text: bool = True):
    return subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=text, check=True).stdout


def export_source(root: Path, rev: str, name: str, arm: Arm, staging_tool: Path | None) -> tuple[Path, str]:
    """The commit (plus the arm's replaced files) as a folder of its own; returns (folder, commit sha)."""
    sha = git("rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    src = root / (f"src-{sha[:10]}" + (f"-{name}" if arm.replace else ""))
    if not (src / ".exported").is_file():
        shutil.rmtree(src, ignore_errors=True)
        src.mkdir(parents=True)
        archive = git("archive", "--format=tar", sha, text=False)
        subprocess.run(["tar", "-x", "-C", str(src)], input=archive, check=True)
        for path, commit in arm.replace.items():
            (src / path).write_bytes(git("show", f"{commit}:{path}", text=False))
        (src / ".exported").write_text(json.dumps({"commit": sha, "replace": arm.replace}), encoding="utf-8")
    if not (src / STAGING_TOOL).is_file():
        if staging_tool is None or not staging_tool.is_file():
            raise Refused(f"{STAGING_TOOL} is not in commit {sha[:10]}: pass --staging-tool FILE (the staging copy "
                          "tool, docs/STAGING.md)")
        (src / STAGING_TOOL).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(staging_tool, src / STAGING_TOOL)
    return src, sha


def live_local_config(explicit: str) -> Path | None:
    """The live settings.local.yaml (read only): beside this checkout, else beside the main checkout of the repo."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    candidates = [PROJECT_DIR / "config" / "settings.local.yaml"]
    try:
        common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        candidates.append(common.parent / "config" / "settings.local.yaml")
    except (subprocess.CalledProcessError, OSError):
        pass
    return next((path for path in candidates if path.is_file()), None)


# --------------------------------------------------------------------------- #
# The live CarlEgid's chats
# --------------------------------------------------------------------------- #

class LiveChats:
    """The chats in progress on the live CarlEgid (its engine over https or plain http); unreachable = none."""

    def __init__(self, port: int = 8780, fetch=None):
        self.urls = (f"https://127.0.0.1:{port}", f"http://127.0.0.1:{port}")
        self.fetch = fetch or self._fetch

    def _fetch(self, url: str) -> dict:
        context = ssl._create_unverified_context()          # the live engine's own self-signed certificate
        with urllib.request.urlopen(url + "/api/chat-active/all", timeout=10, context=context) as response:
            return json.loads(response.read().decode() or "{}")

    def active(self) -> int:
        for url in self.urls:
            try:
                return len(self.fetch(url).get("conversation_ids") or [])
            except (urllib.error.URLError, OSError, ValueError):
                continue
        return 0

    def wait_free(self, max_wait_s: float, log, poll_s: float = POLL_S, sleep=time.sleep) -> bool:
        waited = 0.0
        while self.active():
            if waited >= max_wait_s:
                return False
            if waited == 0:
                log("a chat is in progress on the live CarlEgid: waiting")
            sleep(poll_s)
            waited += poll_s
        return True


class Watch(threading.Thread):
    """Logs every live chat seen while the arm runs (DIR/bench/live_chats.jsonl), for the report's overlap flag."""

    def __init__(self, chats: LiveChats, log_file: Path, poll_s: float = POLL_S):
        super().__init__(daemon=True)
        self.chats, self.log_file, self.poll_s = chats, log_file, poll_s
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.wait(self.poll_s):
            count = self.chats.active()
            if count:
                with self.log_file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"t": round(time.time(), 1), "active": count}) + "\n")


def run_bench(command: list[str], cwd: Path, env: dict, chats: LiveChats | None, max_wait_s: float, log_file: Path,
              log) -> int:
    """One bench invocation; paused (SIGSTOP) before a task while a live chat is in progress (chats None: never, the
    bench's own guard waits before each task: run_coding_bench.py's live_chat_guard)."""
    with log_file.open("a", encoding="utf-8") as out:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, bufsize=1)
        try:
            for line in process.stdout:
                out.write(line)
                out.flush()
                log(line.rstrip())
                if chats is not None and line.startswith("--> ") and chats.active():
                    os.kill(process.pid, signal.SIGSTOP)
                    log("    paused: a chat is in progress on the live CarlEgid")
                    free = chats.wait_free(max_wait_s, log)
                    os.kill(process.pid, signal.SIGCONT)
                    if not free:
                        process.terminate()
                        log("    stopped: the live chat lasted longer than --max-wait-s")
                        process.wait()
                        return 3
            return process.wait()
        finally:
            if process.poll() is None:
                os.kill(process.pid, signal.SIGCONT)
                process.terminate()
                try:
                    process.wait(30)
                except subprocess.TimeoutExpired:
                    process.kill()


# --------------------------------------------------------------------------- #
# One arm
# --------------------------------------------------------------------------- #

def lock(path: Path, log):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log(f"waiting for {path}")
        fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def run_arm(args, log=print) -> int:
    import yaml

    name = args.arm
    arm = ARMS[name]
    root = Path(args.root).expanduser().resolve()
    if inside(root, PROJECT_DIR / "data") or (args.live_data and inside(root, Path(args.live_data))):
        raise Refused(f"{root} is inside a live data folder")
    python = args.python or sys.executable
    bench_dir = root / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)
    locks = [lock(Path(args.staging_lock or root / "staging.lock"), log)]
    if not args.dry_run:
        locks.append(lock(Path(args.gpu_lock or root / "gpu.lock"), log))
    chats = LiveChats(args.live_port)
    if not chats.wait_free(args.max_wait_s, log):
        log("not started: a chat is in progress on the live CarlEgid")
        return 3
    src, sha = export_source(root, args.rev, name, arm, Path(args.staging_tool) if args.staging_tool else None)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stage = f"ab-{name}-{stamp}"
    empty = root / "empty_data"
    empty.mkdir(exist_ok=True)
    record = {"arm": name, "items": list(arm.items), "model": arm.model, "sets": list(arm.sets),
              "replace": arm.replace, "baseline": arm.baseline, "commit": sha, "src": str(src),
              "stage": str(root / "stages" / stage), "dry_run": bool(args.dry_run),
              "started": datetime.now().isoformat(timespec="seconds"), "labels": [], "exit": None}
    tool = [python, str(src / STAGING_TOOL)]
    started = subprocess.run(staging_command(python, src, root / "stages", stage, empty,
                                             live_local_config(args.local_config), arm),
                             cwd=src, capture_output=True, text=True)
    watch = None
    try:
        if started.returncode != 0:
            raise Refused(f"the staging copy did not start:\n{started.stdout[-1500:]}{started.stderr[-1500:]}")
        report = json.loads(started.stdout[started.stdout.index("{"):])
        config = yaml.safe_load(Path(report["config"]).read_text(encoding="utf-8"))
        missing = missing_sets(config, arm.sets)
        if missing:
            raise Refused(f"the staging configuration does not hold {missing}")
        engine = report["engine"]["url"]
        log(f"staging engine {engine} ({record['stage']}), commit {sha[:10]}"
            + (f", {', '.join(arm.replace)} from {', '.join(arm.replace.values())}" if arm.replace else ""))
        env = {**os.environ, "CARLEGID_CONFIG": report["config"],
               "CARLEGID_LOCAL_CONFIG": str(Path(report["config"]).with_name("settings.local.yaml")),
               "CARLEGID_STAGING": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        watch = Watch(chats, bench_dir / "live_chats.jsonl")
        watch.start()
        code = 0
        for label, command in bench_commands(name, arm, python, src, engine, bench_dir, args.dry_run):
            record["labels"].append(label)
            log(f"bench {label}: {' '.join(command[2:])}")
            code = run_bench(command, src, env, chats, args.max_wait_s, root / f"{stage}.log", log)
            if code != 0:
                break
        record["exit"] = code
        return code
    finally:
        if watch is not None:
            watch.done.set()
        stopped = subprocess.run([*tool, "stop", "--root", str(root / "stages"), "--name", stage], cwd=src,
                                 capture_output=True, text=True)
        record["stopped"] = stopped.returncode == 0
        record["ended"] = datetime.now().isoformat(timespec="seconds")
        with (bench_dir / "arms.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        log(f"staging copy stopped ({'ok' if record['stopped'] else stopped.stderr[-300:]}); arm record: "
            f"{bench_dir / 'arms.jsonl'}")
        for handle in locks:
            handle.close()


def list_arms() -> str:
    lines = []
    for name, arm in ARMS.items():
        runs = " + ".join(" ".join(run) for run in arm.runs)
        lines.append(f"{name:22} {','.join(arm.items):18} {arm.model:11} ~{arm.minutes:>3} min  {runs}"
                     + (f"  [{' '.join(arm.sets)}]" if arm.sets else "")
                     + (f"  [replace {', '.join(f'{p}@{c}' for p, c in arm.replace.items())}]" if arm.replace else "")
                     + (f"  vs {arm.baseline}" if arm.baseline else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="the arms, their tasks, settings and estimated minutes")
    run = commands.add_parser("run", help="measure one arm on a staging copy")
    run.add_argument("arm", choices=sorted(ARMS))
    run.add_argument("--root", required=True, help="folder of the sources, staging copies and bench results")
    run.add_argument("--dry-run", action="store_true", help="everything but the turns (the bench lists its tasks)")
    run.add_argument("--rev", default="HEAD", help="the commit measured (default HEAD)")
    run.add_argument("--staging-lock", default=os.environ.get("CARLEGID_STAGING_LOCK", ""))
    run.add_argument("--gpu-lock", default=os.environ.get("CARLEGID_GPU_LOCK", ""))
    run.add_argument("--staging-tool", help="scripts/dev/staging.py to use when the commit has none")
    run.add_argument("--local-config", default="", help="the live settings.local.yaml (read only)")
    run.add_argument("--live-data", default="", help="the live data folder (refused as --root)")
    run.add_argument("--live-port", type=int, default=8780, help="the live engine's port (chats in progress)")
    run.add_argument("--max-wait-s", type=float, default=3600, help="longest wait for a live chat to end")
    run.add_argument("--python", help="the engine's Python (default: this one)")
    report = commands.add_parser("report", help="compare the arms measured under --root")
    report.add_argument("arms", nargs="*")
    report.add_argument("--root", required=True)
    report.add_argument("--json", default="")
    args = parser.parse_args(argv)
    if args.command == "list":
        print(list_arms())
        return 0
    if args.command == "report":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import coding_staging_ab_report as staging_ab_report

        return staging_ab_report.main(Path(args.root).expanduser().resolve(), args.arms, args.json)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)            # a queue's log file shows the waits and tasks live
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(3))      # `timeout` / the queue: the staging copy is stopped
    try:
        return run_arm(args)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
