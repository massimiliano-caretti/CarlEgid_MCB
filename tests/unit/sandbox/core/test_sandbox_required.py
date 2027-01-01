"""
SR26-21: agent.sandbox_required. When this computer cannot isolate agent code (no working bubblewrap, no container),
a run is refused with the reason instead of running with resource limits only; off (the default) keeps the old
behaviour, and an approved host call or the "off" profile are the user's explicit choices, never refused.
"""

from __future__ import annotations

import subprocess

import pytest

from engine.sandbox import core as sandbox
from engine.sandbox.core.plan import REQUIRED_REFUSAL, plan_for
from engine.tools.framework.base import ToolContext


def _context(services, tmp_path):
    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=tmp_path)


@pytest.fixture
def unisolated(monkeypatch):
    """Every backend faked unavailable: bubblewrap, the container fallback and the container backend."""
    monkeypatch.setattr(sandbox.mounts, "sandbox_prefix", lambda *args, **kwargs: [])


@pytest.mark.parametrize("backend", ["bubblewrap", "container", "auto"])
def test_required_isolation_refuses_a_run_that_cannot_be_isolated(services, tmp_path, unisolated, backend):
    services.settings.agent.sandbox, services.settings.agent.sandbox_backend = "task", backend
    services.settings.agent.sandbox_required = True
    plan = plan_for(_context(services, tmp_path), purpose="tests")
    assert plan.refusal.startswith(REQUIRED_REFUSAL) and "Nothing ran" in plan.refusal
    assert not plan.isolated and plan.mechanisms == ["refused"]
    run = subprocess.run([*plan.prefix, "sh", "-c", "touch should_not_exist"], cwd=tmp_path, capture_output=True,
                         text=True)
    assert run.returncode == 126 and not (tmp_path / "should_not_exist").exists()       # fails closed


def test_off_by_default_keeps_limits_only(services, tmp_path, unisolated):
    services.settings.agent.sandbox = "task"
    assert services.settings.agent.sandbox_required is False
    plan = plan_for(_context(services, tmp_path), purpose="tests")
    assert not plan.refusal and not plan.isolated


def test_the_users_explicit_choices_are_not_refused(services, tmp_path, unisolated):
    services.settings.agent.sandbox_required = True
    services.settings.agent.sandbox = "off"
    assert not plan_for(_context(services, tmp_path), purpose="tests").refusal         # sandbox off: his choice
    services.settings.agent.sandbox = "task"
    assert not plan_for(_context(services, tmp_path), purpose="tests", isolate=False).refusal    # approved host call


def test_an_isolated_run_is_unaffected(services, tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.mounts, "sandbox_prefix", lambda *args, **kwargs: ["/usr/bin/bwrap", "--die-with-parent"])
    services.settings.agent.sandbox, services.settings.agent.sandbox_required = "task", True
    plan = plan_for(_context(services, tmp_path), purpose="tests")
    assert not plan.refusal and plan.isolated
