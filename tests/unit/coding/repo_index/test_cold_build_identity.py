"""
The faster first scan of a code project (PERF-5) keeps its output: the Python extractor's single pass gives the facts
of the former generic visit in the same order (expected values recorded with the code of rel-0771), the resolution's
candidate tables give the same choices, and a first build creates the reference indexes once at the end, also when it
is interrupted.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from engine.coding.repo_index import extractors
from engine.coding.repo_index.index import RepoIndex
from engine.coding.repo_index.index_common import REF_INDEXES
from engine.coding.repo_index.index_resolve import _Candidates

SOURCE = '''"""Module doc."""
import os.path, json as j
from . import sibling
from ..pkg.mod import (a, b as c)

__all__ = ["Public", "run", "LIMIT"]
LIMIT = compute_limit(os.environ.get("X"))
HIDDEN: int = 3
X = Y = make_value()


def deco(arg):
    return wrap(arg)


@deco(build_option())
@registry.register
class Public(Base, mixins.Mixin, Generic[T], metaclass=meta_factory()):
    """Public class.

    More."""
    field: Annotated[int, check()] = default_field()

    def run(self, value=default_value(), *, other=lambda q=inner_default(): q, **kw) -> result_type(1):
        helper = [transform(x) for x in source() if keep(x)]
        pick = first() if condition() else second()
        self.save(helper)
        super().run()
        def nested(z=nested_default()):
            return deep(z)(again())
        return nested

    async def fetch(self) -> None:
        async with session() as s:
            await s.get(url())


def run(x: annotation_call() = 1):
    match x:
        case Point(x=0):
            handle_point()
    try:
        risky()
    except make_error() as exc:
        report(exc)
    return {key(): value() for key, value in pairs()}


if __name__ == "__main__":
    MAIN_FLAG = run(main_arg())
'''

SYMBOLS = [
    ("LIMIT", "const", 7, 7, "", "LIMIT = compute_limit(os.environ.get('X'))", "", True),
    ("HIDDEN", "const", 8, 8, "", "HIDDEN = 3", "", False),
    ("deco", "function", 12, 13, "", "def deco(arg)", "", False),
    ("Public", "class", 18, 35, "", "class Public(Base, mixins.Mixin, Generic[T])", "Public class.", True),
    ("run", "method", 24, 31, "Public",
     "def run(self, value=default_value(), *, other=lambda q=inner_default(): q, **kw) -> result_type(1)", "", True),
    ("nested", "function", 29, 30, "Public.run", "def nested(z=nested_default())", "", False),
    ("fetch", "method", 33, 35, "Public", "async def fetch(self) -> None", "", True),
    ("run", "function", 38, 46, "", "def run(x: annotation_call()=1)", "", True),
    ("MAIN_FLAG", "const", 50, 50, "", "MAIN_FLAG = run(main_arg())", "", False),
]
IMPORTS = [("os.path", ["os"], 2, 0), ("json", ["j"], 2, 0), ("", ["sibling"], 3, 1), ("pkg.mod", ["a", "b"], 4, 2)]
REFS = [
    ("", "compute_limit", 7, "", "call"), ("", "get", 7, "environ", "call"), ("", "make_value", 9, "", "call"),
    ("deco", "wrap", 13, "", "call"), ("", "deco", 16, "", "call"), ("", "build_option", 16, "", "call"),
    ("", "register", 17, "registry", "call"), ("Public", "Base", 18, "", "inherit"),
    ("Public", "Mixin", 18, "mixins", "inherit"), ("Public", "Generic", 18, "", "inherit"),
    ("Public", "meta_factory", 18, "", "call"), ("Public", "check", 22, "", "call"),
    ("Public", "default_field", 22, "", "call"), ("Public", "default_value", 24, "", "call"),
    ("Public", "inner_default", 24, "", "call"), ("Public.run", "transform", 25, "", "call"),
    ("Public.run", "source", 25, "", "call"), ("Public.run", "keep", 25, "", "call"),
    ("Public.run", "condition", 26, "", "call"), ("Public.run", "first", 26, "", "call"),
    ("Public.run", "second", 26, "", "call"), ("Public.run", "save", 27, "self", "call"),
    ("Public.run", "run", 28, "", "call"), ("Public.run", "super", 28, "", "call"),
    ("Public.run", "nested_default", 29, "", "call"), ("Public.run.nested", "deep", 30, "", "call"),
    ("Public.run.nested", "again", 30, "", "call"), ("Public.run", "result_type", 24, "", "call"),
    ("Public.fetch", "session", 34, "", "call"), ("Public.fetch", "get", 35, "s", "call"),
    ("Public.fetch", "url", 35, "", "call"), ("run", "annotation_call", 38, "", "call"),
    ("run", "handle_point", 41, "", "call"), ("run", "risky", 43, "", "call"), ("run", "make_error", 44, "", "call"),
    ("run", "report", 45, "", "call"), ("run", "key", 46, "", "call"), ("run", "value", 46, "", "call"),
    ("run", "pairs", 46, "", "call"), ("", "run", 50, "", "call"), ("", "main_arg", 50, "", "call"),
]


def test_python_single_pass_keeps_the_facts_and_their_order():
    facts = extractors.extract("tricky.py", SOURCE)
    assert facts.source == "ast" and not facts.error
    assert [(s.name, s.kind, s.line, s.end_line, s.container, s.signature, s.doc, s.exported)
            for s in facts.symbols] == SYMBOLS
    assert [(i.module, i.names, i.line, i.level) for i in facts.imports] == IMPORTS
    assert [(r.caller, r.callee, r.line, r.qualifier, r.kind) for r in facts.refs] == REFS


def test_python_reference_cap_keeps_the_first_ones():
    body = "".join(f"    call_{n}()\n" for n in range(extractors.MAX_REFS_PER_FILE + 10))
    facts = extractors.extract("big.py", f"class K(Base):\n    pass\n\n\ndef f():\n{body}")
    assert len(facts.refs) == extractors.MAX_REFS_PER_FILE
    assert facts.refs[0].kind == "inherit" and facts.refs[-1].callee == f"call_{extractors.MAX_REFS_PER_FILE - 2}"


def test_candidate_tables_count_like_the_filters():
    files = {1: ("a.py", "python", 0), 2: ("b.py", "python", 0), 3: ("tests/test_b.py", "python", 1)}
    options = [(10, 1, "", "function"), (11, 2, "Shop.Cart", "method"), (12, 2, "", "class"), (13, 3, "", "function")]
    table = _Candidates(options, files)
    assert table.by_file[2] == [options[1], options[2]] and table.by_class == {"Cart": [options[1]]}
    assert table.code == options[:3] and table.callable_code == options[:2]
    assert table.one_in({1}) == 10 and table.one_in({1, 3}) is None and table.one_in({2}) is None
    assert table.one_in({4, 5, 6, 7, 8}) is None and table.one_in({3, 4, 5, 6, 7}) == 13      # both branches
    assert table.one_in(set()) is None


def _ref_indexes(db: Path) -> list[str]:
    with sqlite3.connect(db) as conn:
        return sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' "
                                                 "AND name LIKE 'refs_%'"))


def _project(root: Path) -> Path:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg/util.py").write_text("def helper(x):\n    return x\n", encoding="utf-8")
    (root / "pkg/main.py").write_text("from pkg.util import helper\n\n\ndef main():\n    return helper(1)\n",
                                      encoding="utf-8")
    return root


def test_first_build_creates_the_reference_indexes_at_the_end(tmp_path):
    index = RepoIndex(_project(tmp_path / "p"), tmp_path / "db" / "i.db", git_commits=0)
    try:
        index.refresh()
        assert index.stats()["resolved_refs"] == 1
    finally:
        index.close()
    assert _ref_indexes(tmp_path / "db" / "i.db") == sorted(REF_INDEXES)


def test_an_interrupted_first_build_puts_the_reference_indexes_back(tmp_path, monkeypatch):
    index = RepoIndex(_project(tmp_path / "p"), tmp_path / "db" / "i.db", git_commits=0)

    def broken(*args, **kwargs):
        assert _ref_indexes(tmp_path / "db" / "i.db") == []          # dropped while the first build writes
        raise KeyboardInterrupt

    monkeypatch.setattr(RepoIndex, "_resolve", broken)
    try:
        with pytest.raises(KeyboardInterrupt):
            index.refresh()
    finally:
        index.close()
    assert _ref_indexes(tmp_path / "db" / "i.db") == sorted(REF_INDEXES)
