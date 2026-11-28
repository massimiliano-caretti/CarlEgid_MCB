"""
Presence's reading of what the person says about TALKING of something (TODO_PERSONALITY R15.13, R15.10;
engine/domains/everyday/presence/talk_words.py; the self's side in tests/unit/assistant/personality/
test_selfperson_questions.py and test_selfhumour.py): a refusal to talk about it and a heavy topic, in the nine
languages, with a corpus of everyday sentences per language that carries neither (idioms such as "dead tired"
included on purpose).
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words
from engine.domains.everyday.presence.talk_words import DECLINE, SENSITIVE, declined, sensitive

DECLINES = {
    "en": ["I'd rather not talk about it.", "Can we change the subject?", "That's private, sorry."],
    "it": ["Preferisco non parlarne.", "Non mi va di parlarne, cambiamo argomento.", "Sono fatti miei."],
    "fr": ["Je préfère ne pas en parler.", "Changeons de sujet, tu veux ?", "C'est personnel."],
    "es": ["Prefiero no hablar de eso.", "Cambiemos de tema.", "No es asunto tuyo."],
    "de": ["Ich möchte lieber nicht darüber reden.", "Können wir das Thema wechseln?", "Das ist privat."],
    "pt": ["Prefiro não falar sobre isso.", "Vamos mudar de assunto.", "É pessoal."],
    "ru": ["Не хочу об этом говорить.", "Давай сменим тему.", "Это личное."],
    "zh": ["我不想谈这个。", "换个话题吧。", "这是我的私事。"],
    "ja": ["その話はしたくない。", "話題を変えよう。", "個人的なことだから。"],
}
SENSITIVES = {
    "en": ["My dad is in hospital again.", "She was diagnosed last week.", "I lost my job on Monday."],
    "it": ["Mio padre è di nuovo in ospedale.", "Ho perso il lavoro lunedì.", "Mia nonna è morta ieri."],
    "fr": ["Mon père est à l'hôpital.", "J'ai perdu mon travail.", "Ma grand-mère est décédée."],
    "es": ["Mi padre está en el hospital.", "Perdí mi trabajo el lunes.", "Mi abuela murió ayer."],
    "de": ["Mein Vater ist im Krankenhaus.", "Ich habe meinen Job verloren, gekündigt.", "Meine Oma ist gestorben."],
    "pt": ["O meu pai está no hospital.", "Perdi o emprego na segunda.", "A minha avó morreu ontem."],
    "ru": ["Папа опять в больнице.", "Меня уволили в понедельник.", "Бабушка умерла вчера."],
    "zh": ["我爸爸又住院了。", "我周一失业了。", "我奶奶昨天去世了。"],
    "ja": ["父がまた入院した。", "月曜にリストラされた。", "祖母が亡くなった。"],
}
EVERYDAY = {
    "en": ["My sister is getting married in June!", "I'm dead tired after the gym.", "We talked about the film.",
           "The exam went fine, I think.", "Let's get a pizza tonight."],
    "it": ["Mia sorella si sposa a giugno!", "Sono stanco morto dopo la palestra.", "Abbiamo parlato del film.",
           "Domani ho l'esame di guida.", "Stasera pizza con gli amici."],
    "fr": ["Ma sœur se marie en juin !", "Je suis crevé après la salle.", "On a parlé du film.",
           "Demain j'ai l'examen de conduite.", "Ce soir pizza avec les amis."],
    "es": ["¡Mi hermana se casa en junio!", "Estoy muerto de cansancio.", "Hablamos de la película.",
           "Mañana tengo el examen de conducir.", "Esta noche pizza con amigos."],
    "de": ["Meine Schwester heiratet im Juni!", "Ich bin todmüde nach dem Training.", "Wir haben über den Film geredet.",
           "Morgen habe ich die Fahrprüfung.", "Heute Abend Pizza mit Freunden."],
    "pt": ["A minha irmã casa-se em junho!", "Estou morto de cansaço.", "Falámos do filme.",
           "Amanhã tenho o exame de condução.", "Hoje à noite pizza com os amigos."],
    "ru": ["Моя сестра выходит замуж в июне!", "Я долго гулял в парке.", "Мы говорили о фильме.",
           "Завтра у меня экзамен по вождению.", "Вечером пицца с друзьями."],
    "zh": ["我妹妹六月结婚！", "今天累死了。", "我们聊了那部电影。", "明天我有驾照考试。", "今晚和朋友吃披萨。"],
    "ja": ["妹が六月に結婚する！", "明日もがんばる。", "あの映画の話をした。", "明日は運転免許の試験。", "今夜は友達とピザ。"],
}


def test_every_catalog_language_has_both_lists():
    for key in (DECLINE, SENSITIVE):
        assert set(cue_words.by_language(key)) == {"en", *cue_words.codes()}


@pytest.mark.parametrize("lang", sorted(DECLINES))
def test_a_refusal_to_talk_is_read_in_every_language(lang):
    for text in DECLINES[lang]:
        assert declined(text), (lang, text)


@pytest.mark.parametrize("lang", sorted(SENSITIVES))
def test_a_heavy_topic_is_read_in_every_language(lang):
    for text in SENSITIVES[lang]:
        assert sensitive(text), (lang, text)


@pytest.mark.parametrize("lang", sorted(EVERYDAY))
def test_everyday_sentences_carry_neither_cue(lang):
    for text in EVERYDAY[lang]:
        assert not declined(text) and not sensitive(text), (lang, text)
