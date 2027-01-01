"""
UNS-24: the pronunciation dictionary of the voice (engine/assistant/speech/pronunciation.py, pronunciation_entries.py,
pronunciation_reader.py, the routes in engine/api/routes/devices/pronunciation.py):

  - an empty dictionary (no file, an empty file, no dictionary at all) gives the engine byte-identical text;
  - whole words, case, wildcards, phrases, words inside words, languages, the longest word first, one pass only;
  - the reader's own entries over the shared ones; a draft only for its reading; no reader: the shared entries only;
  - phonemes where the engine takes them (Piper [[ ]], Kokoro English [say](/ipa/)), the respelling elsewhere,
    the saved voices included;
  - checks: regular expressions only among the shared entries, broken entries refused on save and skipped on load;
  - the cache starts afresh on an edit, the previous file is kept;
  - only the audio text: markdown_to_speech_text (the chat's text for reading) is unchanged by it;
  - routes: per user, the shared ones the owner's only, the preview, /synthesize with the editor's draft.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from engine.assistant.speech import pronunciation
from engine.assistant.speech.pronunciation import Book, reading_for, spoken
from engine.assistant.speech.text_to_speech import TextToSpeech, markdown_to_speech_text

SENTENCE = "La GPU del server Qwen3 a New York legge nginx: ok."


@pytest.fixture()
def book(tmp_path, monkeypatch):
    found = Book(tmp_path)
    monkeypatch.setattr(pronunciation, "_BOOK", found)
    return found


def shared(found: Book, *entries: dict) -> None:
    found.save("everyone", list(entries), owner=True)


# ----- the empty dictionary ----------------------------------------------------------------------------------------

class FakeConfig:
    phoneme_type = "espeak"
    length_scale = 1.0
    sample_rate = 16000


class FakePiper:
    """A Piper voice of piper-tts >= 1.3 that keeps the text it was given."""

    config = FakeConfig()

    def __init__(self):
        self.texts: list[str] = []

    def synthesize_wav(self, text, wav_file, syn_config=None):
        self.texts.append(text)
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\0\0" * 160)


def piper_tts(monkeypatch, voice: FakePiper) -> TextToSpeech:
    class Settings:
        tts_voices: dict = {}
        tts_default_voice = "it_voice"
        kokoro_voices: dict = {}
        tts_idle_s = 0

    tts = TextToSpeech(Settings())
    monkeypatch.setattr(tts, "resolve_voice", lambda name: "it_voice")
    monkeypatch.setattr(tts, "_voice_language", lambda name: "it")
    monkeypatch.setattr(tts, "_load_voice", lambda name: voice)
    return tts


def test_an_empty_dictionary_gives_byte_identical_text(tmp_path, monkeypatch):
    voice = FakePiper()
    tts = piper_tts(monkeypatch, voice)
    text = "Ciao **GPU**, ecco [la guida](https://example.org) e `nginx` 🙂"
    monkeypatch.setattr(pronunciation, "_BOOK", None)
    tts.synthesize(text)                                        # no dictionary: today's path
    monkeypatch.setattr(pronunciation, "_BOOK", Book(tmp_path / "none"))
    tts.synthesize(text)                                        # a dictionary without its file
    empty = Book(tmp_path / "empty")
    empty.save("everyone", [], owner=True)
    empty.save("mine", [], user_id="u1")
    monkeypatch.setattr(pronunciation, "_BOOK", empty)
    with reading_for("u1"):
        tts.synthesize(text)                                    # an empty file, a reader known
    assert len(voice.texts) == 3 and len({t.encode("utf-8") for t in voice.texts}) == 1
    assert voice.texts[0] == markdown_to_speech_text(text, "it")
    cleaned = markdown_to_speech_text(text, "it")
    assert spoken(cleaned, "it") is cleaned                     # the very same string, no copy


def test_entries_of_another_language_leave_the_text_unchanged(book):
    shared(book, {"word": "GPU", "say": "dgi pi iu", "language": "en"})
    assert spoken(SENTENCE, "it") == SENTENCE
    assert spoken(SENTENCE, "en") == SENTENCE.replace("GPU", "dgi pi iu")


# ----- matching -----------------------------------------------------------------------------------------------------

def test_whole_words_case_wildcards_phrases_and_one_pass(book):
    shared(book, {"word": "GPU", "say": "gi pi u"}, {"word": "Qwen*", "say": "chuen"},
           {"word": "Qwen3", "say": "chuen tre"}, {"word": "New York", "say": "Nuova York"},
           {"word": "New", "say": "niu"}, {"word": "Max", "say": "Massimo", "match_case": True},
           {"word": "ing", "say": "INGH", "whole_word": False}, {"word": "C++", "say": "ci più più"},
           {"word": "gi", "say": "SHOULD NOT CHAIN"})
    said = spoken("GPU gpu GPUs Qwen3 Qwen2 qwen New York, New max Max Singing C++.", "it")
    assert said == ("gi pi u gi pi u GPUs chuen tre chuen chuen Nuova York, niu max Massimo SINGHINGH "
                    "ci più più.")


def test_the_readers_own_entry_wins_and_a_draft_is_for_its_reading_only(book):
    shared(book, {"word": "GPU", "say": "shared"}, {"word": "CPU", "say": "ci pi u"})
    book.save("mine", [{"word": "gpu", "say": "mine"}], user_id="u1")
    assert spoken("GPU CPU", "it") == "shared ci pi u"          # no reader known: the shared entries only
    with reading_for("u1"):
        assert spoken("GPU CPU", "it") == "mine ci pi u"
    with reading_for("u2"):
        assert spoken("GPU CPU", "it") == "shared ci pi u"
    draft = pronunciation.checked_draft({"scope": "mine", "entries": [{"word": "GPU", "say": "draft"}]}, owner=False)
    with reading_for("u1", draft):
        assert spoken("GPU CPU", "it") == "draft ci pi u"
    with reading_for("u1"):
        assert spoken("GPU", "it") == "mine"                    # the draft was not saved


def test_switched_off_entries_are_kept_but_not_said(book):
    shared(book, {"word": "GPU", "say": "gi pi u", "on": False})
    assert spoken("GPU", "it") == "GPU" and book.entries("everyone")[0]["on"] is False


def test_phonemes_go_only_to_the_engines_that_take_them(book):
    shared(book, {"word": "nginx", "say": "engine ex", "ipa": "ˈɛndʒɪnɛks"})
    assert spoken("run nginx", "en", pronunciation.PIPER) == "run [[ ˈɛndʒɪnɛks ]]"
    assert spoken("run nginx", "en", pronunciation.KOKORO_EN) == "run [engine ex](/ˈɛndʒɪnɛks/)"
    assert spoken("run nginx", "en") == "run engine ex"


def test_piper_reads_the_phonemes_and_a_saved_voice_the_respelling(book, monkeypatch):
    shared(book, {"word": "nginx", "say": "engine ex", "ipa": "ˈɛndʒɪnɛks"})
    voice = FakePiper()
    piper_tts(monkeypatch, voice).synthesize("Avvia **nginx**")
    assert voice.texts == ["Avvia [[ ˈɛndʒɪnɛks ]]"]
    from engine.assistant.speech import cloned_voice

    heard = []

    class Worker:
        async def synthesize(self, text, *args, **kwargs):
            heard.append(text)
            return b"RIFF"

    async def workers(engine):
        return Worker()

    asyncio.run(cloned_voice.speak_saved(book.path, "Avvia nginx", "it", workers=workers))
    assert heard == ["Avvia engine ex"]


def test_the_written_text_for_reading_is_never_changed(book):
    shared(book, {"word": "GPU", "say": "gi pi u"})
    assert markdown_to_speech_text("La **GPU**", "it") == "La GPU"


# ----- checks, file, cache ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("entry", [
    {"word": "", "say": "x"}, {"word": "x", "say": ""}, {"word": "x", "say": "y", "language": "italiano"},
    {"word": "x", "say": "y", "ipa": "a(b)"}, {"word": "**", "say": "y"}, {"word": "x" * 81, "say": "y"},
    {"word": r"(a)\1", "say": "y", "regex": True}, {"word": "a?", "say": "y", "regex": True},
    {"word": "(", "say": "y", "regex": True}, {"word": "(?i)x", "say": "y", "regex": True}, "not an object"])
def test_broken_entries_are_refused(book, entry):
    with pytest.raises(ValueError):
        book.save("everyone", [entry], owner=True)


def test_regular_expressions_only_among_the_shared_entries(book):
    with pytest.raises(ValueError):
        book.save("mine", [{"word": r"v\d", "say": "versione", "regex": True}], user_id="u1", owner=True)
    with pytest.raises(PermissionError):
        book.save("everyone", [{"word": "x", "say": "y"}], owner=False)
    shared(book, {"word": r"v\d+(?:\.\d+)*", "say": "versione", "regex": True})
    assert spoken("la v1.2 e la v10", "it") == "la versione e la versione"


def test_the_file_skips_broken_entries_and_keeps_the_previous_copy(tmp_path, monkeypatch):
    path = tmp_path / pronunciation.FILE_NAME
    path.write_text('{"everyone": [{"word": "GPU", "say": "gi pi u"}, {"word": "", "say": "x"}, 7], '
                    '"users": {"u1": [{"word": "a.", "say": "b", "regex": true}]}}', encoding="utf-8")
    found = Book(tmp_path)
    monkeypatch.setattr(pronunciation, "_BOOK", found)
    assert [entry["word"] for entry in found.entries("everyone")] == ["GPU"] and found.entries("mine", "u1") == []
    assert spoken("GPU", "it") == "gi pi u"
    found.save("everyone", [{"word": "GPU", "say": "scheda"}], owner=True)
    assert spoken("GPU", "it") == "scheda"                     # the cached reading started afresh
    assert "gi pi u" in (tmp_path / (pronunciation.FILE_NAME + ".bak")).read_text(encoding="utf-8")
    path.write_text("not json", encoding="utf-8")
    assert spoken("GPU", "it") == "scheda"                     # read once: the running dictionary is kept


def test_an_unreadable_file_means_no_dictionary(tmp_path, monkeypatch):
    (tmp_path / pronunciation.FILE_NAME).write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(pronunciation, "_BOOK", Book(tmp_path))
    assert spoken(SENTENCE, "it") is SENTENCE


def test_a_sentence_costs_about_the_same_with_500_entries(book):
    entries = [{"word": f"word{number}", "say": f"said {number}"} for number in range(498)]
    shared(book, *entries, {"word": "GPU", "say": "gi pi u"}, {"word": "Qwen*", "say": "chuen"})
    spoken(SENTENCE, "it")                                    # compiled once
    started = time.perf_counter()
    for _ in range(200):
        said = spoken(SENTENCE, "it")
    per_sentence = (time.perf_counter() - started) / 200
    assert said.startswith("La gi pi u del server chuen") and per_sentence < 0.002     # measured: about 8 us


# ----- routes -------------------------------------------------------------------------------------------------------

@pytest.fixture()
def apps(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        user = local.post("/api/auth/register", json={"username": "user1", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield app, local, network, {"Authorization": f"Bearer {user}"}


def test_routes_per_user_and_the_shared_entries_for_the_owner(apps):
    app, local, network, user = apps
    owner_view = local.get("/api/speech/pronunciation").json()
    assert owner_view["owner"] is True and owner_view["everyone"] == [] and owner_view["mine"] == []
    saved = local.put("/api/speech/pronunciation", json={"scope": "everyone", "entries": [{"word": "GPU", "say": "gi pi u"}]})
    assert saved.status_code == 200 and saved.json()["everyone"][0]["whole_word"] is True
    assert network.put("/api/speech/pronunciation", json={"scope": "everyone", "entries": []},
                       headers=user).status_code == 403
    refused = network.put("/api/speech/pronunciation", json={"scope": "mine", "entries": [{"word": "a.", "say": "b", "regex": True}]},
                          headers=user)
    assert refused.status_code == 400
    mine = network.put("/api/speech/pronunciation", json={"scope": "mine", "entries": [{"word": "GPU", "say": "scheda"}]},
                       headers=user).json()
    assert mine["owner"] is False and mine["mine"][0]["say"] == "scheda" and mine["everyone"][0]["say"] == "gi pi u"
    assert local.get("/api/speech/pronunciation").json()["mine"] == []
    preview = network.post("/api/speech/pronunciation/preview", json={"text": "La **GPU**", "language": "it"}, headers=user)
    assert preview.json() == {"spoken": "La scheda"}
    draft = {"scope": "mine", "entries": [{"word": "GPU", "say": "prova"}]}
    assert network.post("/api/speech/pronunciation/preview", json={"text": "La GPU", "pronunciation": draft},
                        headers=user).json() == {"spoken": "La prova"}


def test_synthesize_reads_with_the_readers_entries_and_the_editors_draft(apps, monkeypatch):
    app, local, network, user = apps
    voice = FakePiper()
    tts = app.state.services.tts
    monkeypatch.setattr(tts, "resolve_voice", lambda name: "it_voice")
    monkeypatch.setattr(tts, "_voice_language", lambda name: "it")
    monkeypatch.setattr(tts, "_load_voice", lambda name: voice)
    monkeypatch.setattr(tts, "available_voices", lambda: ["it_voice"])
    local.put("/api/speech/pronunciation", json={"scope": "everyone", "entries": [{"word": "GPU", "say": "gi pi u"}]})
    network.put("/api/speech/pronunciation", json={"scope": "mine", "entries": [{"word": "CPU", "say": "processore"}]},
                headers=user)
    assert network.post("/api/speech/synthesize", json={"text": "GPU e CPU", "voice": "it_voice"},
                        headers=user).status_code == 200
    draft = {"scope": "mine", "entries": [{"word": "CPU", "say": "bozza"}]}
    network.post("/api/speech/synthesize", json={"text": "GPU e CPU", "voice": "it_voice", "pronunciation": draft},
                 headers=user)
    local.post("/api/speech/synthesize", json={"text": "GPU e CPU", "voice": "it_voice"})
    assert network.post("/api/speech/synthesize", json={"text": "x", "pronunciation": {"scope": "everyone", "entries": []}},
                        headers=user).status_code == 403
    assert voice.texts == ["gi pi u e processore", "gi pi u e bozza", "gi pi u e CPU"]
