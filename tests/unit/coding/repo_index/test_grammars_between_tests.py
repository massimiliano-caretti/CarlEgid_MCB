"""The grammars a test found in a made-up home are not the ones of the test after it (tests/conftest.py)."""

from __future__ import annotations

import pytest

from engine.coding.analysis import tree_sitter_grammars


@pytest.fixture(scope="module")
def found_in_the_real_home():
    tree_sitter_grammars.reset()
    found = dict(tree_sitter_grammars.providers())
    tree_sitter_grammars.reset()
    return found


def test_a_made_up_home_changes_what_is_found(found_in_the_real_home, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert len(tree_sitter_grammars.providers()) <= len(found_in_the_real_home)


def test_the_next_test_finds_the_real_ones(found_in_the_real_home):
    assert tree_sitter_grammars.providers() == found_in_the_real_home
