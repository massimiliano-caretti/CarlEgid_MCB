from __future__ import annotations

import argparse
import sys
from datetime import date

from worklog import render, report, store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="worklog")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="append one entry")
    add.add_argument("file")
    add.add_argument("day", type=date.fromisoformat)
    add.add_argument("project")
    add.add_argument("minutes", type=int)
    add.add_argument("note", nargs="?", default="")
    rep = commands.add_parser("report", help="hours per project")
    rep.add_argument("file")
    rep.add_argument("--since", type=date.fromisoformat)
    rep.add_argument("--until", type=date.fromisoformat)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "add":
        store.append(args.file, store.Entry(args.day, args.project, args.minutes, args.note))
        return 0
    rows = report.totals(store.read(args.file), args.since, args.until)
    sys.stdout.write(render.table(rows))
    return 0
