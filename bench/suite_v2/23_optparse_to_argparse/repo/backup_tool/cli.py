from __future__ import annotations

import optparse
from pathlib import Path

from backup_tool.core import Plan


def build_parser() -> optparse.OptionParser:
    parser = optparse.OptionParser(usage="%prog --source DIR --dest DIR [options]", prog="backup-tool")
    parser.add_option("-s", "--source", help="folder to back up")
    parser.add_option("-d", "--dest", help="destination folder")
    parser.add_option("-k", "--keep", type="int", default=7, help="number of backups to keep [default: %default]")
    parser.add_option("-x", "--exclude", action="append", default=[], help="glob pattern to skip (repeatable)")
    parser.add_option("-n", "--dry-run", action="store_true", default=False, help="only print what would be done")
    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    try:
        options, args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args:
        print(f"unexpected arguments: {' '.join(args)}")
        return 2
    if not options.source or not options.dest:
        print("--source and --dest are required")
        return 2
    if options.keep < 1:
        print("--keep must be at least 1")
        return 2
    plan = Plan(Path(options.source), Path(options.dest), options.keep, options.exclude, options.dry_run)
    print(plan.describe())
    return 0
