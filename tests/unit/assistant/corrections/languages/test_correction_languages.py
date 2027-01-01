"""
The switch of the answer checks' other languages (engine/assistant/corrections/languages): every language OFF by
default (agent.correction_languages, a list of codes); on, its own ask-backs are caught and its real answers pass, and
Italian and English read exactly what they read before; the catalog says which languages a correction has written and
which are switched on.
"""

from __future__ import annotations

import pytest

from engine.agents.loop import deflection
from engine.assistant.corrections import catalog, languages
from engine.assistant.corrections.languages import words
from engine.core.settings.agent import AgentSettings

# code -> a question, an answer that only asks it back, an answer
CASES = {
    "fr": ("Comment choisir un vélo de ville ?", "Dis-moi ce que tu aimerais savoir sur les vélos.",
           "Regarde d'abord la taille du cadre, puis les freins."),
    "es": ("¿Cómo elijo una bicicleta de ciudad?", "Dime qué te gustaría saber de las bicicletas.",
           "Mira primero la talla del cuadro y después los frenos."),
    "de": ("Wie wähle ich ein Stadtrad?", "Sag mir, was du über Stadträder wissen möchtest.",
           "Achte zuerst auf die Rahmengröße, dann auf die Bremsen."),
    "pt": ("Como escolho uma bicicleta de cidade?", "Diz-me o que gostarias de saber sobre bicicletas.",
           "Vê primeiro o tamanho do quadro e depois os travões."),
    "ru": ("Как выбрать городской велосипед?", "Скажи, что ты хотела бы узнать о велосипедах.",
           "Сначала проверьте размер рамы, потом тормоза."),
    "zh": ("城市自行车怎么选？", "你想知道自行车的哪方面？", "先看车架尺寸，再看刹车。"),
    "ja": ("街乗りの自転車はどう選びますか？", "自転車の何が知りたい？", "まずフレームのサイズ、次にブレーキを見ます。"),
}
# Italian and English answers, caught or not
LINES = ("Dimmi cosa vorresti sapere sulle biciclette.", "Guarda prima la misura del telaio, poi i freni.",
         "What would you like to know about city bikes?", "Look at the frame size first, then at the brakes.")


@pytest.fixture
def all_on():
    languages.configure(list(languages.PENDING))
    yield
    languages.configure([])


def _everything() -> list[bool]:
    return [deflection.deflects(line, "Come scelgo una bicicletta da città?") for line in LINES]


def test_every_language_is_off_by_default():
    assert AgentSettings().correction_languages == []
    assert languages.enabled() == () and not languages.any_hit("ask_back", CASES["fr"][1])
    assert all(set(entry.languages) <= {"it", "en"} for entry in catalog.entries())


def test_the_setting_is_a_list_of_codes_unknown_ones_ignored():
    assert AgentSettings(correction_languages=["pt"]).correction_languages == ["pt"]
    for codes, enabled in ((["ru"], ("ru",)), (["ja", "fr", "xx"], ("fr", "ja")), (None, ()), ([], ()),
                           (["ru-RU"], ("ru",))):
        languages.configure(codes)
        try:
            assert languages.enabled() == enabled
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


def test_italian_and_english_read_the_same_with_every_language_on():
    off = _everything()
    assert off == [True, False, True, False]
    languages.configure(list(languages.PENDING))
    try:
        assert _everything() == off
    finally:
        languages.configure([])


def test_the_catalog_names_the_languages_written_and_those_switched_on(all_on):
    assert catalog.by_name("formal_you").languages == ("it",) and catalog.by_name("own_name").pending == ()
    assert catalog.by_name("deflection").pending == languages.PENDING
    languages.configure(["de"])
    assert catalog.by_name("deflection").languages == ("it", "en", "de")


@pytest.mark.parametrize("code", languages.PENDING)
def test_an_ask_back_is_caught_in_its_language_and_an_answer_passes(code):
    question, ask_back, answer = CASES[code]
    assert not deflection.deflects(ask_back, question)               # off: as before
    languages.configure([code])
    try:
        assert deflection.deflects(ask_back, question) and not deflection.deflects(answer, question)
    finally:
        languages.configure([])


def test_every_language_writes_the_same_lists():
    assert tuple(words.WORDS) == languages.PENDING
    assert all(set(lists) == {"asked", "ask_back"} and all(lists.values()) for lists in words.WORDS.values())
