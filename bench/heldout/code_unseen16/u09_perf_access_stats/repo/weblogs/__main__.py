import sys

from weblogs.parse import parse_lines
from weblogs.report import render

with open(sys.argv[1], encoding="utf-8") as handle:
    sys.stdout.write(render(list(parse_lines(handle))))
