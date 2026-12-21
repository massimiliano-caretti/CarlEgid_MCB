"""PERF-11: the code graph's version is recomputed only when the index connection's generation changed."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from engine.coding import repo_index
from engine.coding.repo_index import pagerank
from engine.coding.repo_index.index import RepoIndex

FILES = {
    "shop/money.py": "def cents(value):\n    return round(value * 100)\n",
    "shop/cart.py": "from shop.money import cents\n\n\ndef total(items):\n    return sum(cents(i) for i in items)\n",
    "tools/lint.py": "def lint(path):\n    return []\n",
}


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture()
def index(tmp_path):
    root = tmp_path / "proj"
    _write(root, FILES)
    built = RepoIndex(root, tmp_path / "db" / "index.db")
    assert built.refresh()["complete"]
    pagerank.clear_cache()
    yield built
    built.close()
    pagerank.clear_cache()


def _counting(monkeypatch) -> list:
    calls: list = []
    real = pagerank.graph_version

    def counted(index):
        calls.append(1)
        return real(index)

    monkeypatch.setattr(pagerank, "graph_version", counted)
    return calls


def test_an_unchanged_index_reuses_its_version_without_the_aggregate_queries(index, monkeypatch):
    calls = _counting(monkeypatch)
    first = pagerank.graph_for(index)
    assert pagerank.graph_for(index) is first and pagerank.graph_for(index) is first
    assert len(calls) == 1
    assert pagerank.current_version(index) == first.version


def test_an_edit_through_the_index_changes_the_version_and_the_graph(index, monkeypatch, tmp_path):
    first = pagerank.graph_for(index)
    calls = _counting(monkeypatch)
    _write(index.root, {"tools/lint.py": "from shop.money import cents\n\n\ndef lint(path):\n    return [cents(1)]\n"})
    index.update_paths([index.root / "tools/lint.py"])
    second = pagerank.graph_for(index)
    assert calls and second is not first
    assert second.version == pagerank.graph_version(index)
    assert len(second.sources) > len(first.sources)


def test_a_write_by_another_connection_is_seen(index, monkeypatch):
    pagerank.graph_for(index)
    calls = _counting(monkeypatch)
    other = sqlite3.connect(str(index.db_path))
    try:
        other.execute("DELETE FROM refs")
        other.commit()
    finally:
        other.close()
    graph = pagerank.graph_for(index)
    assert calls == [1]
    assert graph.version == pagerank.graph_version(index)
    assert all(weight > 0 for weight in graph.weights)


def test_an_index_without_a_sqlite_connection_computes_the_version_every_time(monkeypatch):
    class Fake:
        def __init__(self):
            self.conn = None

        def query(self, sql, params=()):
            if "FROM files" in sql and "COUNT" in sql:
                return [{"n": 0, "t": 0, "s": 0}]
            if "FROM refs" in sql:
                return [{"n": 0, "m": 0}]
            if "FROM imports" in sql:
                return [{"n": 0, "m": 0, "r": 0}]
            return []

    calls = _counting(monkeypatch)
    fake = Fake()
    pagerank.current_version(fake)
    pagerank.current_version(fake)
    assert len(calls) == 2


def test_the_generation_changes_on_every_kind_of_change(index):
    start = pagerank.connection_generation(index)
    assert start == pagerank.connection_generation(index)
    with index.lock:
        index.conn.execute("UPDATE files SET indexed_at = indexed_at + 1")
    assert pagerank.connection_generation(index) != start      # an uncommitted change of this connection
    index.conn.commit()
    middle = pagerank.connection_generation(index)
    other = sqlite3.connect(str(index.db_path))
    try:
        other.execute("UPDATE files SET indexed_at = indexed_at + 1")
        other.commit()
    finally:
        other.close()
    assert pagerank.connection_generation(index) != middle     # a commit of another connection
