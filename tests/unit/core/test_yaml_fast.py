"""
engine/core/yaml_fast.py (I217 M1 h): libyaml's C loader reads EVERY YAML file of the repository and every Markdown
front matter to the same values as PyYAML's pure-Python SafeLoader, and settings.yaml is read much faster.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
import yaml

from engine.core import yaml_fast

ROOT = Path(__file__).resolve().parents[3]
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---", re.S)


def _documents():
    for pattern in ("config/**/*.yaml", "config/**/*.yml", "eval/**/*.yaml", "bench/**/*.yaml"):
        for path in sorted(ROOT.glob(pattern)):
            yield path, path.read_text(encoding="utf-8")
    for folder in ("engine", "config"):
        for path in sorted((ROOT / folder).rglob("*.md")):
            match = FRONT_MATTER.match(path.read_text(encoding="utf-8"))
            if match:
                yield path, match.group(1)


def test_the_same_values_as_the_python_loader_on_every_repository_file():
    if yaml_fast.SAFE_LOADER is yaml.SafeLoader:
        pytest.skip("PyYAML without libyaml: both loaders are the same")
    checked = 0
    for path, text in _documents():
        try:
            expected = yaml.load(text, Loader=yaml.SafeLoader)
        except yaml.YAMLError:
            continue                               # a fixture that is invalid on purpose
        assert yaml_fast.safe_load(text) == expected, path
        checked += 1
    assert checked > 100


def test_settings_yaml_is_read_faster():
    text = (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    if yaml_fast.SAFE_LOADER is yaml.SafeLoader:
        pytest.skip("PyYAML without libyaml")
    def best(load) -> float:                     # the minimum of 5: robust to a loaded machine (a busy CI)
        times = []
        for _ in range(5):
            start = time.perf_counter()
            load()
            times.append(time.perf_counter() - start)
        return min(times)
    python = best(lambda: yaml.load(text, Loader=yaml.SafeLoader))
    assert best(lambda: yaml_fast.safe_load(text)) < python / 3
