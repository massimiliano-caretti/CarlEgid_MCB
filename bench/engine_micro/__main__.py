"""python -m bench.engine_micro [--repeat N] [case ...]: the micro-benchmarks' medians as JSON."""

import argparse
import json

from bench.engine_micro.cases import CASES, run_all

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--repeat", type=int, default=5)
parser.add_argument("cases", nargs="*", help=f"a subset of: {', '.join(CASES)}")
arguments = parser.parse_args()
unknown = sorted(set(arguments.cases) - set(CASES))
if unknown:
    parser.error(f"unknown case(s): {', '.join(unknown)}")
print(json.dumps(run_all(arguments.repeat, arguments.cases or None)))
