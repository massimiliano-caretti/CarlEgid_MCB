from __future__ import annotations

import argparse
from pathlib import Path

from backup_tool import __version__
from backup_tool.core import Plan


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="backup-tool", usage="%(prog)s --source DIR --dest DIR [options]")
    parser.add_argument("-s", "--source", help="folder to back up")
    parser.add_argument("-d", "--dest", help="destination folder")
    parser.add_argument("-k", "--keep", type=int, default=7, help="number of backups to keep [default: %(default)s]")
    parser.add_argument("-x", "--exclude", action="append", default=[], help="glob pattern to skip (repeatable)")
    parser.add_argument("-n", "--dry-run", action="store_true", default=False, help="only print what would be done")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    try:
        options = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if not options.source or not options.dest:
        print("--source and --dest are required")
        return 2
    if options.keep < 1:
        print("--keep must be at least 1")
        return 2
    plan = Plan(Path(options.source), Path(options.dest), options.keep, options.exclude, options.dry_run)
    print(plan.describe())
    return 0
