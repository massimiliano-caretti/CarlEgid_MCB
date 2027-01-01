from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta

from worklog import render, report, store


WEEK = re.compile(r"^(\d{4})-W(\d{2})$")


def iso_week(text: str) -> tuple[date, date]:
    """'2026-W10' -> (Monday, Sunday) of that ISO week."""
    match = WEEK.match(text)
    if not match:
        raise argparse.ArgumentTypeError(f"{text!r} is not an ISO week like 2026-W10")
    try:
        monday = date.fromisocalendar(int(match[1]), int(match[2]), 1)
    except ValueError:
        raise argparse.ArgumentTypeError(f"week {text!r} does not exist") from None
    return monday, monday + timedelta(days=6)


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
    rep.add_argument("--week", type=iso_week, help="an ISO week, e.g. 2026-W10 (Monday to Sunday)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "report" and args.week:
        if args.since or args.until:
            parser.error("--week cannot be combined with --since or --until")
        args.since, args.until = args.week
    if args.command == "add":
        store.append(args.file, store.Entry(args.day, args.project, args.minutes, args.note))
        return 0
    rows = report.totals(store.read(args.file), args.since, args.until)
    sys.stdout.write(render.table(rows))
    return 0
