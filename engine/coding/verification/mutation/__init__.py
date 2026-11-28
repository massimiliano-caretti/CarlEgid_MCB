"""
Change-focused mutation testing: do the tests notice when the code changed in the turn is subtly wrong?

Only the lines changed in the turn are mutated (level "thorough" at the end of the turn, or the mutation_test tool):
  Python (ast)       flip a comparison (< <=, == !=, is / is not, in / not in), and <-> or, + <-> -,
                     off-by-one on an integer constant, True <-> False, return value -> None / 0 / "" / empty,
                     remove a statement (call / assignment -> pass), negate an if condition, drop a `not`
  JS / TS (tokens)   === <-> !==, == <-> !=, < <-> <=, > <-> >= (spaced comparisons only: no generics / JSX),
                     && <-> ||, true <-> false, off-by-one on integers, `return x;` -> `return null;`
                     (strings, template literals, comments and regex literals are never touched)
Every mutant runs the tests related to the changed files (impact selection) in ONE isolated copy of the project
(redgreen.build_original_copy, the copy machinery of the red/green proof): the mutated file is written in the
copy, the tests run, the file is put back. The real project files are never touched. Bounded by a number of
mutants and a time budget; the related tests must pass on the unmutated copy first.

    tester = MutationTester(root, framework, executor=..., work_dir=Path(...))
    report = await tester.run({"src/calc.py": "original text"}, max_mutants=20, budget_s=180)
    report.score            # killed / (killed + survived), None when nothing ran (mutants in "error" excluded); a
                            # mutant whose tests time out counts as killed (the change broke something), and the
                            # timeouts are shown apart (report.timeouts: the card and the text for the model)
    report.status           # passed | findings | timeout | not_run (check_status.py); no verdict is never a pass
    report.survivors        # [Mutant]: file, line, description ("`a < b` -> `a <= b`")
    report.finding()        # surviving_mutant Finding (never blocking) or None
    report.to_dict()        # card data ("mutation" of the verification card)
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, py_sites, js_sites, tester. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import ast
import asyncio
import copy
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.verification.coverage import changed_lines
from engine.coding.verification.impact import is_test_file

from engine.coding.verification.mutation.common import (
    BINOP_SWAP,
    COMPARE_SWAP,
    DEFAULT_BUDGET_S,
    DEFAULT_MAX_MUTANTS,
    ERROR,
    Executor,
    JS_OPERATORS,
    JS_RETURN,
    JS_SUFFIXES,
    KILLED,
    MIN_RUN_S,
    Mutant,
    MutationReport,
    NO_MUTATE,
    PENDING,
    PY_SUFFIXES,
    REGEX_KEYWORDS,
    REGEX_PRECEDERS,
    SURVIVED,
    TIMEOUT,
    __all__,
    logger,
)
from engine.coding.verification.mutation.py_sites import (
    _apply,
    _docstring_ids,
    _empty_like,
    _segment,
    _segment_unparsed,
    _short,
    _sites,
    python_mutants,
)
from engine.coding.verification.mutation.js_sites import (
    js_code_spans,
    js_mutants,
)
from engine.coding.verification.mutation.tester import (
    MutationTester,
    mutants_for,
)
