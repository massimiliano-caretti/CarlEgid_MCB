"""
agent.test_evidence, version 2 (general inputs): arguments for ordinary code, read from the code itself.

  - an object of the project's own class (dataclass fields, constructor signature) and a datetime on both sides of a
    duration the code compares
  - a text the function splits and converts with int(): a sample in that format
  - a parameter that names a module collection (`column` <- DEFAULT_COLUMNS) or is looked up in one
    (`this.columns.indexOf(to)`) gets its members
  - the same call made again and again on one object until it is refused (a work-in-progress limit)
  - keyword-only constructor parameters are passed by keyword; a validator a constructor calls makes it worth calling
  - a type alias (`Point = tuple[float, float]`) is read as the tuple
  - a monorepo package is imported from its own folder, its sibling packages too
  - a relative JavaScript import without its extension still finds the class
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest

from engine.coding.assist.probes.runner.execution import local_executor
from engine.coding.assist.test_evidence.api import read_module
from engine.coding.assist.test_evidence.card import table_note
from engine.coding.assist.test_evidence.observe import observe
from engine.coding.assist.test_evidence.plan import module_plan


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def _plan(root: Path, rel: str) -> dict:
    return module_plan(read_module(root, rel), root)


def _note(root: Path, files: list[str]) -> str:
    work = root.parent / "work"
    work.mkdir(exist_ok=True)
    table = asyncio.run(observe(root, files, local_executor, work, python=sys.executable))
    return table_note(table)


def _target(plan: dict, key: str) -> dict:
    return next(t for t in plan["targets"] if (t.get("key") or t["name"]) == key)


PARKING = '''
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

GRACE = timedelta(minutes=15)


@dataclass
class Tariff:
    hourly: Decimal
    daily_cap: Decimal = Decimal("20")


def fee(tariff: Tariff, entered: datetime, left: datetime) -> Decimal:
    if left < entered:
        raise ValueError("left before entering")
    stay = left - entered
    if stay <= GRACE:
        return Decimal("0")
    hours = -(-stay // timedelta(hours=1))
    return min(tariff.hourly * hours, tariff.daily_cap)
'''


def test_an_object_of_the_projects_class_and_dates_around_the_grace(tmp_path):
    root = tmp_path / "repo"
    _write(root, {"parking/__init__.py": "", "parking/fees.py": PARKING})
    target = _target(_plan(root, "parking/fees.py"), "fee")
    first = target["cases"][0]
    assert first[0]["$"] == "new" and first[0]["cls"] == "Tariff"
    lefts = {c[2]["v"] for c in target["cases"] if isinstance(c[2], dict) and c[2].get("$") == "dt"}
    assert {"2026-03-02T10:14:00", "2026-03-02T10:15:00", "2026-03-02T10:16:00"} <= lefts
    note = _note(root, ["parking/fees.py"])
    assert "Tariff(" in note and "datetime(2026, 3, 2, 10, 15)" in note
    assert "raises ValueError('left before entering')" in note


def test_a_text_split_and_converted_gets_samples_in_its_format(tmp_path):
    root = tmp_path / "repo"
    _write(root, {"scores.py": '''
def parse_score(line: str) -> tuple[int, int]:
    home, away = line.split("-")
    return int(home), int(away)
'''})
    target = _target(_plan(root, "scores.py"), "parse_score")
    texts = [c[0] for c in target["cases"] if isinstance(c[0], str)]
    assert any("-" in t and any(ch.isdigit() for ch in t) for t in texts)
    assert any("-" not in t for t in texts)                         # a line in the wrong format too


BOARD = '''
const DEFAULT_COLUMNS = ['todo', 'doing', 'done'];
const LIMITS = { doing: 2 };

class Board {
  constructor({ columns = DEFAULT_COLUMNS } = {}) {
    this.columns = [...columns];
    this.cards = new Map(columns.map((c) => [c, []]));
  }
  add(title, column = this.columns[0]) {
    const list = this.cards.get(column);
    if (!list) throw new Error(`unknown column: ${column}`);
    if (LIMITS[column] !== undefined && list.length >= LIMITS[column]) throw new Error(`limit reached in ${column}`);
    list.push(title);
    return list.length;
  }
  move(title, to) {
    if (this.columns.indexOf(to) === -1) throw new Error(`unknown column: ${to}`);
    return to;
  }
}

module.exports = { Board };
'''


def test_collection_members_as_choices_and_a_call_repeated_until_refused(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    root = tmp_path / "repo"
    _write(root, {"lib/board.js": BOARD})
    target = _target(_plan(root, "lib/board.js"), "Board")
    methods = {m["name"]: m for m in target["methods"]}
    assert {"todo", "doing", "done"} <= {c[1] for c in methods["add"]["cases"]}
    assert {"todo", "doing", "done"} <= {c[1] for c in methods["move"]["cases"]}       # this.columns.indexOf(to)
    note = _note(root, ["lib/board.js"])
    assert 'P2 = new Board(); add("abc", "doing")' in note                 # prepared with one card in "doing"
    assert 'P2.add("abc", "doing") called 2 times on that one object: 2; throws Error: limit reached in doing' in note


def test_keyword_only_parameters_and_a_validator_called_by_the_constructor(tmp_path):
    root = tmp_path / "repo"
    _write(root, {"shapes.py": '''
def _positive(name, value):
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


class Box:
    def __init__(self, *, width_cm, height_cm):
        self.width_cm = _positive("width", width_cm)
        self.height_cm = _positive("height", height_cm)

    def area(self):
        return self.width_cm * self.height_cm


class Circle:
    def __init__(self, radius):
        self.radius = _positive("radius", radius)
'''})
    plan = _plan(root, "shapes.py")
    assert _target(plan, "Box()")["kw"] == ["width_cm", "height_cm"]
    radii = {c[0] for c in _target(plan, "Circle()")["cases"]}
    assert {0, 1} <= radii
    note = _note(root, ["shapes.py"])
    assert "Box(width_cm=1, height_cm=0) raises ValueError('height must be positive')" in note
    assert "Circle(0) raises ValueError('radius must be positive')" in note


def test_a_type_alias_of_a_tuple(tmp_path):
    root = tmp_path / "repo"
    _write(root, {"geo.py": '''
Point = tuple[float, float]


def midpoint(a: Point, b: Point) -> Point:
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
'''})
    cases = _target(_plan(root, "geo.py"), "midpoint")["cases"]
    assert all(arg["$"] == "tuple" and len(arg["v"]) == 2 for case in cases for arg in case)
    assert len(cases) > 3


def test_a_monorepo_package_and_its_sibling(tmp_path):
    root = tmp_path / "repo"
    _write(root, {"packages/geo_core/geo_core/__init__.py": "",
                  "packages/geo_core/geo_core/units.py": "def km(metres: float) -> float:\n    return metres / 1000\n",
                  "packages/routes/routes/__init__.py": "",
                  "packages/routes/routes/legs.py": "from geo_core.units import km\n\n\n"
                                                    "def leg_km(metres: float) -> float:\n    return round(km(metres), 1)\n"})
    plan = _plan(root, "packages/routes/routes/legs.py")
    assert plan["module"] == "routes.legs"
    assert plan["bases"] == ["packages/routes", "packages/geo_core"]
    assert "leg_km(1.0) -> 0.0" in _note(root, ["packages/routes/routes/legs.py"])


def test_a_javascript_import_without_its_extension(tmp_path):
    root = tmp_path / "repo"
    _write(root, {"src/money.js": "export class Money {\n  constructor(cents) { this.cents = cents; }\n}\n",
                  "src/cart.js": "import { Money } from './money';\n\n"
                                 "export function total(money, count) {\n  return money.cents * count;\n}\n"})
    first = _target(_plan(root, "src/cart.js"), "total")["cases"][0]
    assert first[0]["$"] == "new" and first[0]["cls"] == "Money" and first[0]["path"] == "src/money.js"
