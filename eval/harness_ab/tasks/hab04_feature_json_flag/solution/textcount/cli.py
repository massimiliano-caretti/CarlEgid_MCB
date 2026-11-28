"""textcount FILE...: lines, words and characters of each file, then the total (--json: JSON objects)."""

import argparse
import json
import sys
from pathlib import Path

from textcount.counting import Counts, count_text


def plain(counts: Counts, label: str) -> str:
    return f"{counts.lines:>7} {counts.words:>7} {counts.chars:>7} {label}"


def as_json(counts: Counts, label: str | None) -> str:
    fields = {"file": label} if label is not None else {}
    fields.update(lines=counts.lines, words=counts.words, chars=counts.chars)
    return json.dumps(fields)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="textcount")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--json", action="store_true", help="print JSON objects")
    args = parser.parse_args(argv)
    several = len(args.files) > 1
    total = Counts()
    for name in args.files:
        counts = count_text(Path(name).read_text(encoding="utf-8"))
        total = total + counts
        print(as_json(counts, name if several else None) if args.json else plain(counts, name))
    if several:
        print(as_json(total, "total") if args.json else plain(total, "total"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
