"""
Presence's reading of the support a person asks for (TODO_PERSONALITY R15.6; engine/domains/everyday/presence/
support_words.py; the self's plan is tested in tests/unit/assistant/personality/test_selfsupport_planner.py):
advice, to be heard (no advice), esteem and tangible help in the nine languages, a negation cancelling a self-put-down,
and a corpus of everyday sentences per language that asks for nothing.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence import cue_words
from engine.domains.everyday.presence.support_words import KINDS, sought_of

# language -> kind -> messages that ask for that support
ASKS = {
    "en": {"advice": ["My boss yelled at me in front of everyone. What should I do?", "Should I call her back?"],
           "no_advice": ["I just need to vent, my boss humiliated me today.", "I don't want advice, just listen."],
           "esteem": ["I'm such a failure, I can't do anything right.", "Am I stupid?"],
           "tangible": ["Can you help me write a message to my sister?", "Remind me to call the vet tomorrow."]},
    "it": {"advice": ["Il mio capo mi ha urlato contro davanti a tutti. Che faccio?", "Secondo te dovrei richiamarla?"],
           "no_advice": ["Non voglio consigli, ho solo bisogno di sfogarmi.", "Fammi sfogare un attimo."],
           "esteem": ["Sono proprio un fallito, non combino mai niente.", "Mi sento inutile."],
           "tangible": ["Mi aiuti a scrivere un messaggio a mia sorella?", "Ricordami di chiamare il veterinario."]},
    "fr": {"advice": ["Mon chef m'a crié dessus. Qu'est-ce que je dois faire ?", "Tu ferais quoi à ma place ?"],
           "no_advice": ["Je ne veux pas de conseils, j'ai juste besoin de vider mon sac.", "Écoute-moi juste."],
           "esteem": ["Je suis nulle, je rate tout.", "Je me sens inutile."],
           "tangible": ["Peux-tu m'aider à écrire un message à ma sœur ?", "Rappelle-moi de téléphoner au vétérinaire."]},
    "es": {"advice": ["Mi jefe me gritó delante de todos. ¿Qué hago?", "¿Qué harías en mi lugar?"],
           "no_advice": ["No quiero consejos, solo necesito desahogarme.", "Solo escúchame, por favor."],
           "esteem": ["Soy un fracaso, todo lo hago mal.", "Me siento inútil."],
           "tangible": ["¿Puedes ayudarme a escribir un mensaje a mi hermana?", "Recuérdame llamar al veterinario."]},
    "de": {"advice": ["Mein Chef hat mich vor allen angeschrien. Was soll ich tun?", "Soll ich sie zurückrufen?"],
           "no_advice": ["Ich will keine Ratschläge, ich muss nur Dampf ablassen.", "Hör mir einfach zu."],
           "esteem": ["Ich bin so dumm, ich mache alles falsch.", "Ich fühle mich nutzlos."],
           "tangible": ["Kannst du mir helfen, eine Nachricht an meine Schwester zu schreiben?",
                        "Erinnere mich morgen an den Tierarzt."]},
    "pt": {"advice": ["O meu chefe gritou comigo à frente de todos. O que devo fazer?", "O que farias no meu lugar?"],
           "no_advice": ["Não quero conselhos, só preciso desabafar.", "Só me ouve, por favor."],
           "esteem": ["Sou um fracasso, faço tudo mal.", "Sinto-me inútil."],
           "tangible": ["Podes ajudar-me a escrever uma mensagem à minha irmã?", "Lembra-me de ligar ao veterinário."]},
    "ru": {"advice": ["Начальник накричал на меня при всех. Что мне делать?", "Что бы ты сделал на моём месте?"],
           "no_advice": ["Мне не нужны советы, мне просто нужно выговориться.", "Просто выслушай меня."],
           "esteem": ["Я неудачник, у меня ничего не получается.", "Я ничего не стою."],
           "tangible": ["Можешь помочь мне написать сообщение сестре?", "Напомни мне позвонить ветеринару."]},
    "zh": {"advice": ["老板当着大家的面骂了我。我该怎么办？", "如果你是我，你会怎么做？"],
           "no_advice": ["我不需要建议，我只是想发泄一下。", "听我说就好。"],
           "esteem": ["我真没用，我什么都做不好。", "我觉得自己很失败。"],
           "tangible": ["你能帮我给我妹妹写条消息吗？", "提醒我明天给兽医打电话。"]},
    "ja": {"advice": ["上司にみんなの前で怒鳴られた。どうしたらいい？", "あなたならどうする？"],
           "no_advice": ["アドバイスはいらない、ただ愚痴りたい。", "聞いてくれるだけでいい。"],
           "esteem": ["私は役立たずだ。何をやってもダメ。", "自分が情けない。"],
           "tangible": ["妹へのメッセージを書いてくれる？", "明日、獣医に電話するのをリマインドして。"]},
}
# language -> everyday sentences that ask for no support (and the negated self-put-down)
NOTHING = {
    "en": ["I bought bread this morning.", "This reminds me of my holidays.", "The film was long but nice.",
           "My teacher gave me a useful piece of advice.", "I'm not stupid, I just forgot."],
    "it": ["Stamattina ho comprato il pane.", "Il professore mi ha dato un consiglio utile.", "Ho visto un film, che bello.",
           "Non sono stupido, l'ho solo dimenticato.", "Sono stanco, mi riposo un po'."],
    "fr": ["J'ai acheté du pain ce matin.", "Le film était long mais beau.", "Mon professeur m'a donné un bon conseil."],
    "es": ["Compré pan esta mañana.", "La película fue larga pero bonita.", "Mi profesor me dio un consejo útil."],
    "de": ["Ich habe heute Brot gekauft.", "Der Film war lang, aber schön.", "Der Markt öffnet um acht Uhr."],
    "pt": ["Comprei pão hoje de manhã.", "O filme foi longo mas bonito.", "O professor deu-me um conselho útil."],
    "ru": ["Я купил хлеб утром.", "Фильм был длинный, но хороший.", "Я не дурак, просто забыл."],
    "zh": ["我早上买了面包。", "我没用过这个软件。", "电影很长但很好看。"],
    "ja": ["今朝パンを買いました。", "映画は長かったけど良かった。", "手紙に書いてあった。"],
}


@pytest.mark.parametrize("lang", sorted(ASKS))
def test_each_kind_is_read_in_every_language(lang):
    for kind, messages in ASKS[lang].items():
        for message in messages:
            assert sought_of(message)[kind], (lang, kind, message)


@pytest.mark.parametrize("lang", sorted(NOTHING))
def test_everyday_sentences_ask_for_nothing(lang):
    for message in NOTHING[lang]:
        assert not any(sought_of(message).values()), (lang, message)


def test_every_catalog_translates_every_list():
    for key in KINDS.values():
        assert set(cue_words.by_language(key)) == {"en", *cue_words.codes()}, key


def test_venting_is_not_an_advice_request_and_a_negation_cancels_a_put_down():
    vent = sought_of("I just need to vent: my boss humiliated me and I'm so useless.")
    assert vent["no_advice"] and vent["esteem"] and not vent["advice"]
    assert sought_of("Non sono un fallito.")["esteem"] is False
    assert sought_of("Sono un fallito.")["esteem"] is True
    assert sought_of("") == {kind: False for kind in KINDS}
