"""The doctor's channel rows: the error left by a channel since switched off is information, not a warning."""

from __future__ import annotations

from types import SimpleNamespace

from engine.maintenance.doctor_capabilities import channel_checks


def _services(**status):
    row = {"name": "telegram", "label": "Telegram", "allowed": True, "paired": True, "running": False, **status}
    return SimpleNamespace(channels=SimpleNamespace(statuses=lambda: [row]))


def test_a_stale_error_of_a_channel_switched_off_is_not_a_warning():
    rows = channel_checks(_services(enabled=False, last_error="ConnectError: "))
    assert rows[0]["status"] == "info" and "ConnectError" in rows[0]["detail"]


def test_the_error_of_a_channel_in_use_is_a_warning():
    rows = channel_checks(_services(enabled=True, last_error="ConnectError: "))
    assert rows[0]["status"] == "warn" and "ConnectError" in rows[0]["detail"]
