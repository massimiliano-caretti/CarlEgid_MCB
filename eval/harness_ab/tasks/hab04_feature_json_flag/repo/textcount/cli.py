"""textcount FILE...: lines, words and characters of each file, then the total."""

import argparse
import sys
from pathlib import Path

from textcount.counting import Counts, count_text


def plain(counts: Counts, label: str) -> str:
    return f"{counts.lines:>7} {counts.words:>7} {counts.chars:>7} {label}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="textcount")
    parser.add_argument("files", nargs="+")
    args = parser.parse_args(argv)
    total = Counts()
    for name in args.files:
        counts = count_text(Path(name).read_text(encoding="utf-8"))
        total = total + counts
        print(plain(counts, name))
    if len(args.files) > 1:
        print(plain(total, "total"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
