import argparse
import sys

from logscan.scan import count_by_level, filter_lines

parser = argparse.ArgumentParser(prog="logscan")
parser.add_argument("file")
parser.add_argument("--min-level", default="DEBUG")
parser.add_argument("--component")
parser.add_argument("--count", action="store_true")
args = parser.parse_args()
with open(args.file, encoding="utf-8") as handle:
    lines = handle.readlines()
if args.count:
    for level, number in count_by_level(lines).items():
        print(f"{level} {number}")
else:
    for line in filter_lines(lines, args.min_level, args.component):
        print(line)
sys.exit(0)
