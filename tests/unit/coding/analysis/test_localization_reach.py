"""Localization, farther than one call: the code that makes the value the request speaks of (reach.py)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.coding import repo_index
from engine.coding.analysis.localization import reach
from engine.coding.analysis.localization.picks import localize
from engine.coding.analysis.localization.ranking import ProjectFacts

SHOP = {
    "shop/__init__.py": "",
    "shop/app.py": ("from shop.feed import load_rows\nfrom shop.summary import weekly_summary\n\n\n"
                    "def run(path):\n    return weekly_summary(load_rows(path))\n"),
    "shop/summary.py": ("def weekly_summary(rows):\n    out = {}\n    for row in rows:\n"
                        "        out[row[0]] = out.get(row[0], 0) + row[1]\n    return out\n"),
    "shop/feed.py": ("from shop.fields import to_quantity, to_weight\n\n\ndef load_rows(path):\n    rows = []\n"
                     "    for line in open(path):\n        name, weight, count = line.split(';')\n"
                     "        rows.append((name, to_weight(weight) * to_quantity(count)))\n    return rows\n"),
    "shop/fields.py": ("import re\n\nUNITS = {'g': 1, 'kg': 100}\n\n\ndef to_weight(text):\n"
                       "    number, unit = re.match(r'(\\d+)(\\w+)', text).groups()\n    return int(number) * UNITS[unit]\n\n\n"
                       "def to_quantity(text):\n    return int(text)\n"),
}
REQUEST = "weekly_summary is wrong: the rows whose weights are in kg count ten times too little. Find the cause and fix it."


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.fixture(params=["scan", "index"])
def located(request, tmp_path, monkeypatch):
    """localize() on a project, both without the repository index and with it."""
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "index-db"))
    roots = []

    def run(files: dict[str, str], text: str):
        root = write(tmp_path / "project", files)
        index = None
        if request.param == "index":
            roots.append(root)
            index = repo_index.ready_index(root, wait_s=60)
            assert index is not None
        return asyncio.run(localize(root, text, facts=ProjectFacts(root, index)))

    yield run
    for root in roots:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)


def place(result, symbol: str):
    return next((r for r in result.ranges if r.symbol == symbol), None)


def test_the_code_that_makes_the_wrong_value_is_found_across_the_common_caller(located):
    result = located(SHOP, REQUEST)
    found = place(result, "to_weight")
    assert found is not None and found.path == "shop/fields.py"
    assert "weekly_summary - run - load_rows - to_weight" in found.reason        # the way there, for the model
    assert place(result, "weekly_summary") is not None                           # added to the named code, not in its place
    other = place(result, "to_quantity")                                         # reached too, not about the request
    assert other is None or "about" not in other.reason                          # (the index lists it, two calls away)
    assert "shop/fields.py" in result.note()


def test_a_constant_just_above_the_function_joins_its_range_a_far_one_is_named(located):
    near = place(located(SHOP, REQUEST), "to_weight")
    assert near.start == 3                                                       # UNITS, where the fault is
    far = {**SHOP, "shop/fields.py": SHOP["shop/fields.py"].replace("\n\n\ndef to_weight", "\n" * 40 + "def to_weight")}
    moved = place(located(far, REQUEST), "to_weight")
    assert moved.start > 30 and "reads UNITS, line 3" in moved.reason


def test_the_reader_of_a_named_setting_is_a_place_not_only_its_definition(located):
    result = located({
        "svc/settings.py": "CACHE_TTL_MINUTES = 5\n",
        "svc/cache.py": "class Cache:\n    def __init__(self, seconds):\n        self.seconds = seconds\n",
        "svc/service.py": ("from svc import settings\nfrom svc.cache import Cache\n\n\nclass Service:\n"
                           "    def __init__(self):\n        self.cache = Cache(settings.CACHE_TTL_MINUTES)\n\n"
                           "    def other(self):\n        return 1\n"),
    }, "The prices expire after seconds: CACHE_TTL_MINUTES in svc/settings.py is not respected. Do not change svc/settings.py.")
    found = place(result, "Service.__init__")
    assert found is not None and "reads CACHE_TTL_MINUTES" in found.reason and "line 7" in found.reason
    assert all(r.path != "svc/settings.py" for r in result.ranges)


def test_a_small_package_with_nothing_to_tell_apart_is_read_whole(located):
    files = {"depot/__init__.py": "from depot.stock import Stock\n",
             "depot/stock.py": "class Stock:\n    def take(self, n):\n        return n\n",
             "depot/orders.py": "class Order:\n    lines = []\n"}
    text = "La giacenza è sbagliata con più richieste insieme. Trova la causa nel pacchetto depot e correggila."
    result = located(files, text)
    assert {(r.path, r.start, r.end) for r in result.ranges} == {("depot/stock.py", 1, 3), ("depot/orders.py", 1, 2)}
    big = {**files, "depot/orders.py": "class Order:\n    lines = []\n" + "# note\n" * reach.SMALL_LINES}
    assert located(big, text).ranges == []                                       # too long to be read whole


def test_recursion_and_common_names_do_not_run_away(located):
    loop = {"m/a.py": "from m.b import pong\n\n\ndef ping(n):\n    return pong(n)\n",
            "m/b.py": "from m.a import ping\n\n\ndef pong(n):\n    return ping(n)\n"}
    result = located(loop, "ping(3) never ends: the pong side is wrong, fix it.")
    assert place(result, "pong") is not None
    assert result.elapsed_s < 5


@pytest.mark.parametrize("word, form", [("dates", "date"), ("dated", "date"), ("entries", "entry"), ("parsing", "parse"),
                                        ("boxes", "box"), ("rows", "row")])
def test_simple_forms_of_a_word_meet(word, form):
    assert form in reach._forms(word)


def test_short_words_and_fillers_are_not_terms():
    terms = reach.request_terms("Fix the function parse_date: it is wrong, correggi il codice")
    assert {"parse", "date"} <= terms and not terms & {"the", "fix", "function", "it", "codice", "correggi"}
