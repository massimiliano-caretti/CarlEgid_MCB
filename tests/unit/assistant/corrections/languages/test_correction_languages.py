"""
The switch of the corrections' other languages (engine/assistant/corrections/languages, TODO_LIST R28.5): every
language OFF by default (agent.correction_languages, a list of codes); on, Italian and English read exactly
what they read before (the same hits); the catalog says
which languages each correction has written and which are switched on; the native reader's sheets are current.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.agents.loop import deflection
from engine.assistant.corrections import catalog, languages
from engine.assistant.corrections.languages import review
from engine.core.settings.agent import AgentSettings

ROOT = Path(__file__).resolve().parents[5]
# Italian and English lines, caught or not, of the existing checks (their own tests hold the real cases)
LINES = ("Ciao, è un piacere vederla stanca.", "Mi sveglio ancora stanca da quel raffreddore forte.",
         "Ho paura di cadere in un coma freddo.", "Mi chiamo CarlEgid, piacere.", "Non ho mai menzionato quella città.",
         "Hai detto che ami le montagne innevate.", "Il mio codice è stanco stasera.", "Mi sento così calda.",
         "Ho letto un libro sui fari della Bretagna.", "It's nice to finally have you here, I've been adrift lately.",
         "I'm so hot tonight.", "My name is CarlEgid.", "I never mentioned that city.", "You said you love the snow.",
         "Hai letto male, lasciami rifare la frase.", "Let me rephrase that.")


@pytest.fixture
def all_on():
    languages.configure(list(languages.PENDING))
    yield
    languages.configure([])


def _everything(language: str) -> list:
    out = []
    for line in LINES:
        out.append(deflection.deflects(line, "Cosa hai fatto stamattina?"))
        out.append(languages.any_hit("heard_nothing", line))
    return out


def test_every_language_is_off_by_default():
    assert AgentSettings().correction_languages == []
    assert languages.enabled() == () and not languages.on("fr") and languages.words("fr") is None
    assert all(set(entry.languages) <= {"it", "en"} for entry in catalog.entries())


def test_the_setting_is_a_list_of_codes_unknown_ones_ignored():
    assert AgentSettings(correction_languages=["pt"]).correction_languages == ["pt"]
    for codes, enabled in ((["ru"], ("ru",)), (["ja", "fr", "xx"], ("fr", "ja")), (None, ()), ([], ())):
        languages.configure(codes)
        try:
            assert languages.enabled() == enabled
        finally:
            languages.configure([])
    languages.configure(["ru-RU"])
    try:
        assert languages.on("ru-RU") and languages.enabled() == ("ru",)
    finally:
        languages.configure([])


def test_the_engine_configures_them_from_the_agent_section(isolated_settings):
    from engine.app.container import build_services

    isolated_settings.agent.correction_languages = ["de"]
    try:
        built = build_services(isolated_settings)
        built.database.close()
        assert languages.enabled() == ("de",)
    finally:
        languages.configure([])


@pytest.mark.parametrize("language", ["it", "en"])
def test_italian_and_english_read_the_same_with_every_language_on(language):
    off = _everything(language)
    languages.configure(list(languages.PENDING))
    try:
        assert _everything(language) == off
    finally:
        languages.configure([])


def test_the_catalog_names_the_languages_written_and_those_switched_on(all_on):
    formal = catalog.by_name("formal_you")
    assert formal.languages == ("it", "fr", "es", "de", "pt", "ru", "zh") and "ja" not in formal.pending
    assert catalog.by_name("deflection").pending == languages.PENDING and catalog.by_name("own_name").pending == ()
    languages.configure(["de"])
    assert catalog.by_name("deflection").languages == ("it", "en", "de") and \
        catalog.by_name("formal_you").languages == ("it", "de")


def test_the_chat_checks_read_every_language_switched_on_together(all_on):
    for code in languages.PENDING:
        words = languages.module(code)
        for wrong, right in words.EXAMPLES["deflection"]:
            assert deflection.deflects(wrong, words.CONTEXT["request"]) and not deflection.deflects(
                right, words.CONTEXT["request"]), code
        for wrong, right in words.EXAMPLES["sense_denial"]:
            assert languages.any_hit("heard_nothing", wrong) and not languages.any_hit("heard_nothing", right), code
        for sentence in words.KEEP:
            assert not deflection.deflects(sentence, words.CONTEXT["request"]), sentence


@pytest.mark.parametrize("code", languages.PENDING)
def test_the_native_reader_sheet_is_current(code):
    sheet = review.path(ROOT, code)
    assert sheet.is_file() and sheet.read_text(encoding="utf-8") == review.render(code), \
        "run python scripts/dev/correction_review.py"
    assert sheet.read_text(encoding="utf-8").count("- [ ]") >= 12
