"""
Notifications (engine/assistant/scheduler/task_store.py notify): the same notice still unread from the last
COALESCE_HOURS is brought up to date instead of repeated (2026-10-24: 59 unread, most "I'm overheating" day after
day; the bell said 9+ and the list of 50 buried the rest).
"""

from __future__ import annotations


def test_a_repeated_unread_notice_is_updated_not_repeated(services):
    from engine.assistant.scheduler.task_store import TaskStore
    from engine.core.i18n import msg

    store = TaskStore(services.database)
    hot = msg("I'm overheating")                                 # an engine notice: a msg() template
    pushed = []
    store.on_notify = lambda user, title, body, conversation: pushed.append(body)
    store.notify(None, hot, "CPU at 92 °C")
    store.notify(None, hot, "CPU at 96 °C")
    unread = store.notifications(None, unread_only=True)
    assert [n["body"] for n in unread] == ["CPU at 96 °C"] and pushed == ["CPU at 92 °C"]
    store.notify(None, "Answer ready", "chat A")                 # another notice: its own row
    store.mark_notifications_read(None, None)
    store.notify(None, hot, "CPU at 97 °C")        # the old one was read: a new one
    assert [n["body"] for n in store.notifications(None, unread_only=True)] == ["CPU at 97 °C"]
    assert len(store.notifications(None)) == 3


def test_free_text_results_are_never_folded(services):
    from engine.assistant.scheduler.task_store import TaskStore

    store = TaskStore(services.database)
    store.notify(None, "Weekly report", "week 42")
    store.notify(None, "Weekly report", "week 43")              # an automation's result: new content each time
    assert sorted(n["body"] for n in store.notifications(None, unread_only=True)) == ["week 42", "week 43"]

