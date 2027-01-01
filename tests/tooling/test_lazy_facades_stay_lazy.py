"""The conftest fixture _lazy_facades_stay_lazy: a patch of a lazy name on its façade never outlives its test."""

from __future__ import annotations


def test_a_patch_on_the_package_is_made(monkeypatch):
    from engine.sandbox import core

    monkeypatch.setattr(core, "plan_for", lambda *a, **k: "fake")
    assert core.plan_for() == "fake"


def test_the_next_test_sees_the_lazy_name_again():
    from engine.sandbox import core
    from engine.sandbox.core import plan

    assert "plan_for" not in core.__dict__ and core.plan_for is plan.plan_for
