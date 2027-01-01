"""
D7: a reminder asked from a chat channel (Telegram, Discord, ...). schedule_reminder is approved without asking ONLY
when the channel is paired with the owner (the guest without an account, or an admin account) and the request carries
no warning; every other permission request of a channel turn is refused as before, and a channel paired with a
non-admin account still refuses the reminder too.
"""

from __future__ import annotations

import asyncio

from engine.integrations.channels.base import ChannelState
from tests.unit.integrations.channels.test_channels import FakeDiscord, FakeRunner, _discord

REMINDER = {"type": "permission_request", "request_id": "r1", "tool": "schedule_reminder", "arguments": {},
            "summary": "Reminder", "warning": ""}
OTHER = {"type": "permission_request", "request_id": "r2", "tool": "web_search", "arguments": {}, "summary": "x",
         "warning": ""}


def _turn(services, events, owner_user_id):
    runner = FakeRunner(events + [{"type": "message_start"}, {"type": "token", "text": "Done."}])
    channel, _ = _discord(services, FakeDiscord(), runner, [])
    decisions = []
    services.permissions.resolve = lambda request_id, decision, *args, **kwargs: decisions.append((request_id, decision))
    state = ChannelState(owner_user_id=owner_user_id)
    answer = asyncio.run(channel.run_turn("c1", "remind me at 8", [], state))
    return answer, decisions


def test_owner_channel_reminder_is_approved_without_asking(services):
    answer, decisions = _turn(services, [REMINDER], None)                     # paired by the guest (the owner)
    assert decisions == [("r1", "allow_once")]
    assert "approve" not in answer
    admin = services.users.register("boss", "password123-test-passphrase", role="admin")
    _, decisions = _turn(services, [dict(REMINDER, request_id="r3")], admin["id"])
    assert decisions == [("r3", "allow_once")]


def test_other_tools_stay_refused_in_owner_channels(services):
    answer, decisions = _turn(services, [REMINDER, OTHER], None)
    assert decisions == [("r1", "allow_once"), ("r2", "deny")]
    assert "open CarlEgid to approve" in answer


def test_reminder_with_a_warning_is_refused(services):
    _, decisions = _turn(services, [dict(REMINDER, warning="Requested after reading a web page")], None)
    assert decisions == [("r1", "deny")]


def test_channel_paired_with_a_non_owner_account_refuses_the_reminder(services):
    user = services.users.register("mario", "password123-test-passphrase")                      # role "user", not admin
    answer, decisions = _turn(services, [REMINDER], user["id"])
    assert decisions == [("r1", "deny")]
    assert "open CarlEgid to approve" in answer
