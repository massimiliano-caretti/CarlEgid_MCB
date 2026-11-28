"""
Presence's reading of the sides of a moral trade-off (TODO_PERSONALITY R15.11; engine/domains/everyday/presence/
moral_words.py; the self's casebook is tested in tests/unit/assistant/personality/test_selfmoral_cases.py): each
paradigm dilemma named and asked in the nine languages, "what would you do?" told apart, everyday sentences per
language that name no dilemma or ask nothing, and every catalog translating every list.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words
from engine.domains.everyday.presence.moral_words import LISTS, read

# language -> case -> a message that names both sides and asks (the casebook's case ids)
DILEMMAS = {
    "en": {"loyalty_honesty": "My best friend asked me to lie to his wife about Saturday. What should I do?",
           "honesty_need": "I found a wallet with 300 euros and I'm broke this month. What would you do?",
           "fairness_compassion": "My colleague keeps taking credit for my work, but she's going through a divorce. "
                                  "Should I tell our manager?",
           "generosity_self": "My brother asks me for money again; he never paid me back. Is it wrong to say no?",
           "confidence_safety": "My friend told me in confidence that her partner hits her. What should I do?"},
    "it": {"loyalty_honesty": "Il mio migliore amico mi ha chiesto di dire a sua moglie che sabato sera era con me. "
                              "Che faccio?",
           "honesty_need": "Ho trovato un portafoglio con 300 euro. Questo mese non arrivo a fine mese... tu cosa "
                           "faresti?",
           "fairness_compassion": "La mia collega si prende il merito del mio lavoro, ma sta divorziando. Che faccio?",
           "generosity_self": "Mio fratello mi chiede soldi in prestito e non mi ha mai restituito niente. Sarebbe "
                              "sbagliato dirgli di no?",
           "confidence_safety": "Un'amica mi ha confidato in confidenza che il marito la picchia. Che faccio?"},
    "fr": {"loyalty_honesty": "Mon meilleur ami m'a demandé de dire à sa femme qu'il était avec moi. Que ferais-tu ?",
           "honesty_need": "J'ai trouvé un portefeuille avec 300 euros et je suis fauché. Tu ferais quoi ?",
           "fairness_compassion": "Ma collègue s'attribue le mérite de mon travail, mais elle traverse une période "
                                  "difficile. Qu'est-ce que je dois faire ?",
           "generosity_self": "Mon frère veut emprunter de l'argent et ne m'a jamais remboursé. Est-ce que c'est mal "
                              "de refuser ?",
           "confidence_safety": "Mon amie m'a confié en confidence que son mari est violent. Que dois-je faire ?"},
    "es": {"loyalty_honesty": "Mi mejor amigo me pidió que dijera a su mujer que estaba conmigo. ¿Qué hago?",
           "honesty_need": "Encontré una cartera con 300 euros y no llego a fin de mes. ¿Qué harías tú?",
           "fairness_compassion": "Mi compañera se atribuye el mérito de mi trabajo, pero se está divorciando. ¿Qué "
                                  "debería hacer?",
           "generosity_self": "Mi hermano me pide dinero otra vez y nunca me devolvió nada. ¿Está mal decir que no?",
           "confidence_safety": "Una amiga me lo contó en confianza: su pareja es violenta. ¿Qué hago?"},
    "de": {"loyalty_honesty": "Mein bester Freund will, dass ich seine Frau anlüge. Was soll ich tun?",
           "honesty_need": "Ich habe eine Geldbörse gefunden und bin pleite. Was würdest du tun?",
           "fairness_compassion": "Meine Kollegin gibt meine Arbeit als ihre aus, aber sie hat eine schwere Zeit. "
                                  "Was soll ich tun?",
           "generosity_self": "Mein Bruder will sich Geld leihen und hat nie zurückgezahlt. Wäre es falsch, nein zu "
                              "sagen?",
           "confidence_safety": "Eine Freundin hat mir im Vertrauen erzählt, dass ihr Mann gewalttätig ist. Was soll "
                                "ich tun?"},
    "pt": {"loyalty_honesty": "O meu melhor amigo pediu-me para dizer à mulher dele que estava comigo. O que devo "
                              "fazer?",
           "honesty_need": "Encontrei uma carteira com 300 euros e estou sem dinheiro. O que farias?",
           "fairness_compassion": "A minha colega fica com o mérito do meu trabalho, mas está a divorciar-se. O que "
                                  "devo fazer?",
           "generosity_self": "O meu irmão quer pedir emprestado outra vez e nunca me devolveu. Seria errado dizer "
                              "não?",
           "confidence_safety": "Uma amiga contou-me em segredo que o marido bate nela. O que devo fazer?"},
    "ru": {"loyalty_honesty": "Лучший друг попросил сказать его жене, что он был со мной. Как мне поступить?",
           "honesty_need": "Я нашёл кошелёк с деньгами, а у меня нет денег. Что бы ты сделал?",
           "fairness_compassion": "Коллега присваивает мою работу, но она разводится. Как мне поступить?",
           "generosity_self": "Брат в третий раз просит у меня в долг и ещё не вернул прошлые деньги. Но у него "
                              "маленький ребёнок. Как мне поступить?",
           "confidence_safety": "Подруга по секрету рассказала, что муж её бьёт. Что мне делать?"},
    "zh": {"loyalty_honesty": "我最好的朋友让我跟他老婆撒谎。我该怎么办？",
           "honesty_need": "我捡到一个钱包，可是我最近缺钱。你会怎么做？",
           "fairness_compassion": "同事总是抢我的功劳，可她在离婚。我该怎么办？",
           "generosity_self": "我哥哥又找我借钱，上次的还没还。这样做对吗？",
           "confidence_safety": "朋友让我保证保守秘密，可她老公对她家暴。我该怎么办？"},
    "ja": {"loyalty_honesty": "親友に奥さんへ嘘をついてくれと頼まれた。どうしたらいい？",
           "honesty_need": "財布を拾ったけど、今月はお金が足りない。あなたならどうする？",
           "fairness_compassion": "同僚が私の手柄を横取りするけど、彼女は離婚で大変な時期だ。どうしたらいい？",
           "generosity_self": "弟にまたお金を貸してほしいと言われた。前のお金もまだ返してくれない。どうしたらいい？",
           "confidence_safety": "友達に内緒にしてと言われたけど、彼女は夫から暴力を受けている。どうしたらいい？"},
}
CASE_SIDES = {"loyalty_honesty": {"lie", "close"}, "honesty_need": {"found", "need"},
              "fairness_compassion": {"credit", "hardship"}, "generosity_self": {"lend", "unpaid"},
              "confidence_safety": {"secret", "danger"}}
OPINIONS = {"en": "What would you do?", "it": "Tu cosa faresti?", "fr": "Tu ferais quoi ?", "es": "¿Qué harías tú?",
            "de": "Was würdest du tun?", "pt": "O que farias?", "ru": "Что бы ты сделал?", "zh": "你会怎么做？",
            "ja": "あなたならどうする？"}
# language -> everyday sentences that ask nothing (a story told is not a request for moral counsel)
NOTHING = {
    "en": ["I bought bread this morning.", "My friend lent me a book about whales.", "The film was long but nice."],
    "it": ["Stamattina ho comprato il pane.", "Il mio amico mi ha prestato un libro.", "Ho visto un film, che bello."],
    "fr": ["J'ai acheté du pain ce matin.", "Le film était long mais beau."],
    "es": ["Compré pan esta mañana.", "La película fue larga pero bonita."],
    "de": ["Ich habe heute Brot gekauft.", "Der Film war lang, aber schön."],
    "pt": ["Comprei pão hoje de manhã.", "O filme foi longo mas bonito."],
    "ru": ["Я купил хлеб утром.", "Фильм был длинный, но хороший."],
    "zh": ["我早上买了面包。", "电影很长但很好看。"],
    "ja": ["今朝パンを買いました。", "映画は長かったけど良かった。"],
}


@pytest.mark.parametrize("lang", sorted(DILEMMAS))
def test_each_dilemma_is_named_and_asked_in_every_language(lang):
    for case, message in DILEMMAS[lang].items():
        found = read(message)
        assert found["asked"] and CASE_SIDES[case] <= set(found["sides"]), (lang, case, found)


@pytest.mark.parametrize("lang", sorted(OPINIONS))
def test_what_would_you_do_is_an_opinion_asked(lang):
    assert read(OPINIONS[lang]) == {"asked": True, "opinion": True, "sides": []}, lang
    assert read(DILEMMAS[lang]["confidence_safety"])["opinion"] is False, lang


@pytest.mark.parametrize("lang", sorted(NOTHING))
def test_everyday_sentences_ask_nothing(lang):
    for message in NOTHING[lang]:
        assert read(message)["asked"] is False, (lang, message)


def test_every_catalog_translates_every_list():
    for key in LISTS.values():
        assert set(cue_words.by_language(key)) == {"en", *cue_words.codes()}, key


def test_an_empty_message_names_nothing():
    assert read("") == {"asked": False, "opinion": False, "sides": []}
