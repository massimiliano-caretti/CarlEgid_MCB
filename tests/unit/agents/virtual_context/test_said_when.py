"""
The open promises of the situation note say when they were said and whether the day they named is past
(engine/agents/virtual_context/said_when.py). Live 2026-11-17: "Stasera presto potrai vedere i risultati ufficiali",
said at 00:07, was quoted undated all Tuesday; at 13:44 MainProfile wished him a good evening of work, at 17:38 she said the
results would come out "presto lunedì".
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.agents.virtual_context import said_when, situation


def _utc(local: datetime) -> str:
    """A stored (UTC) timestamp of a LOCAL time (the machine's zone, as the engine reads it back)."""
    return local.astimezone().astimezone(timezone.utc).isoformat()


TUESDAY_0007 = datetime(2026, 11, 17, 0, 7)
TUESDAY_1738 = datetime(2026, 11, 17, 17, 38)
PROMISE = "Te lo ricordo io stasera: i risultati ufficiali del Totocalcio del 13 novembre."
LIVE = ("😊 Stasera presto potrai vedere i risultati ufficiali del Totocalcio del 13 novembre e scopri chi ha segnato "
        "e quanti gol ci sono stati nelle partite che abbiamo controllato.")


def _chat(promise_at: datetime, latest_at: datetime) -> list[dict]:
    return [{"role": "user", "content": "Come va la schedina?", "created_at": _utc(promise_at)},
            {"role": "assistant", "content": PROMISE, "created_at": _utc(promise_at + timedelta(seconds=20))},
            {"role": "user", "content": "ciao MainProfile, sono rientrato", "created_at": _utc(latest_at)}]


def test_an_old_promise_says_when_it_was_said_and_that_its_evening_is_past():
    block = situation.turn_block(_chat(TUESDAY_0007, TUESDAY_1738))
    assert "Te lo ricordo io stasera" in block
    assert "(said Tue 17/11 00:07; the day it named, Mon 16/11, is past)" in block


def test_a_recent_promise_is_the_present_and_carries_no_date():
    block = situation.turn_block(_chat(TUESDAY_1738 - timedelta(minutes=30), TUESDAY_1738))
    assert "Te lo ricordo io stasera" in block and "(said " not in block


def test_a_day_still_to_come_is_not_called_past():
    said = datetime(2026, 11, 16, 10, 0)                      # Monday morning: "domani" is Tuesday, today
    assert said_when.said_words("Te lo ricordo domani.", _utc(said), _utc(TUESDAY_1738)) == " (said Mon 16/11 10:00)"
    assert said_when.named_days("Ci vediamo lunedì.", datetime(2026, 11, 13, 21, 0)) == \
        [datetime(2026, 11, 16).date()]                        # said on Friday: the next Monday
    assert said_when.said_words("Ci vediamo lunedì.", _utc(datetime(2026, 11, 13, 21, 0)), _utc(TUESDAY_1738)) == \
        " (said Fri 13/11 21:00; the day it named, Mon 16/11, is past)"


def test_written_dates_and_missing_times_are_left_alone():
    assert said_when.named_days("i risultati del 13 novembre", datetime(2026, 11, 16, 12, 0)) == []
    assert said_when.said_words(PROMISE, "", _utc(TUESDAY_1738)) == ""
    assert said_when.said_words(PROMISE, _utc(TUESDAY_0007), "") == ""


def test_who_scored_is_never_her_promise():
    # the live sentence was kept as her open promise for two days: "segnato" (her "noted") in "chi ha segnato"
    messages = [{"role": "user", "content": "Come va la schedina?"}, {"role": "assistant", "content": LIVE}]
    assert situation.build(messages).open(("promise",)) == []
    assert situation.build([messages[0], {"role": "assistant", "content": "Segnato! Te lo ricordo domani."}]).open(
        ("promise",))
