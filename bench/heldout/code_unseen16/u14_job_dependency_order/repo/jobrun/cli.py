from __future__ import annotations

import argparse
import sys

from jobrun.config import ConfigError, load
from jobrun.planner import plan
from jobrun.runner import run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobrun")
    parser.add_argument("file")
    parser.add_argument("--only", action="append")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        jobs = load(args.file)
        order = plan(jobs, args.only)
    except ConfigError as error:
        print(f"jobrun: {error}", file=sys.stderr)
        return 2
    if args.dry_run:
        for name in order:
            print(name)
        return 0
    results = run(jobs, order)
    for name, status in results.items():
        print(f"{status:>8}  {name}")
    return 0 if all(status == "ok" for status in results.values()) else 1
