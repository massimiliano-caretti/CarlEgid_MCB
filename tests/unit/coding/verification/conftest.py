"""Fixtures shared by the build/test adapter tests of this folder (test_build_adapters*.py)."""

from __future__ import annotations

import pytest

from engine.coding.verification import frameworks as fw


@pytest.fixture()
def only_fake_path(tmp_path, monkeypatch):
    """PATH of fake tools only, empty HOME: installed tools and ~/.gradle / ~/.m2 wrapper downloads change nothing."""
    (bin_dir := tmp_path / "fakebin").mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    fw._detection_cache.clear()
    yield bin_dir
    fw._detection_cache.clear()
