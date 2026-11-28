"""
Dictation for coding (engine/assistant/speech/code_dictation.py, dictation_vocabulary.py, /api/speech/transcribe):

  - the symbol dictionary fixes symbol-looking words (snake_case, camelCase, dotted file names, `code`) to the
    project's identifiers, also joined with the plain words around them; prose words are never touched;
  - the custom words (speech.custom_words) fix any word, with a stricter threshold;
  - spoken punctuation in the interface languages: unambiguous phrases always, everyday words ("punto", "dot",
    "comma") only between symbol-looking words or before a file extension, so prose keeps them;
  - nothing to apply = the transcription byte-identical; the vocabulary comes from the repository index or a scan,
    the chat's `code` spans and the settings; another user's chat or a network user gets no project symbols.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.speech import code_dictation, dictation_vocabulary
from engine.assistant.speech.code_dictation import Vocabulary, fix_dictation, looks_like_symbol, spoken_punctuation

VOCABULARY = Vocabulary(symbols=["speech_to_text.py", "get_user_name", "SpeechToText", "transcribe_words",
                                 "fix_dictation", "parse_config"], custom=["Ollama", "CarlEgid"])


# --------------------------------------------------------------------------- #
# Symbol dictionary
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("heard, fixed", [
    ("call get_usr_name now", "call get_user_name now"),
    ("rename SpeechToTxt please", "rename SpeechToText please"),
    ("open speech to text.py", "open speech_to_text.py"),
    ("run `fix_dictaton` again", "run `fix_dictation` again"),
    ("call transcribeWords() here", "call transcribe_words() here"),
    ("see parse_confg.", "see parse_config."),
])
def test_symbol_looking_words_are_fixed_to_the_project_identifiers(heard, fixed):
    assert fix_dictation(heard, VOCABULARY, "en") == fixed


@pytest.mark.parametrize("prose", [
    "the user name is wrong", "fix dictation in the speech module", "parse config files later",
    "speech to text is slow today", "il nome utente è sbagliato", "e.g. a quick test",
])
def test_prose_is_never_changed_by_project_identifiers(prose):
    assert fix_dictation(prose, VOCABULARY, "en") is prose
    assert fix_dictation(prose, VOCABULARY, "it", code=True) == prose


def test_custom_words_fix_plain_words_with_a_stricter_threshold():
    assert fix_dictation("I use olama every day", VOCABULARY, "en") == "I use Ollama every day"
    assert fix_dictation("ask karlegid about it", VOCABULARY, "en") == "ask CarlEgid about it"
    assert fix_dictation("a lama in the field", VOCABULARY, "en") == "a lama in the field"       # too far
    assert fix_dictation("the garden is green", VOCABULARY, "en") == "the garden is green"


def test_nothing_to_apply_gives_the_same_text():
    text = "open paren x close paren"
    assert fix_dictation(text, None, "en") is text                        # not a code chat, no vocabulary
    assert fix_dictation(text, Vocabulary(), "en") is text
    assert fix_dictation("", VOCABULARY, "en", code=True) == ""


def test_symbol_shapes():
    assert all(looks_like_symbol(word) for word in ("get_user", "userName", "main.py", "x2", "`a b`", "run()"))
    assert not any(looks_like_symbol(word) for word in ("user", "end.", "Hello", "3.5", "it's"))


# --------------------------------------------------------------------------- #
# Spoken punctuation
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("language, heard, written", [
    ("en", "get user underscore name open paren close paren", "get user_name()"),
    ("en", "items open bracket zero close bracket", "items[zero]"),
    ("en", "main dot py", "main.py"),
    ("en", "self dot name", "self.name"),
    ("en", "a double equals b", "a == b"),
    ("it", "apri parentesi x virgola y chiudi parentesi", "(x virgola y)"),
    ("it", "get trattino basso user", "get_user"),
    ("it", "self punto name", "self.name"),
    ("it", "parentesi a", "(a"),
    ("fr", "ouvrir la parenthèse a fermer la parenthèse", "(a)"),
    ("es", "abrir paréntesis a cerrar paréntesis", "(a)"),
    ("de", "Klammer auf x Klammer zu", "(x)"),
    ("pt", "abre parênteses a fecha parênteses", "(a)"),
    ("ru", "открыть скобку a закрыть скобку", "(a)"),
    ("zh", "调用左括号右括号", "调用()"),
    ("ja", "かっこ開きaかっこ閉じ", "(a)"),
    ("it", "a capo", "\n"),
])
def test_spoken_punctuation_in_the_interface_languages(language, heard, written):
    assert spoken_punctuation(heard, language) == written


@pytest.mark.parametrize("language, prose", [
    ("en", "the point is that we need a comma here"),
    ("en", "two plus two"),
    ("it", "il punto è che serve una virgola"),
    ("it", "più tardi meno di prima"),
    ("fr", "le point important"),
    ("de", "der Punkt ist klar"),
])
def test_everyday_words_stay_in_prose(language, prose):
    assert spoken_punctuation(prose, language) is prose


def test_the_vocabulary_makes_a_weak_phrase_a_symbol():
    vocabulary = Vocabulary(symbols=["config", "load"])
    assert fix_dictation("config punto load", vocabulary, "it", code=True) == "config.load"
    assert fix_dictation("config punto load", None, "it", code=True) == "config punto load"


# --------------------------------------------------------------------------- #
# Vocabulary sources and the route
# --------------------------------------------------------------------------- #

def test_the_scan_finds_definitions_and_file_names(tmp_path, monkeypatch):
    monkeypatch.setattr(dictation_vocabulary, "_from_index", lambda root: None)
    dictation_vocabulary._scan_cache.clear()
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "audio_tools.py").write_text("def decode_frames(x):\n    pass\nclass FrameBuffer:\n    pass\n")
    (tmp_path / "web.js").write_text("export function renderPanel() {}\nconst MAX_ITEMS = 3;\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.js").write_text("function vendoredThing() {}\n")
    names = dictation_vocabulary.project_symbols(tmp_path)
    assert {"audio_tools.py", "decode_frames", "FrameBuffer", "web.js", "renderPanel", "MAX_ITEMS"} <= set(names)
    assert "vendoredThing" not in names


def test_the_repository_index_is_used_when_complete(tmp_path, monkeypatch):
    dictation_vocabulary._scan_cache.clear()
    monkeypatch.setattr(dictation_vocabulary, "_from_index", lambda root: ["indexed_symbol", "file.py"])
    monkeypatch.setattr(dictation_vocabulary, "_scan", lambda root: pytest.fail("no scan with a complete index"))
    assert dictation_vocabulary.project_symbols(tmp_path) == ["indexed_symbol", "file.py"]


def test_chat_code_spans():
    messages = [{"content": "Use `load_settings()` and `cfg.reload`, not `the plain words`."}, {"content": "`x`"}]
    assert dictation_vocabulary.chat_code_spans(messages) == ["load_settings", "cfg.reload"]


class FakeConversations:
    def __init__(self, conversation, messages=()):
        self.conversation, self.messages = conversation, list(messages)

    def get_conversation(self, conversation_id):
        return self.conversation if self.conversation and conversation_id == self.conversation["id"] else None

    @staticmethod
    def belongs_to(conversation, user_id):
        return conversation.get("user_id") == user_id

    def list_messages(self, conversation_id):
        return self.messages


def _services(conversation, custom=(), enabled=True, messages=()):
    speech = SimpleNamespace(custom_words=list(custom), code_dictation=enabled)
    return SimpleNamespace(settings=SimpleNamespace(speech=speech), conversations=FakeConversations(conversation, messages))


def _fixed(services, text, conversation_id, restricted=False, user="u1"):
    from engine.api.routes.devices.speech import _dictation_fixed

    access = SimpleNamespace(user_id=user, restricted=restricted)
    return asyncio.run(_dictation_fixed(services, access, text, "en", conversation_id))


def test_route_fixes_a_code_chat_and_leaves_others(tmp_path, monkeypatch):
    dictation_vocabulary._scan_cache.clear()
    monkeypatch.setattr(dictation_vocabulary, "_from_index", lambda root: None)
    (tmp_path / "engine.py").write_text("def load_model():\n    pass\n")
    chat = {"id": "c1", "user_id": "u1", "code_folder": str(tmp_path)}
    services = _services(chat, messages=[{"content": "see `save_cache`"}])
    assert _fixed(services, "call load modl open paren close paren", "c1") == "call load_model()"
    assert _fixed(services, "call load_modl() then save_cach", "c1") == "call load_model() then save_cache"
    # another user's chat, a network user, the switch off: no project symbols, no punctuation
    assert _fixed(services, "call load_modl() open paren", "c1", user="u2") == "call load_modl() open paren"
    restricted = _fixed(services, "load_modl open paren", "c1", restricted=True)
    assert "load_model" not in restricted and "open paren" in restricted
    assert _fixed(_services(chat, enabled=False), "load_modl open paren", "c1") == "load_modl open paren"
    # no chat: only the custom words
    assert _fixed(_services(None, custom=["Ollama"]), "ask olama", None) == "ask Ollama"
    assert _fixed(_services(None), "ask olama", None) == "ask olama"


def test_module_constants_are_sane():
    assert 0.5 < code_dictation.SYMBOL_THRESHOLD < code_dictation.JOIN_THRESHOLD < 1
    assert set(code_dictation.STRONG) == set(code_dictation.WEAK) == {"en", "it", "fr", "es", "de", "pt", "ru", "zh", "ja"}
