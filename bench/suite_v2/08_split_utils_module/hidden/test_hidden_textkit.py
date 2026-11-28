import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_package_layout():
    from textkit import chunked, parse_bool, slugify, truncate
    from textkit.misc import chunked as c2, parse_bool as p2
    from textkit.strings import slugify as s2, truncate as t2
    assert (slugify, truncate, parse_bool, chunked) == (s2, t2, p2, c2)


def test_utils_removed():
    assert not (ROOT / "utils.py").exists()
    with pytest.raises(ImportError):
        importlib.import_module("utils")


def test_no_old_imports():
    for path in list((ROOT / "blog").rglob("*.py")) + list((ROOT / "tests").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "import utils" not in text and "from utils" not in text, path.name
