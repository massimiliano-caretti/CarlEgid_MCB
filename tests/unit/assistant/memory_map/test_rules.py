"""P33: the deterministic rules of the memory map (engine/assistant/memory_map/rules.py), one memory at a time."""

from __future__ import annotations

from engine.assistant.memory_map import rules


def _found(content: str, description: str = "", name: str = "m", created_at: str = "2026-10-20T10:00:00") -> dict:
    memory = {"name": name, "description": description, "content": content, "created_at": created_at}
    text = rules.memory_text(memory)
    return {mention.key: mention for mention in rules.mentions(memory, text, rules.inner_names(text))}


def test_a_role_with_its_name_is_that_person_and_the_role_alone_is_not_another():
    found = _found("The user's sister Giulia lives in Oxford.", "User's sister")
    assert found["giulia"].role == "sister" and found["giulia"].scores["person"] >= rules.W_ROLE_NAME
    assert "role:sister" not in found
    assert found["oxford"].scores == {"place": rules.W_PLACE}


def test_an_italian_role_without_a_name_is_a_person_and_si_chiama_names_it():
    assert "role:mother" in _found("Il compleanno di sua madre è a maggio.")
    named = _found("Sua madre si chiama Esempio e vive a Roma.")
    assert named["esempio"].role == "mother" and "role:mother" not in named
    assert named["roma"].scores.get("place")


def test_cues_place_person_concept_and_home():
    found = _found("Interested in Python. Went to Paris with Marco, back home to Turin.")
    assert found["python"].scores == {"concept": rules.W_CONCEPT}
    assert found["marco"].scores == {"person": rules.W_PERSON}
    assert found["turin"].scores["place"] == rules.W_PLACE + rules.W_HOME
    assert found["paris"].scores == {"place": rules.W_PLACE}


def test_sentence_start_words_stop_words_and_the_english_article():
    found = _found("Loves jazz. Uses a Linux laptop. User wants October.")
    assert "loves" not in found and "uses" not in found and "october" not in found and "user" not in found
    assert found["linux"].scores == {"concept": rules.W_CONCEPT}   # "uses a Linux": never a place
    assert "new york city" in _found("Trip to New York City next spring.")


def test_dates_are_events_named_by_the_nearest_event_word():
    found = _found("Trip to Italy on 31 October with Giulia; dentist on 2026-12-01.", created_at="2026-10-20T00:00:00")
    assert found["day:2026-10-31"].word == "trip" and found["day:2026-12-01"].day == "2026-12-01"
    undated = _found("Giulia's birthday party.")
    assert undated["event:birthday"].word == "birthday" and "event:party" in undated
    assert undated["giulia"].scores == {"person": rules.W_PERSON}


def test_kind_of_and_slug_words():
    assert rules.kind_of({}) == "concept"
    assert rules.kind_of({"person": 2, "place": 2}) == "person"
    assert rules.kind_of({"place": 3, "person": 2}) == "place"
    assert rules.slug_words({"name": "user-likes-jazz-music-2026"}) == ["jazz", "music"]


def test_a_corrected_spelling_is_read_as_the_right_one():
    memory = {"name": "m", "description": "", "content": "Met Gïulia in Rome.", "created_at": "2026-10-20"}
    text = rules.memory_text(memory, {"Gïulia": "Giulia"})
    assert "giulia" in {mention.key for mention in rules.mentions(memory, text, rules.inner_names(text))}
    assert rules.fold("Gïulia  Rossi") == "giulia rossi"


def test_acronyms_languages_and_multiword_names():
    found = _found("Uses VS Code in FTIR work; documents in Italian. The name is Alex. Built by Salvatore Sanfilippo.")
    assert "vs code" in found and found["vs code"].scores == {} and found["ftir"].scores == {}
    assert found["italian"].scores == {}                     # a language: never a place
    assert found["alex"].scores == {"person": rules.W_PERSON}
    assert found["salvatore sanfilippo"].scores == {"person": rules.W_PERSON}
    assert rules.slug_words({"name": "user-travel-plans-rome"}) == ["rome"]


def test_the_framework_is_never_a_person_of_the_map():
    found = _found("CarlEgid's answer said that the user's friend Marco lives in Torino.")
    assert "carlegid" not in found and "marco" in found
