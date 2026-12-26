"""
The Presence engine (engine/domains/everyday/presence), everything local and without a model:

  - pragmatics: self-corrections with the corrected request computed, unfinished sentences, references resolved from
    today's topics (else a question), implied requests offered (never acted on), irony, topic changes, hesitation;
    plain requests and near misses find nothing;
  - reflection: know / assume / ask and the certainty words; stated preferences learned, explicit ones skipped;
  - the diary: entries with people / promises / topics, recall by part of the day and words, Markdown, nothing lost;
  - the "here and now": local calendar, reminders, today's talk, extra providers, a failing provider skipped; .ics
    (recurring too) and .vcf read through the existing readers;
  - proactive messages: only events about to start without their own reminder, once, in a pause, rate-limited;
  - consolidation: stated preferences become PENDING proposals (no memory without the OK), no duplicates;
  - tone: text cues opt-in style only; voice cues only against the user's own baseline;
  - the dialogue test set: scores computed exactly on a small set, and the built-in set keeps its measured level.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.domains.everyday.presence import dialogues, pragmatics, reflection, tone
from engine.domains.everyday.presence.diary import DiaryStore, part_named, people_in, promises_in, to_markdown


# --------------------------------------------------------------------------- #
# Pragmatics
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, corrected", [
    ("metti la sveglia alle 7, no aspetta, alle 8", "metti la sveglia alle 8"),
    ("call Marco, I mean Luca", "call Luca"),
    ("chiama Marco, anzi Luca", "chiama Luca"),
    ("set a timer for 10 minutes, no wait, 15 minutes", "set a timer for 15 minutes"),
    ("prenota per giovedì, volevo dire venerdì", "prenota per venerdì"),
])
def test_self_corrections_are_applied(text, corrected):
    analysis = pragmatics.analyse(text)
    assert analysis.kinds() == ["self_correction"] and analysis.corrected_text == corrected
    assert not analysis.ask and corrected in analysis.cues[0].hint


def test_unfinished_reference_irony_topic_hesitation():
    unfinished = pragmatics.analyse("volevo chiederti se domani e")
    assert unfinished.kinds() == ["unfinished"] and unfinished.ask and unfinished.questions
    reference = pragmatics.analyse("riprendi quello di prima")
    assert reference.kinds() == ["reference"] and reference.ask
    resolved = pragmatics.analyse("riprendi quello di prima", ["Marco", "dentista"])
    assert not resolved.ask and resolved.cues[0].data["candidates"] == ["Marco", "dentista"]
    irony = pragmatics.analyse("oh great, another meeting")
    assert irony.kinds() == ["irony"] and irony.ask and irony.cues[0].confidence < 0.5
    assert pragmatics.analyse("by the way, what's the weather?").kinds() == ["topic_change"]
    assert pragmatics.analyse("boh, non saprei cosa cucinare").kinds() == ["hesitation"]


@pytest.mark.parametrize("text, need, domain", [
    ("fa freddo qui", "cold", "climate"), ("it is dark in here", "dark", "light"), ("I'm starving", "hungry", ""),
    ("che caldo oggi", "hot", "climate"), ("c'è troppo rumore", "noise", "media_player"),
])
def test_implied_requests_are_offers_never_actions(text, need, domain):
    cue = pragmatics.analyse(text).cues[0]
    assert cue.kind == "implied_request" and cue.data["need"] == need and cue.data["domain"] == domain
    assert "offer to" in cue.hint and "do not act by yourself" in cue.hint
    if domain:
        assert "never switch it without the user's OK" in cue.hint


@pytest.mark.parametrize("text", [
    "che ore sono?", "scrivi una funzione python che ordina una lista", "the cold war ended in 1991",
    "how hot is the sun's core?", "accendi la luce del soggiorno", "thanks, that was helpful.",
    "ricordami di comprare il latte", "the dark mode of the editor",
])
def test_plain_requests_have_no_cues(text):
    analysis = pragmatics.analyse(text)
    assert analysis.cues == [] and not analysis.ask and pragmatics.note_lines(analysis) == []


# --------------------------------------------------------------------------- #
# Reflection
# --------------------------------------------------------------------------- #

def test_pre_answer_check_words():
    sure = reflection.pre_answer(pragmatics.analyse("che ore sono?"), ["It is 10:15"])
    assert sure.certainty == "sure" and sure.know == ["It is 10:15"] and "I'm sure" in sure.wording
    think = reflection.pre_answer(pragmatics.analyse("chiama Marco, anzi Luca"))
    assert think.certainty == "think" and think.assume and '"I think"' in think.wording
    ask = reflection.pre_answer(pragmatics.analyse("riprendi quello di prima"))
    assert ask.certainty == "ask" and ask.ask


def test_after_turn_learns_stated_preferences_only():
    assert reflection.after_turn("non mi piace il caffè amaro") == [
        {"kind": "dislike", "text": "The user does not like il caffè amaro", "span": "non mi piace il caffè amaro",
         "inferred": True}]
    assert reflection.after_turn("I prefer short answers")[0]["text"] == "The user prefers short answers"
    assert reflection.after_turn("call me Max")[0]["text"] == "The user wants to be called Max"
    assert reflection.after_turn("remember that I prefer tea") == []          # the correction learner saves it
    assert reflection.after_turn("I prefer this function to be async") == []  # about code, not the user
    assert reflection.after_turn("what's the weather?") == []


# --------------------------------------------------------------------------- #
# Diary
# --------------------------------------------------------------------------- #

def test_diary_records_and_recalls(tmp_path):
    store = DiaryStore(tmp_path / "diary")
    morning = datetime(2026, 10, 10, 8, 30).astimezone()
    evening = datetime(2026, 10, 10, 19, 0).astimezone()
    store.add(None, morning, "c1", "Stamattina ho sentito Marco per la cena. Devo chiamare il dentista.",
              "Va bene, ti ricorderò di chiamare il dentista alle 15.", contacts=["Anna Rossi"])
    store.add(None, evening, "c2", "Ho visto Anna Rossi al mercato", "Che bello!",
              contacts=["Anna Rossi"], learned=[{"kind": "preference", "text": "The user likes jazz", "span": "x"}])
    day = "2026-10-10"
    assert len(store.entries(None, day)) == 2 and store.days(None) == [day]
    morning_talk = store.recall(None, day, "morning")
    assert len(morning_talk.entries) == 1 and "Marco" in morning_talk.entries[0]["people"]
    assert store.recall(None, day, query="anna").entries[0]["conversation_id"] == "c2"
    assert store.recall(None, day, "afternoon").entries == []
    promises = store.promises(None, day)
    assert {p["who"] for p in promises} == {"assistant", "user"}
    assert any("ti ricorderò" in p["text"] for p in promises)
    summary = store.summary(None, day)
    assert summary["exchanges"] == 2 and {"Marco", "Anna Rossi"} <= set(summary["people"])
    assert store.read(None, day)["consolidated"] is False
    assert store.recent_topics(None, day)[0] == "Anna Rossi"
    markdown = to_markdown(store.read(None, day))
    assert markdown.startswith("# Diary of 2026-10-10") and "## 08:30" in markdown and "Promise (assistant)" in markdown
    assert store.entries("lan-user", day) == []                                 # per user


def test_diary_rules():
    assert part_named("cosa ti ho detto stamattina?") == "morning"
    assert part_named("what did I tell you this afternoon") == "afternoon" and part_named("ciao") == ""
    assert people_in("ho cenato con Giulia e poi ho chiamato Luca", []) == ["Giulia"]
    assert people_in("Monday I will meet Python", []) == []
    assert promises_in("", "I'll let you know when it is done. Nothing else.") == [
        {"who": "assistant", "text": "I'll let you know when it is done."}]
    assert promises_in("I promised Anna a cake", "")[0]["who"] == "user"


# --------------------------------------------------------------------------- #
# Here and now
# --------------------------------------------------------------------------- #

def test_here_and_now_lines(services):
    from engine.core.awareness.time_awareness import local_now
    from engine.domains.everyday.presence import here_now
    from engine.domains.everyday.presence.diary import diary_store

    now = local_now().replace(hour=12, minute=0, second=0, microsecond=0)     # "today" also holds just after midnight
    start = now + timedelta(minutes=45)
    services.calendar.add_event(None, "Dentista", start.strftime("%Y-%m-%dT%H:%M"), location="Via Roma 1")
    services.calendar.add_event(None, "Far away", (now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M"))
    services.calendar.add_event("other-user", "Not mine", start.strftime("%Y-%m-%dT%H:%M"))
    services.settings.presence.diary = True
    diary_store(services).add(None, now - timedelta(minutes=5), "c1", "ho parlato con Marco",
                              "Ti ricorderò di richiamarlo.")
    lines = here_now.situation(services, None, now)
    text = "\n".join(lines)
    assert lines[0].startswith("- Moment: ")
    assert "Dentista, Via Roma 1 (in 45 min)" in text and "Far away" not in text and "Not mine" not in text
    assert "Today so far: 1 exchanges" in text and "Marco" in text and "You promised today" in text

    here_now.register_provider("speaker", lambda services_, user, moment: ["Speaking: the owner (enrolled voice)"])
    here_now.register_provider("broken", lambda services_, user, moment: 1 / 0)
    try:
        text = "\n".join(here_now.situation(services, None, now))
        assert "- Speaking: the owner (enrolled voice)" in text
    finally:
        here_now.unregister_provider("speaker")
        here_now.unregister_provider("broken")


def test_here_and_now_note_and_applies(services):
    from engine.domains.everyday.presence import here_now

    request = SimpleNamespace(voice_mode=False, restricted=False, user_id=None)
    assert here_now.mode(services) == "off"
    assert here_now.for_turn(services, request, "fa freddo qui", coding=False, plan=False) == ""
    services.settings.presence.here_and_now = "voice"
    assert here_now.for_turn(services, request, "fa freddo qui", coding=False, plan=False) == ""
    voice = SimpleNamespace(voice_mode=True, restricted=False, user_id=None)
    note = here_now.for_turn(services, voice, "fa freddo qui", coding=False, plan=False)
    assert note.startswith(here_now.TITLE) and "indirect request (cold)" in note and here_now.VOICE_RHYTHM in note
    services.settings.presence.here_and_now = "conversation"
    typed = here_now.for_turn(services, request, "che ore sono?", coding=False, plan=False)
    assert typed and here_now.VOICE_RHYTHM not in typed and "How to read this message" not in typed
    assert "Before answering:" in typed and here_now.HONESTY in typed
    assert here_now.for_turn(services, request, "x", coding=True, plan=False) == ""
    assert here_now.for_turn(services, request, "x", coding=False, plan=True) == ""
    restricted = SimpleNamespace(voice_mode=True, restricted=True, user_id="lan")
    assert here_now.for_turn(services, restricted, "x", coding=False, plan=False) == ""
    services.settings.presence.tone_from_text = True
    hurried = here_now.for_turn(services, request, "veloce, sono in ritardo", coding=False, plan=False)
    assert "Style for this answer: short answers" in hurried and "Never comment on the user's state" in hurried


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:a
SUMMARY:Standup
DTSTART:{daily}
RRULE:FREQ=DAILY
END:VEVENT
BEGIN:VEVENT
UID:b
SUMMARY:Cena da Anna
DTSTART:{soon}
LOCATION:Bologna
END:VEVENT
BEGIN:VEVENT
UID:c
SUMMARY:Old
DTSTART:20200101T100000
END:VEVENT
END:VCALENDAR
"""


def test_ics_and_vcf_through_the_existing_readers(tmp_path):
    pytest.importorskip("icalendar")
    from engine.domains.everyday.presence.here_now import ics_upcoming, vcf_names

    now = datetime(2026, 10, 10, 9, 0).astimezone()
    path = tmp_path / "cal.ics"
    path.write_text(ICS.format(daily="20260101T093000", soon="20261010T200000"), encoding="utf-8")
    events = ics_upcoming(path, now, now + timedelta(hours=12))
    assert [(e["title"], e["start"][11:16]) for e in events] == [("Standup", "09:30"), ("Cena da Anna", "20:00")]
    assert events[0]["in"] == "in 30 min" and events[1]["location"] == "Bologna"
    contacts = tmp_path / "people.vcf"
    contacts.write_text("BEGIN:VCARD\nVERSION:3.0\nFN:Anna Rossi\nEND:VCARD\nBEGIN:VCARD\nVERSION:3.0\n"
                        "N:Bianchi;Luca;;;\nEND:VCARD\n", encoding="utf-8")
    assert vcf_names(contacts) == ["Anna Rossi", "Luca Bianchi"]


# --------------------------------------------------------------------------- #
# Proactive messages and consolidation
# --------------------------------------------------------------------------- #

def test_proactive_once_in_pauses_rate_limited(services):
    from engine.core.awareness.time_awareness import local_now
    from engine.domains.everyday.presence import proactive

    services.settings.presence.proactive = True
    now = local_now().replace(second=0, microsecond=0)
    services.calendar.add_event(None, "Riunione", (now + timedelta(minutes=8)).strftime("%Y-%m-%dT%H:%M"))
    services.calendar.add_event(None, "Later", (now + timedelta(minutes=50)).strftime("%Y-%m-%dT%H:%M"))
    assert [n.title for n in proactive.candidates(services, None, now)] == ["Riunione"]

    busy = SimpleNamespace(active_conversations=lambda user_id=None, all_users=True: ["c1"])
    idle = SimpleNamespace(active_conversations=lambda user_id=None, all_users=True: [])
    assert proactive.due(services, None, now, busy) == []                 # a turn is running: no interruption
    proactive.after_turn(services, None, "c1", "ciao", "ciao")            # the user just spoke
    assert proactive.due(services, None, now, idle) == []
    later = time.time() + 600
    nudges = proactive.due(services, None, now, idle, now_ts=later)
    assert len(nudges) == 1 and "Riunione" in nudges[0].body
    sent = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(
        notify=lambda user, title, body, conversation=None: sent.append((user, title, body)),
        list=lambda user: []))
    assert proactive.send(services, None, nudges, now_ts=later) == 1 and sent[0][1] == "Riunione"
    assert proactive.due(services, None, now, idle, now_ts=later + 60) == []          # minimum gap
    assert proactive.due(services, None, now, idle, now_ts=later + 3 * 3600) == []    # announced once


def test_event_with_its_own_reminder_is_not_repeated(services):
    from engine.core.awareness.time_awareness import local_now
    from engine.domains.everyday.presence import proactive

    now = local_now()
    services.calendar.add_event(None, "Dentista", (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M"))
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(list=lambda user: [
        {"kind": "reminder", "enabled": True, "title": "Dentista", "next_run_at": None}]))
    assert proactive.candidates(services, None, now) == []


def test_tick_off_does_nothing_and_consolidation_needs_the_ok(services):
    from engine.memory.proposals import PENDING, proposal_store
    from engine.domains.everyday.presence import proactive
    from engine.domains.everyday.presence.diary import diary_store

    assert asyncio.run(proactive.tick(services)) == 0                     # everything off by default
    services.settings.presence.diary = True
    yesterday = datetime(2026, 10, 9, 21, 0).astimezone()
    proactive.after_turn(services, None, "c1", "non mi piace il caffè amaro", "Capito.", now=yesterday)
    proactive.after_turn(services, None, "c1", "e oggi piove?", "No.", now=yesterday)
    today = datetime(2026, 10, 10, 3, 0).astimezone()
    proactive.after_turn(services, None, "c2", "I prefer short answers", "Ok.", now=today)
    services.scheduler = SimpleNamespace(_runner=SimpleNamespace(active_conversations=lambda **k: []))
    assert asyncio.run(proactive.tick(services, now=today)) == 1
    pending = proposal_store(services).list(None, PENDING)
    assert [p["text"] for p in pending] == ["The user does not like il caffè amaro"]
    assert pending[0]["section"] == "presence" and services.long_term_memory is not None
    assert diary_store(services).read(None, "2026-10-09")["consolidated"] is True
    assert diary_store(services).read(None, "2026-10-10")["consolidated"] is False     # today waits
    assert asyncio.run(proactive.tick(services, now=today)) == 0                       # no duplicates
    reads = []
    original = type(diary_store(services)).read
    store = diary_store(services)
    store.read = lambda user_id, day: reads.append(str(day)) or original(store, user_id, day)
    asyncio.run(proactive.tick(services, now=today))
    assert "2026-10-09" not in reads                    # a consolidated past day is not re-read every minute
    del store.read
    busy = SimpleNamespace(_runner=SimpleNamespace(active_conversations=lambda **k: ["c9"]))
    services.scheduler = busy
    assert asyncio.run(proactive.tick(services, now=today + timedelta(days=2))) == 0   # not idle: waits


def test_after_turn_off_writes_nothing(services):
    from engine.domains.everyday.presence import proactive
    from engine.domains.everyday.presence.diary import diary_store

    assert proactive.after_turn(services, None, "c1", "ho parlato con Marco", "Ok.") is None
    assert diary_store(services).users() == []


# --------------------------------------------------------------------------- #
# Tone
# --------------------------------------------------------------------------- #

def test_text_tone_cues():
    cues = tone.text_cues("scusa, sono in ritardo, rispondi veloce")
    assert cues["hurry"] == 1.0 and cues["tired"] == 0 and cues["style"].startswith("short answers")
    late = tone.text_cues("sono stanco", datetime(2026, 10, 10, 2, 0))
    assert late["tired"] == 0.7 and "gentle" in late["style"] and "not a diagnosis" in late["note"]
    assert tone.text_cues("che ore sono?")["style"] == "" and tone.note_lines(tone.text_cues("ciao")) == []


def test_voice_cues_only_against_the_own_baseline(tmp_path):
    samples = [{"pitch_mean_hz": 200 + d, "pitch_sd_hz": 30 + d, "loudness_db": 60 + d, "onsets_per_s": 3 + d / 10}
               for d in (-2, -1, 0, 1, 2)]
    few = tone.voice_cues({"pitch_mean_hz": 150}, samples[:2], minimum=5)
    assert few["differences"] == [] and few["needed"] == 5
    low = {"pitch_mean_hz": 180, "pitch_sd_hz": 30, "loudness_db": 50, "onsets_per_s": 3.0}
    cues = tone.voice_cues(low, samples, minimum=5)
    assert {d["reads_as"] for d in cues["differences"]} == {"lower pitch", "quieter"}
    assert cues["style"].startswith("gentle")
    baseline = tone.VoiceBaseline(tmp_path / "voice" / "owner.json")
    assert baseline.samples() == [] and baseline.add(low) == 1 and baseline.samples() == [low]


def test_voice_measures_need_a_supported_recording(tmp_path, monkeypatch):
    from engine.core.platform import program_paths

    clip = tmp_path / "clip.webm"
    clip.write_bytes(b"\x1aE")
    monkeypatch.setattr(program_paths, "which", lambda name: None)
    with pytest.raises(ValueError, match="FFmpeg"):
        tone._wav_for(clip, tmp_path)
    assert tone._wav_for(tmp_path / "a.wav", tmp_path) == tmp_path / "a.wav"


def test_voice_conversion_never_overwrites_an_existing_file(tmp_path, monkeypatch):
    from engine.core.platform import processes

    from engine.core.platform import program_paths

    clip = tmp_path / "clip.webm"
    clip.write_bytes(b"\x1aE")
    existing = tmp_path / "clip_tone.wav"
    existing.write_bytes(b"the user's own file")
    commands = []
    monkeypatch.setattr(program_paths, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(processes, "run", lambda argv, **kwargs: commands.append(argv))
    target = tone._wav_for(clip, tmp_path)
    assert target == tmp_path / "clip_tone_2.wav" and existing.read_bytes() == b"the user's own file"
    assert "-n" in commands[0] and "-y" not in commands[0]


# --------------------------------------------------------------------------- #
# Dialogue test set
# --------------------------------------------------------------------------- #

def test_evaluate_counts_exactly():
    items = [{"text": "chiama Marco, anzi Luca", "kinds": ["self_correction"], "corrected": "chiama Luca"},
             {"text": "fa freddo", "kinds": []},                                  # expected nothing: a false positive
             {"text": "che ore sono?", "kinds": ["reference"], "ask": True}]      # a miss
    result = dialogues.evaluate(items)
    assert result["per_kind"]["self_correction"] == {"tp": 1, "fp": 0, "fn": 0, "precision": 1.0, "recall": 1.0,
                                                     "f1": 1.0}
    assert result["per_kind"]["implied_request"]["fp"] == 1 and result["per_kind"]["reference"]["fn"] == 1
    assert result["micro_precision"] == 0.5 and result["micro_recall"] == 0.5
    assert result["corrections_exact"] == "1/1" and result["ask_accuracy"] == round(2 / 3, 3)
    assert len(result["misses"]) == 2


def test_built_in_set_keeps_its_measured_level(tmp_path):
    items = dialogues.load()
    assert len(items) >= 30
    result = dialogues.evaluate(items)
    # Measured when the set was written (rules tuned on it: a development set, real dialogues to be added)
    assert result["micro_precision"] >= 0.95 and result["micro_recall"] >= 0.95 and result["ask_accuracy"] >= 0.95
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"items": [{"no": "text"}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        dialogues.load(bad)
