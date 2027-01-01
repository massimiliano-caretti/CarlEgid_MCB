import argparse
import csv

from tabula import render

parser = argparse.ArgumentParser(prog="tabula")
parser.add_argument("file")
parser.add_argument("--max-width", type=int)
args = parser.parse_args()
with open(args.file, encoding="utf-8", newline="") as handle:
    rows = list(csv.reader(handle))
print(render(rows[1:], rows[0], max_width=args.max_width))
