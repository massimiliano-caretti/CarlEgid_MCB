"""
The measured cost of each feature (I219-22): what turning ONE feature off (features.disabled: [name]) saves against
the full profile, offline, with no model and no real data (the structural measurement's isolated settings and
scripted fixture turns, scripts/dev/structural_measure.py):

  prompt   tokens of the first request of the fixture conversation and coding turns (system / tools / total)
  start    median seconds of create_app + build_services over --repeat fresh processes
  load     engine modules imported and peak RSS after a start

    python scripts/dev/feature_cost.py [--repeat 3] [--features memory coding ...] [--json out.json] [--gate]

Each run is saved as data/bench/feature_cost/<commit>.json and compared with the previous record: the full profile's
first-request tokens or modules growing, or one feature's token cost growing by more than GROWTH_TOKENS and
GROWTH_SHARE, is flagged (--gate: exit code 1), so `full` getting heavier is seen at the commit that did it.

A positive number is what the feature costs when it is on. Timings are noisy on a busy machine (each is a median of
fresh processes, reported with the spread); tokens and modules are exact. Nothing calls a model or the network.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "dev"))

OUT_DIR = ROOT / "data" / "bench" / "feature_cost"
GROWTH_TOKENS, GROWTH_SHARE = 100, 0.05       # a cost must grow by both to be flagged (tokens are exact)
TURN_KEYS = {"first.system_tokens": "system", "first.tools_tokens": "tools", "first.total_tokens": "first"}


def _disable(config: Path, feature: str | None) -> None:
    """The isolated settings with `feature` in features.disabled (None: the full profile as written)."""
    if feature is None:
        return
    import yaml

    data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    data.setdefault("features", {})["disabled"] = [feature]
    config.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def child(part: str, folder: Path, feature: str | None) -> None:
    """One fresh process: the fixture turns, a start, or a start and its load, with `feature` off."""
    import tests.conftest as test_setup
    import structural_measure as sm

    write = test_setup.write_isolated_config

    def written(target: Path) -> Path:
        config = write(target)
        _disable(config, feature)
        return config

    test_setup.write_isolated_config = written
    folder.mkdir(parents=True, exist_ok=True)
    if part == "fixtures":
        turns = sm.fixture_turns(folder)
        print(json.dumps({name: {label: size.get(key) for key, label in TURN_KEYS.items()}
                          for name, size in turns.items() if name in ("conversation", "coding")}))
    elif part == "load":
        import resource

        sm.start_once(folder)
        print(json.dumps({"modules": sum(name.startswith("engine.") for name in sys.modules),
                          "rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}))
    else:
        print(sm.start_once(folder))


def _run(part: str, folder: Path, feature: str | None) -> str:
    args = [sys.executable, __file__, "--child", part, str(folder)] + (["--feature", feature] if feature else [])
    done = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=900)
    if done.returncode != 0:
        raise RuntimeError(f"{part} with {feature or 'full'} failed:\n{done.stderr[-2000:]}")
    return done.stdout.strip().splitlines()[-1]


def measure(feature: str | None, repeat: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="carlegid-feature-cost-") as temporary:
        folder = Path(temporary)
        turns = json.loads(_run("fixtures", folder / "fixtures", feature))
        _run("start", folder / "start", feature)                       # the first start creates the database
        starts = [float(_run("start", folder / "start", feature)) for _ in range(repeat)]
        load = json.loads(_run("load", folder / "start", feature))
    return {"turns": turns, "start_s": round(statistics.median(starts), 3),
            "start_spread_s": round(max(starts) - min(starts), 3), **load}


def costs(full: dict, without: dict) -> dict:
    """What the feature costs when on: full minus the profile without it."""
    found = {f"{turn}.{label}": (full["turns"][turn][label] or 0) - (without["turns"].get(turn, {}).get(label) or 0)
             for turn in full["turns"] for label in TURN_KEYS.values()}
    found.update(start_s=round(full["start_s"] - without["start_s"], 3), modules=full["modules"] - without["modules"],
                 rss_mb=round(full["rss_mb"] - without["rss_mb"], 1))
    return found


def flagged(base: dict, current: dict) -> list[str]:
    """What got heavier since the previous record (full profile and each feature's token cost)."""
    found = []
    for turn, sizes in current["full"]["turns"].items():
        before = base["full"]["turns"].get(turn, {}).get("first")
        if before and sizes["first"] - before > max(GROWTH_TOKENS, GROWTH_SHARE * before):
            found.append(f"full {turn} first request {before} -> {sizes['first']} tokens")
    if current["full"]["modules"] > base["full"]["modules"]:
        found.append(f"full modules {base['full']['modules']} -> {current['full']['modules']}")
    for name, cost in current["costs"].items():
        old = base["costs"].get(name)
        for key, value in cost.items() if old else ():
            previous = old.get(key)
            if key.endswith((".first", ".tools", ".system")) and isinstance(previous, (int, float)) and \
                    value - previous > max(GROWTH_TOKENS, GROWTH_SHARE * abs(previous)):
                found.append(f"{name} {key} {previous} -> {value} tokens")
    return found


def _commit() -> str:
    done = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True,
                           text=True).stdout.strip()
    return (done.stdout.strip() or "unknown") + ("-dirty" if dirty else "")


def main(argv: list[str] | None = None) -> int:
    from engine.core.features import FEATURES

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--features", nargs="*", default=[name for name in FEATURES if name != "core"])
    parser.add_argument("--json", default="")
    parser.add_argument("--gate", action="store_true", help="exit code 1 when something got heavier")
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--child", nargs=2, metavar=("PART", "FOLDER"), help=argparse.SUPPRESS)
    parser.add_argument("--feature", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        child(args.child[0], Path(args.child[1]), args.feature)
        return 0
    full = measure(None, args.repeat)
    rows = {}
    print(f"full: start {full['start_s']} s (spread {full['start_spread_s']}), {full['modules']} modules, "
          f"{full['rss_mb']} MB, first request tokens {full['turns']}", flush=True)
    for name in args.features:
        rows[name] = costs(full, measure(name, args.repeat))
        print(f"{name:12s} {json.dumps(rows[name])}", flush=True)
    record = {"commit": _commit(), "full": full, "costs": rows}
    if args.json:
        Path(args.json).write_text(json.dumps(record, indent=1), encoding="utf-8")
    previous = sorted(OUT_DIR.glob("*.json"), key=lambda path: path.stat().st_mtime) if OUT_DIR.exists() else []
    previous = [path for path in previous if path.stem != record["commit"]]
    problems = flagged(json.loads(previous[-1].read_text(encoding="utf-8")), record) if previous else []
    print("\n".join(f"HEAVIER: {line}" for line in problems) or "nothing heavier than the previous record")
    if not args.no_save:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / f"{record['commit']}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return 1 if args.gate and problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
