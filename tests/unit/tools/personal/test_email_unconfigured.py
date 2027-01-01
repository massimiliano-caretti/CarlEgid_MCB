"""
Every email path refuses an account without its password BEFORE contacting the mail server (the send path was the
first one fixed, AR-24: a test reached smtp.gmail.com): reading the inbox (read_email), the scheduler's email
trigger, the email channel's connection test / polling / marking as read, and the knowledge mailbox sync. Fakes
record any IMAP / SMTP connection; the suite's network guard (tests/support/network_guard.py) is the backstop.
"""

from __future__ import annotations

import imaplib
import smtplib

import pytest

from engine.core.settings.integrations import EmailSettings

VARIABLE = "CARLEGID_TEST_UNSET_MAIL_PASSWORD"
NOT_CONFIGURED = f"Email not configured: set the environment variable {VARIABLE}"


@pytest.fixture
def connections(monkeypatch):
    """The IMAP / SMTP connections attempted (none expected)."""
    opened: list[str] = []

    def fake(kind):
        def open_(*args, **kwargs):
            opened.append(kind)
            raise AssertionError(f"{kind} connection attempted without a password")
        return open_

    monkeypatch.delenv(VARIABLE, raising=False)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", fake("IMAP"))
    monkeypatch.setattr(smtplib, "SMTP_SSL", fake("SMTP"))
    return opened


def _settings() -> EmailSettings:
    return EmailSettings(address="me@example.com", username="me@example.com", password_env_var=VARIABLE)


def test_send_and_read_refuse_before_connecting(connections):
    from engine.tools.personal.email import read_inbox_sync, send_email_sync

    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        send_email_sync(_settings(), ["a@example.com"], "s", "b", [])
    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        read_inbox_sync(_settings(), 5, "")
    assert connections == []


def test_the_email_trigger_refuses_before_connecting(connections):
    from engine.assistant.scheduler.event_triggers import _check_email_sync

    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        _check_email_sync(_settings(), {"from": "boss@example.com"}, {})
    assert connections == []


def test_the_email_channel_refuses_before_connecting(connections):
    from engine.integrations.channels.common import ChannelApiError
    from engine.integrations.channels.email_channel import EmailTransport

    transport = EmailTransport(_settings())
    for call in (transport.check_sync, lambda: transport.fetch_sync(5, "1", lambda message: True),
                 lambda: transport.mark_seen_sync([1]),
                 lambda: transport.send_sync("a@example.com", "s", "b", [], {}, {})):
        with pytest.raises(ChannelApiError, match=NOT_CONFIGURED):
            call()
    assert connections == []


def test_the_mailbox_sync_refuses_before_connecting(connections):
    from engine.knowledge.mail_source import MailSourceError, MailSyncer

    syncer = MailSyncer(type("S", (), {"email": _settings()})())
    with pytest.raises(MailSourceError, match=f"Email password missing: set the environment variable {VARIABLE}"):
        syncer.folders()
    assert connections == []
