"""Help texts argparse cannot print (engine/coding/analysis/argparse_text.py), judged as argparse itself behaves."""

from __future__ import annotations

import ast
import contextlib
import io

import pytest

from engine.coding.analysis.argparse_text import argparse_problems

PROGRAM = '''import argparse


def build():
    parser = argparse.ArgumentParser(prog="tool"{parser})
    parser.add_argument("--keep", type=int, default=7{argument})
    return parser
'''

CASES = [
    ('', ''),
    (', usage="%prog --keep N"', ''),
    (', usage="%(prog)s --keep N"', ''),
    (', usage="%(program)s --keep N"', ''),
    (', description="keeps 100% of the files"', ''),                   # printed as it is
    (', description="%(prog)s keeps 100% of the files"', ''),
    (', epilog="%(prog)s: see the manual"', ''),
    ('', ', help="how many [default: %default]"'),
    ('', ', help="how many [default: %(default)s]"'),
    ('', ', help="how many [default: %(default)d, %(type)s]"'),
    ('', ', help="keep 50% of them"'),
    ('', ', help="keep 50%% of them"'),
    ('', ', help="keep 50%"'),
    ('', ', help="%(unknown)s"'),
    ('', ', help=("in two "\n                        "pieces, 5% more")'),
    ('', ', help=f"{1 + 1} pieces, 5% more"'),
]


@pytest.mark.parametrize(("parser", "argument"), CASES)
def test_what_is_reported_is_what_argparse_cannot_print(parser, argument):
    source = PROGRAM.format(parser=parser, argument=argument)
    space: dict = {}
    crashed = False
    try:                                                         # Python 3.14 refuses a bad help at add_argument already
        exec(source, space)
        with contextlib.redirect_stdout(io.StringIO()):
            space["build"]().print_help()
    except (ValueError, TypeError, KeyError):
        crashed = True
    found = argparse_problems(ast.parse(source))
    assert bool(found) == crashed, found
    assert all(line in (5, 6, 7) and "%(default)s" in problem for line, problem in found)


@pytest.mark.parametrize("code", [
    'import optparse\nparser.add_option("-k", help="[default: %default]")\n',
    'import argparse\nTEXT = "100% sure"\nprint("%d" % 3)\n',
    "import argparse\nparser.add_argument('-k', help=TEXT)\n",
    "import argparse\nparser.add_argument('-k', action=Mine, help='%(colour)s')\n",      # the action may know the name
])
def test_other_code_is_never_judged(code):
    assert argparse_problems(ast.parse(code)) == []
