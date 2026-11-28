"""
The causes of a person's feelings read from their words (TODO_PERSONALITY R16.6; engine/domains/everyday/presence/
emotion_causes.py; the self's side in tests/unit/assistant/personality/test_selfemotion_understanding.py):

  - every cue in the nine languages (English and the 8 catalogs): a desire got or missed, a reminder, calm words, mixed
    feelings in so many words, a belief and a worry resting on a belief, the outcomes reported;
  - the false-positive corpus: everyday sentences in every language give nothing; a question is no report; a negation
    cancels calm words ("non sto bene", "大丈夫じゃない");
  - wishes: for it, against it (a WISH_NOT phrase or a negation in the wished clause), the clause cut at the comma;
    the negation near a word of the report.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words, emotion_causes

LANGS = ("en", "it", "fr", "es", "de", "pt", "ru", "zh", "ja")

# language -> {cue: [sentences that hold it]}; "hidden": a bad outcome then calm words (no distress word)
CASES = {
    "en": {"met": ["It's just what I wanted!"], "missed": ["I was really hoping to get that role."],
           "reminder": ["This song reminds me of my grandmother."], "hidden": ["I failed the exam. But it's fine, whatever."],
           "mixed": ["It's bittersweet, my best friend is moving to Canada."],
           "fear": ["I'm afraid that Marco is angry with me."]},
    "it": {"met": ["È proprio quello che volevo!"], "missed": ["Ci tenevo tanto a quel ruolo."],
           "reminder": ["Oggi fa un anno che è morto mio nonno."],
           "hidden": ["Il mio esame è andato male. Ma non importa, va bene così."],
           "mixed": ["Ho sentimenti contrastanti, la mia migliore amica si trasferisce in Canada."],
           "fear": ["Temo che Marco sia arrabbiato con me."]},
    "fr": {"met": ["C'est exactement ce que je voulais !"], "missed": ["J'espérais vraiment avoir ce rôle."],
           "reminder": ["Ça fait un an aujourd'hui que mon père est parti."],
           "hidden": ["J'ai raté mon examen. C'est pas grave, je vais bien."],
           "mixed": ["J'ai des sentiments mitigés, ma meilleure amie part au Canada."],
           "fear": ["J'ai peur que Marc soit fâché contre moi."]},
    "es": {"met": ["¡Es justo lo que quería!"], "missed": ["Me hacía mucha ilusión ese papel."],
           "reminder": ["Hoy hace un año que murió mi abuelo."],
           "hidden": ["Me suspendieron el examen. No pasa nada, estoy bien."],
           "mixed": ["Tengo sentimientos encontrados, mi mejor amiga se muda a Canadá."],
           "fear": ["Me temo que Marcos está enfadado conmigo."]},
    "de": {"met": ["Das ist genau das, was ich wollte!"], "missed": ["Ich hatte so gehofft, die Rolle zu bekommen."],
           "reminder": ["Heute vor einem Jahr ist mein Vater gestorben."],
           "hidden": ["Meine Prüfung lief schlecht. Ist egal, mir geht es gut."],
           "mixed": ["Ich habe gemischte Gefühle, meine beste Freundin zieht nach Kanada."],
           "fear": ["Ich habe Angst, dass Markus sauer auf mich ist."]},
    "pt": {"met": ["É exatamente o que eu queria!"], "missed": ["Eu queria tanto aquele papel."],
           "reminder": ["Hoje fez um ano que o meu pai partiu."],
           "hidden": ["Eu reprovei no exame. Tudo bem, não faz mal."],
           "mixed": ["Tenho sentimentos contraditórios, a minha melhor amiga vai morar no Canadá."],
           "fear": ["Tenho medo que o Marcos esteja chateado comigo."]},
    "ru": {"met": ["Это именно то, что я хотел!"], "missed": ["Я так хотела получить эту роль."],
           "reminder": ["Сегодня ровно год, как умер мой отец."],
           "hidden": ["Мой экзамен прошёл плохо. Ничего страшного, я в порядке."],
           "mixed": ["У меня смешанные чувства, моя лучшая подруга переезжает в Канаду."],
           "fear": ["Я боюсь, что Марк на меня обиделся."]},
    "zh": {"met": ["这正是我想要的！"], "missed": ["我那么期待这个角色。"], "reminder": ["一年前的今天，我的爷爷走了。"],
           "hidden": ["我没考好。没关系，我没事。"], "mixed": ["我现在五味杂陈，我最好的朋友要搬去加拿大了。"],
           "fear": ["我担心小马在生我的气。"]},
    "ja": {"met": ["まさに欲しかったものだ！"], "missed": ["その役をすごく楽しみにしていたのに。"],
           "reminder": ["今日は祖父の命日だ。"], "hidden": ["試験に落ちた。でも大丈夫。"],
           "mixed": ["複雑な気持ちだ。親友がカナダに引っ越す。"],
           "fear": ["マルコが怒っているんじゃないかと心配だ。"]},
}

# everyday sentences that are none of the cues (the false-positive corpus)
PLAIN = {
    "en": ["I bought bread and milk.", "The meeting is at three in room B.", "Remind me to call the dentist.",
           "Is everything fine?", "The weather is mild today."],
    "it": ["Ho comprato il pane e il latte.", "La riunione è alle tre.", "Ricordami di chiamare il dentista.",
           "Tutto bene?", "Oggi il tempo è mite."],
    "fr": ["J'ai acheté du pain et du lait.", "La réunion est à trois heures.", "Rappelle-moi d'appeler le dentiste.",
           "Tout va bien ?", "Il fait doux aujourd'hui."],
    "es": ["Compré pan y leche.", "La reunión es a las tres.", "Recuérdame llamar al dentista.", "¿Todo bien?",
           "Hoy el tiempo es templado."],
    "de": ["Ich habe Brot und Milch gekauft.", "Das Meeting ist um drei.", "Erinnere mich, den Zahnarzt anzurufen.",
           "Alles gut?", "Heute ist es mild."],
    "pt": ["Comprei pão e leite.", "A reunião é às três.", "Lembra-me de ligar ao dentista.", "Tudo bem?",
           "Hoje o tempo está ameno."],
    "ru": ["Я купил хлеб и молоко.", "Встреча в три часа.", "Напомни мне позвонить стоматологу.", "Всё хорошо?",
           "Сегодня тепло."],
    "zh": ["我买了面包和牛奶。", "会议在三点。", "提醒我给牙医打电话。", "一切都好吗？", "今天天气很暖和。"],
    "ja": ["パンと牛乳を買った。", "会議は三時です。", "歯医者に電話するのを思い出させて？", "元気？", "今日は暖かい。"],
}


def test_every_language_has_its_own_phrases_in_the_catalogs():
    for key in (emotion_causes.DESIRE_MET, emotion_causes.DESIRE_MISSED, emotion_causes.WISH, emotion_causes.WISH_NOT,
                emotion_causes.REMINDER, emotion_causes.CALM, emotion_causes.MIXED, emotion_causes.BELIEF,
                emotion_causes.FEAR):
        assert set(cue_words.by_language(key)) == {"en", *cue_words.codes()}, key[:40]


@pytest.mark.parametrize("lang", LANGS)
def test_each_cue_in_every_language(lang):
    cases = CASES[lang]
    for text in cases["met"]:
        assert emotion_causes.causes_of(text)["desire"] == "met", (lang, text)
    for text in cases["missed"]:
        assert emotion_causes.causes_of(text)["desire"] == "missed", (lang, text)
    for text in cases["reminder"]:
        assert emotion_causes.causes_of(text)["reminder"], (lang, text)
    for text in cases["hidden"]:
        found = emotion_causes.causes_of(text)
        assert found["calm"] and found["bad"] == 1 and found["good"] == 0, (lang, text, found)
    for text in cases["mixed"]:
        assert emotion_causes.causes_of(text)["mixed"], (lang, text)
    for text in cases["fear"]:
        assert emotion_causes.causes_of(text)["fear"], (lang, text)


@pytest.mark.parametrize("lang", LANGS)
def test_the_false_positive_corpus_gives_nothing(lang):
    for text in PLAIN[lang]:
        found = emotion_causes.causes_of(text)
        assert not any(found[name] for name in ("desire", "reminder", "calm", "mixed", "belief", "fear", "good", "bad",
                                                "loss")), (lang, text, found)


def test_a_negation_cancels_calm_words_and_a_question_is_no_report():
    for text in ("Non sto bene.", "I'm not fine.", "大丈夫じゃない。", "No estoy bien."):
        assert not emotion_causes.causes_of(text)["calm"], text
    assert not emotion_causes.causes_of("Va tutto bene?")["calm"]
    both = emotion_causes.causes_of("I passed the exam! But my dog died yesterday.")
    assert (both["good"], both["bad"], both["loss"]) == (1, 1, True)
    assert emotion_causes.causes_of("Ho passato l'esame ma il mio cane è morto.")["good"] == 1    # one sentence
    assert emotion_causes.causes_of("Non è andata bene.")["good"] == 0                           # negated
    hoped = emotion_causes.causes_of("I was hoping for a yes, and they said yes!")
    assert hoped["desire"] == "met"                                    # hoping + the good outcome: got it


def test_wishes_for_and_against_and_the_negation_near_the_report():
    assert emotion_causes.wish_of("Spero che annullino la partita domani, non ho voglia di giocare.") == 1
    assert emotion_causes.wish_of("Spero che non annullino la partita.") == -1
    assert emotion_causes.wish_of("I hope they don't cancel the concert.") == -1
    assert emotion_causes.wish_of("Ich hoffe, dass das Spiel nicht abgesagt wird.") == -1
    assert emotion_causes.wish_of("Ojalá no llueva mañana.") == -1
    assert emotion_causes.wish_of("希望明天不要下雨。") == -1
    assert emotion_causes.wish_of("I hope it snows tomorrow.") == 1
    assert emotion_causes.wish_of("The match is tomorrow.") == 0
    assert "hope" not in emotion_causes.stripped("I hope it snows tomorrow.")
    report = "They didn't cancel the concert."
    assert emotion_causes.negated_at(report, report.index("cancel"))
    assert not emotion_causes.negated_at("They cancelled the concert.", 5)
    assert emotion_causes.negated_at("Das Spiel wurde nicht abgesagt.", len("Das Spiel wurde nicht "))
    assert emotion_causes.negated_at("比赛没有取消。", 2) and not emotion_causes.negated_at("比赛取消了。", 2)
