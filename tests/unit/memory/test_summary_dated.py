"""A long chat's summary reaches the prompt with the day of its last message (or weeks-old plans of
the summary read as today's)."""

from __future__ import annotations


def test_the_summary_carries_the_day_it_was_written_up_to(services):
    chat = services.conversations.create_conversation(title="t")
    services.conversations.add_message(chat["id"], "user", "domani comincia il corso di ceramica")
    seq = services.database.query("SELECT max(seq) FROM messages")[0][0]
    day = services.database.query("SELECT created_at FROM messages WHERE seq = ?", (seq,))[0][0][:10]
    memory = services.short_term_memory
    memory._save_summary(chat["id"], "Obiettivi: organizzare il corso di ceramica.", seq)
    dated = memory.dated(chat["id"], "Obiettivi: organizzare il corso di ceramica.")
    assert dated.startswith(f"(Written from the messages up to {day}:") and dated.endswith("corso di ceramica.")
    assert memory.dated(chat["id"], "") == ""
