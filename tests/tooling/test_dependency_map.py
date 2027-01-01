"""
C5: docs/DEPENDENCY_MAP.md is the map the code gives today (scripts/dev/dependency_map.py), never a hand-written one.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _module():
    spec = importlib.util.spec_from_file_location("dependency_map", ROOT / "scripts" / "dev" / "dependency_map.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_map_is_the_generated_one():
    module = _module()
    assert (ROOT / "docs" / "DEPENDENCY_MAP.md").read_text(encoding="utf-8") == module.render(), \
        f"docs/DEPENDENCY_MAP.md is stale: run {module.COMMAND}"


def test_the_map_knows_the_layers_and_every_subsystem():
    module = _module()
    rank = module.layers()
    assert rank["app"] == 0 and rank["core"] == max(rank.values()) and rank["llm"] == rank["sandbox"]
    text = module.render()
    for folder in (ROOT / "engine").iterdir():
        if folder.is_dir() and (folder / "__init__.py").exists():
            assert f"\n| {folder.name} |" in text, folder.name
