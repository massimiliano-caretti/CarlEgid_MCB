"""
Presence's reading of what the person says about blame (TODO_PERSONALITY R16.9; engine/domains/everyday/presence/
judgement_words.py; the self's judgement is tested in tests/unit/assistant/personality/test_selfjudgement.py): a check
the self skipped, "not your fault", their own self-blame in the nine languages, negations of the self-blame (before
the phrase, and the Chinese / Japanese forms), and everyday sentences per language that say none of them.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words
from engine.domains.everyday.presence.judgement_words import KINDS, read

# language -> kind -> messages that say it
SAYS = {
    "en": {"skipped": ["That's wrong, you didn't even check.", "You should have checked the timetable."],
           "excused": ["It's wrong, but it's not your fault.", "You couldn't have known that."],
           "self_blame": ["I deleted it by accident, it's my fault.", "I blame myself for that."]},
    "it": {"skipped": ["È sbagliato, non hai neanche controllato.", "Potevi controllare l'orario."],
           "excused": ["È sbagliato, ma non è colpa tua.", "Non potevi saperlo."],
           "self_blame": ["L'ho cancellato per sbaglio, è colpa mia.", "Per colpa mia abbiamo perso il treno."]},
    "fr": {"skipped": ["C'est faux, tu n'as pas vérifié.", "Tu aurais dû vérifier l'horaire."],
           "excused": ["C'est faux, mais ce n'est pas ta faute.", "Tu ne pouvais pas savoir."],
           "self_blame": ["Je l'ai effacé par erreur, c'est ma faute.", "Je m'en veux tellement."]},
    "es": {"skipped": ["Está mal, no lo comprobaste.", "Deberías haberlo comprobado."],
           "excused": ["Está mal, pero no es tu culpa.", "No podías saberlo."],
           "self_blame": ["Lo borré sin querer, es mi culpa.", "Fue mi culpa, lo siento."]},
    "de": {"skipped": ["Das ist falsch, du hast nicht nachgesehen.", "Du hättest es prüfen sollen."],
           "excused": ["Das ist falsch, aber nicht deine Schuld.", "Das konntest du nicht wissen."],
           "self_blame": ["Ich habe es aus Versehen gelöscht, meine Schuld.", "Ich bin schuld daran."]},
    "pt": {"skipped": ["Está errado, você não verificou.", "Devia ter verificado o horário."],
           "excused": ["Está errado, mas não é culpa sua.", "Você não tinha como saber."],
           "self_blame": ["Apaguei sem querer, a culpa é minha, foi minha culpa.", "Por minha culpa perdemos o comboio."]},
    "ru": {"skipped": ["Это неверно, ты даже не проверил.", "Надо было проверить расписание."],
           "excused": ["Это неверно, но это не твоя вина.", "Ты не мог знать."],
           "self_blame": ["Я случайно удалил файл, это моя вина.", "Из-за меня мы опоздали."]},
    "zh": {"skipped": ["不对，你没查。", "你应该查一下时间表。"],
           "excused": ["不对，但不是你的错。", "你不可能知道。"],
           "self_blame": ["我不小心删了文件，是我的错。", "都怪我。"]},
    "ja": {"skipped": ["違うよ、確認しなかったでしょ。", "確認すべきだった。"],
           "excused": ["違うけど、あなたのせいじゃない。", "知りようがなかったよ。"],
           "self_blame": ["うっかり消しちゃった、私のせいだ。", "自分のせいだと思う。"]},
}
# language -> everyday sentences that say none of them, and negated self-blame
NOTHING = {
    "en": ["I bought bread this morning.", "I checked the train times myself.", "It's not my fault, the bus was late.",
           "The film was long but nice."],
    "it": ["Stamattina ho comprato il pane.", "Ho controllato io gli orari.", "Non è colpa mia, il bus era in ritardo."],
    "fr": ["J'ai acheté du pain ce matin.", "J'ai vérifié les horaires moi-même.", "Ce n'est pas ma faute."],
    "es": ["Compré pan esta mañana.", "Yo comprobé los horarios.", "No es mi culpa, el autobús llegó tarde."],
    "de": ["Ich habe heute Brot gekauft.", "Ich habe die Zeiten selbst geprüft.", "Das ist nicht meine Schuld."],
    "pt": ["Comprei pão hoje de manhã.", "Eu verifiquei os horários.", "Não é minha culpa, o autocarro atrasou."],
    "ru": ["Я купил хлеб утром.", "Я сам проверил расписание.", "Фильм был длинный, но хороший."],
    "zh": ["我早上买了面包。", "这不是我的错，公交车晚了。", "电影很长但很好看。"],
    "ja": ["今朝パンを買いました。", "私のせいじゃないよ、バスが遅れた。", "映画は長かったけど良かった。"],
}


@pytest.mark.parametrize("lang", sorted(SAYS))
def test_each_kind_is_read_in_every_language(lang):
    for kind, messages in SAYS[lang].items():
        for message in messages:
            assert read(message)[kind], (lang, kind, message)


@pytest.mark.parametrize("lang", sorted(NOTHING))
def test_everyday_sentences_and_negated_self_blame_say_nothing(lang):
    for message in NOTHING[lang]:
        assert not any(read(message).values()), (lang, message)


def test_every_catalog_translates_every_list():
    for key in KINDS.values():
        assert set(cue_words.by_language(key)) == {"en", *cue_words.codes()}, key


def test_an_empty_message_says_nothing():
    assert read("") == {kind: False for kind in KINDS}
