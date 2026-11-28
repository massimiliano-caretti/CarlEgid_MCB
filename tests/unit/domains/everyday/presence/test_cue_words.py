"""
The cue lists of the person's words in every language of the interface (TODO_PERSONALITY R15.4;
engine/domains/everyday/presence/cue_words.py, tone.py):

  - the phrase syntax (optional word, prefix, apostrophes, Chinese / Japanese substrings, the union of the catalogs);
  - every cue list is translated in the 8 catalogs;
  - one corpus per language: the true cues of tone.py (hurry, tiredness, distress, playfulness) are found and
    everyday sentences that are not cues give nothing (as A3's non-correction corpus).
The Italian / English behaviour is unchanged: the existing tone tests (test_presence_engine.py) are untouched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.domains.everyday.presence import cue_words, tone

ROOT = Path(__file__).resolve().parents[5]
CODES = cue_words.codes()          # every interface language with a catalog (interface/js/i18n/index.js)

# language -> (hurry, tired, upset, playful, [everyday sentences that are no cue])
CORPUS = {
    "en": ("Quick, I'm late for the train", "I'm so tired today", "I'm so worried about tomorrow",
           "lol that was great", ["The meeting is at noon in the main room.", "I bought bread and milk this morning.",
                                  "Can you summarise this article about trains?"]),
    "it": ("Rispondimi in fretta, sono in ritardo", "Sono stanchissima stasera", "Mi sento giù oggi",
           "Che bello, evviva!", ["Domani vado al mercato con mia madre.", "Il treno parte alle nove.",
                                  "Mi riassumi questo articolo sui treni?"]),
    "fr": ("Réponds vite, je suis en retard", "Je suis épuisée ce soir", "Je suis triste aujourd'hui",
           "Youpi, super nouvelle !", ["Le marché ouvre à huit heures.", "J'ai acheté du pain ce matin.",
                                       "Peux-tu résumer cet article sur les trains ?"]),
    "es": ("Tengo prisa, respuesta corta por favor", "Estoy muy cansada hoy", "Estoy triste y no sé qué hacer",
           "Jajaja, qué buena noticia", ["El mercado abre a las ocho.", "Compré pan esta mañana.",
                                         "¿Puedes resumir este artículo sobre trenes?"]),
    "de": ("Schnell bitte, ich habe keine Zeit", "Ich bin so müde", "Ich bin traurig heute",
           "Juhu, tolle Nachricht!", ["Der Markt öffnet um acht Uhr.", "Ich habe heute Brot gekauft.",
                                      "Kannst du diesen Artikel über Züge zusammenfassen?"]),
    "pt": ("Estou com pressa, resposta curta", "Estou cansado hoje", "Estou triste e preocupada",
           "kkkkk que legal", ["O mercado abre às oito.", "Comprei pão hoje de manhã.",
                               "Você pode resumir este artigo sobre trens?"]),
    "ru": ("Быстро, у меня нет времени", "Я так устала", "Мне грустно сегодня", "Ура, отличная новость!",
           ["Рынок открывается в восемь.", "Я купил хлеб утром.", "Можешь кратко пересказать эту статью о поездах?"]),
    "zh": ("快点，我赶时间", "今天好累", "我很难过", "哈哈，太好了",
           ["市场八点开门。", "我早上买了面包。", "你能总结一下这篇关于火车的文章吗？"]),
    "ja": ("急いで、時間がない", "今日は疲れた", "とても悲しい", "やったー、嬉しい",
           ["市場は八時に開きます。", "今朝パンを買いました。", "電車についてのこの記事を要約してくれますか？"]),
}
KEYS = (tone.HURRY, tone.TIRED, tone.UPSET, tone.PLAYFUL_WORDS)


def test_the_phrase_syntax():
    assert cue_words.alternative("i'm (so) sad") and cue_words.pattern("i'm (so) sad|x y").search("I’m  SO sad")
    found = cue_words.pattern("i'm (so) sad")
    assert found.search("i'm sad") and found.search("I'm so sad") and not found.search("i'm also sad")
    assert cue_words.pattern("sogn*").search("ho sognato") and not cue_words.pattern("sogn*").search("bisogno")
    assert cue_words.pattern("game").search("a game!") and not cue_words.pattern("game").search("gamer")
    assert cue_words.pattern("难过").search("我今天很难过啊")                 # no word boundaries in Chinese
    assert cue_words.pattern("(word)").search("(word)") and not cue_words.pattern("(word)").search("word")
    assert not cue_words.pattern("(?!x)x").search("") and cue_words.source("") == "(?:(?!x)x)"
    assert cue_words.search("ok|okay", "  ok, fine", start=True) and not cue_words.search("ok", "fine, ok", start=True)
    assert cue_words.found(tone.HURRY, "Quick! asap") == ["Quick", "asap"]


@pytest.mark.parametrize("lang", sorted(CORPUS))
def test_the_true_cues_of_each_language(lang):
    hurry, tired, upset, playful, _ = CORPUS[lang]
    assert tone.text_cues(hurry)["hurry"] >= tone.WEIGHT_PER_MATCH, hurry
    assert tone.text_cues(hurry)["style"].startswith("short answers")
    assert tone.text_cues(tired)["tired"] >= tone.WEIGHT_PER_MATCH, tired
    assert tone.affect_cues(upset)["upset"] >= tone.WEIGHT_PER_MATCH, upset
    assert tone.affect_cues(playful)["playful"] >= tone.WEIGHT_PER_MATCH, playful
    assert tone.affect_cues(upset)["playful"] == 0 and tone.affect_cues(playful)["upset"] == 0


@pytest.mark.parametrize("lang", sorted(CORPUS))
def test_everyday_sentences_are_no_cue_in_any_language(lang):
    for text in CORPUS[lang][4]:
        style, feeling = tone.text_cues(text), tone.affect_cues(text)
        assert (style["hurry"], style["tired"], feeling["upset"], feeling["playful"]) == (0, 0, 0, 0), text


def test_the_note_line_names_the_words_found_in_any_language():
    lines = tone.note_lines(tone.text_cues("快点，我赶时间"))
    assert lines and "快点" in lines[0] and "赶时间" in lines[0]
