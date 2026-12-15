"""
A project hook set allowed or denied for one chat stays so after an engine restart (2026-11-14, a known limitation:
"per-chat approvals reset on engine restart"): the decision is in the database (project_hook_chat_decisions), per chat
and per exact set of commands; another chat, or a changed command, is asked again; decisions older than
CHAT_DECISION_DAYS are forgotten.
"""

from __future__ import annotations

import time
from pathlib import Path

from engine.coding.workspace import hook_approvals, project_hooks
from engine.coding.workspace.project_hooks import HookApprovals


def test_a_chat_s_decision_survives_a_new_store(services):
    root = Path("/projects/demo")
    first = HookApprovals(services.database)
    first.approve_for_chat("chat-1", "sig-a")
    first.deny_for_chat("chat-1", "sig-b")
    restarted = HookApprovals(services.database)                       # the engine started again
    assert restarted.is_approved(root, "sig-a", "chat-1")
    assert restarted.is_denied("chat-1", "sig-b") and not restarted.is_approved(root, "sig-b", "chat-1")
    assert not restarted.is_approved(root, "sig-a", "chat-2")           # another chat asks again
    assert not restarted.is_approved(root, "sig-changed", "chat-1")     # a changed command asks again


def test_a_later_decision_replaces_the_earlier_one(services):
    store = HookApprovals(services.database)
    store.deny_for_chat("chat-1", "sig")
    store.approve_for_chat("chat-1", "sig")
    assert not store.is_denied("chat-1", "sig") and store.is_approved(Path("/p"), "sig", "chat-1")


def test_old_decisions_are_forgotten(services, monkeypatch):
    HookApprovals(services.database).approve_for_chat("chat-old", "sig")
    later = time.time() + (project_hooks.CHAT_DECISION_DAYS + 1) * 86400
    monkeypatch.setattr(hook_approvals.time, "time", lambda: later)
    assert not HookApprovals(services.database).is_approved(Path("/p"), "sig", "chat-old")
