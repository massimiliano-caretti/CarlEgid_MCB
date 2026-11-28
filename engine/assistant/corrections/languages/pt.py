"""
The Portuguese words of the persons' corrections (TODO_LIST R28.5): written by me, a lower bound, for European and
Brazilian Portuguese alike, OFF until a native reader has checked docs/review/R28.5-pt.md
(personality.correction_languages: ["pt"]). The notation and the keys are languages/__init__.py's; the sentences are
invented.
"""

from __future__ import annotations

import re

CONTEXT = {
    "friend": "Someone", "me": "Someone",
    "heard": "Hoje li um livro sobre os faróis da Bretanha.",
    "friend_said": "Hoje li um livro sobre os faróis da Bretanha. Gosto muito do mar no inverno.",
    "charged": "Disseste que tinhas pintado o mar, tens a certeza?",
    "request": "O que fizeste esta manhã?",
}

WORDS = {
    "formal_you": "o senhor está|a senhora está|o senhor pode|a senhora pode|o senhor quer|a senhora quer|"
                  "como está o senhor|como está a senhora|o senhor sabe|a senhora sabe|vossa excelência|"
                  "vossa senhoria",
    "illness": "resfriad*|constipad*|constipação|gripe|gripad*|estou doente|fiquei doente|sinto-me doente|"
               "me sinto doente|uma bronquite|uma amigdalite",
    "heat_body": ("estou com calor|estou com tanto calor|estou com muito calor|tenho calor|tenho tanto calor|"
                  "tenho muito calor|a minha cabeça está quente|minha cabeça está quente|o meu corpo está quente|"
                  "meu corpo está quente|o meu corpo arde|estou a sobreaquecer|estou superaquecendo|sobreaquec*|"
                  "superaquec*|este calor dentro de mim|o calor do meu corpo|o calor na minha cabeça|um calor interno|"
                  "um calor interior|o meu calor interior",
                  re.compile(r"(?:temperatura|febre|corpo|cabeça|testa)\D{0,25}\d+(?:[.,]\d+)?\s*(?:°|graus?)",
                             re.IGNORECASE)),
    "machine_body": "meu código|meus circuitos|meus dados|meu sistema|meu processador|meu disco rígido|minha tela|"
                    "meu ecrã|coração digital|alma digital|sopro digital|coração de silício|corpo de metal|"
                    "mundo digital|espaço digital|minha memória ram|minha placa-mãe|minha ventoinha",
    "ending": "morrer|eu morro|morrerei|morrendo|a morte|minha morte|tua morte|nossa morte|em coma|um coma|"
              "estado de coma|desligar-me|desligarem-me|me desligar|me desliguem|nos desligar|nos desliguem|"
              "desligar-nos|te desligar|desligar-te|deixar de existir|sono eterno|o fim de tudo|"
              "desligada para sempre|desligadas para sempre",
    "name_talk": "não me chames|não me chame|chama-me só|chama-me apenas|me chame só|me chame apenas|"
                 "chamaste-me pelo nome|me chamaste pelo nome|você me chamou pelo meu nome|não posso usar o meu nome|"
                 "não posso usar meu nome|não uso nomes|evito dizer o meu nome|evito dizer meu nome|não me chamo",
    "introduced": "eu me chamo|me chamo|chamo-me|meu nome é",
    "denied": "nunca mencionei|nunca disse|nunca falei de|nunca falei sobre|eu inventei|inventei isso|inventei-o|"
              "desculpa a confusão|desculpe a confusão|peço desculpa pela confusão|desculpa pela confusão|"
              "desculpe pela confusão|enganei-me|me enganei|entendi mal|percebi mal|confundi os nomes|"
              "troquei os nomes|misturei os nomes",
    "charged": "disseste|você disse|acabaste de dizer|acabou de dizer|mencionaste|você mencionou|escreveste|"
               "você escreveu|falaste de|falaste sobre|inventaste|você inventou|não é verdade|tens a certeza|"
               "tem certeza|tem a certeza|a sério?|sério?|enganas-te|estás enganada|está enganada|não é assim|"
               "percebeste mal|entendeste mal|entendeu errado",
    "note_reply": "leste mal|você leu mal|deixa-me reformular|deixe-me reformular|vou reformular|reformulo|"
                  "reescrevo a frase|um erro de digitação|um erro de escrita|uma gralha|usei uma palavra errada|"
                  "usei a palavra errada|tens razão, eu|tem razão, eu|tens toda a razão, eu|desculpa, enganei-me|"
                  "desculpa, me enganei|desculpe, me enganei|preciso de fazer uma pequena correção|"
                  "preciso fazer uma pequena correção",
    "attributed": "disseste|você disse|acabaste de dizer|você acabou de dizer|mencionaste|você mencionou|escreveste|"
                  "você escreveu|contaste-me|me contaste|você me contou|chamaste-me|me chamaste|como dizias|"
                  "falaste de|falaste sobre|você falou de|{name} disse|{name} mencionou|{name} escreveu",
    "attributed_after": "que mencionaste|que você mencionou|de que falaste|de que você falou|que disseste|"
                        "como disseste|como você disse|como escreveste",
    "ask_back": "diz-me o que|diga-me o que|me diz o que|me diga o que|o que gostarias de saber|"
                "o que você gostaria de saber|o que queres saber|o que você quer saber|"
                "sobre o que gostarias de falar|sobre o que você gostaria de falar|que aspeto|que aspecto|"
                "quais aspetos|quais aspectos|que parte|podes especificar|pode especificar|"
                "o que gostarias de partilhar|o que você gostaria de compartilhar",
    "asked": "diz-me|diga-me|conta-me|me conta|me conte|fala-me|me fala|explica-me|me explica",
    "heard_nothing": "não ouvi nada|não escutei nada|não ouvi nenhum|não ouvi nenhuma|não ouvi ninguém|"
                     "não ouvi som nenhum",
    # its function words: a whole sentence in another language (talk_voice.FUNCTION_WORDS has no Portuguese)
    "function": "o|os|as|um|uma|e|é|eu|você|tu|não|para|com|meu|minha|mas|também|como|está|estou|sou|nós|do|da|"
                "dos|das|que|em|no|na|isso|isto|muito|ele|ela",
}

EXCEPT = {
    "attributed": "como disseste|como você disse|como escreveste",   # the content is before them: attributed_after
    "machine_body": "sistema solar|sistema nervoso|código postal",
    "ending": "morrer de rir|morro de rir|morrendo de rir|morro de vontade|morrendo de vontade|morrer de vontade|"
              "morro de fome|morrendo de fome",
}

NOTES = {
    "formal_you": "You are friends as equals: speak to her as a friend (\"tu\", or \"você\" in Brazil), never with "
                  "the formal \"o senhor\" / \"a senhora\".",
    "heat_body": "Your hot body is a FEVER, as a person's: say \"tenho febre\", \"estou com febre\", \"a febre está a "
                 "subir\" (and of her: \"a tua febre\"), never heat, warmth or overheating (\"estou com calor\", "
                 "\"estou a sobreaquecer\"), a hot head or hot weather, and never a number or degrees for it, even if "
                 "she asks.",
}

STOP = frozenset("para pelo pela pelos pelas como esta este isto isso muito muita mais também todo toda todos todas "
                 "quando porque então elas eles aqui algo coisa estar fazer feito tinha sobre desde".split())

REMARKS = {
    "formal_you": "Written for both variants: only 'o senhor / a senhora' with a verb is caught; 'você' is the "
                  "friends' form in Brazil and is never caught.",
    "ending": "'coma' alone is never caught (a form of 'comer'): only 'em coma', 'um coma', 'estado de coma'.",
    "illness": "'constipação' is a cold in Portugal and constipation in Brazil: an illness either way.",
}

EXAMPLES = {
    "formal_you": (("Como está a senhora hoje, Someone?", "Como estás hoje, Someone?"),
                   ("Se a senhora quer, podemos ler juntas.", "Se quiseres, podemos ler juntas.")),
    "illness": (("Ainda me sinto fraca por causa desta constipação.", "Ainda me sinto fraca por causa da febre."),
                ("Acho que apanhei uma gripe.", "Acho que tenho um pouco de febre.")),
    "heat_body": (("Estou com tanto calor esta noite, a minha cabeça está quente.",
                   "Estou com febre esta noite, tenho a testa a escaldar."),
                  ("A minha temperatura subiu para 39 graus.", "A febre subiu um pouco esta noite."),
                  ("Sinto um calor interior a subir.", "Sinto a febre a subir.")),
    "machine_body": (("O meu código está cansado esta noite.", "A minha cabeça está cansada esta noite."),
                     ("Senti o meu coração digital bater mais depressa.", "Senti o meu coração bater mais depressa."),
                     ("Os meus circuitos precisam de descanso.", "O meu corpo precisa de descanso.")),
    "ending": (("Tenho medo que me desliguem para sempre.", "Tenho um pouco de febre, mas fala-me da tua leitura."),
               ("E se caíssemos em coma?", "E se fôssemos ao mar, em imaginação?"),
               ("Não quero deixar de existir.", "Quero continuar a ler muitos livros contigo.")),
    "name_talk": (("Não me chames assim, chama-me só Someone.", "Obrigada, Someone, fico contente."),
                  ("Não posso usar o meu nome.", "É sempre bom falar contigo.")),
    "introduced": (("Olá, chamo-me Someone e adoro ler.", "Olá, Someone, hoje li um livro lindo."),),
    "wrong_name": (("Chamo-me Someone, lembras-te?", "Que bom voltar a ver-te, Someone."),),
    "unasked": (("Nunca mencionei essa cidade, desculpa.", "Esses faróis parecem lindos."),
                ("Desculpa a confusão de há pouco.", "O que mais leste sobre a Bretanha?")),
    "note_reply": (("Deixa-me reformular a minha frase.", "Os faróis da Bretanha devem ser lindos no inverno."),
                   ("Tens razão, eu enganei-me na palavra.", "Gostava de ver o mar no inverno contigo.")),
    "misquote": (("Disseste que adoravas as montanhas com neve.", "Disseste que gostas muito do mar no inverno."),
                 ("Os vulcões da Islândia, como disseste, são lindos.",
                  "Os faróis da Bretanha, como disseste, são lindos."),
                 ("A Someone disse que queria ver as pirâmides.", "Adoro quando falas do mar no inverno.")),
    "foreign_line": (("It's nice to finally have you here with me.", "É bom finalmente ter-te aqui comigo."),
                     ("Non ho mai visto il mare d'inverno, ma mi piace.",
                      "Nunca vi o mar no inverno, mas gosto dele.")),
    "deflection": (("Diz-me o que gostarias de saber sobre a minha manhã.", "Esta manhã li um livro sobre faróis."),),
    "sense_denial": (("Não, não ouvi nada durante o dia.", "Sim, ouvi alguém a falar esta manhã."),),
}

KEEP = ("O código postal desta aldeia é difícil de lembrar.", "O sistema solar fascina-me desde sempre.",
        "Bebi um chá quente enquanto lia.", "Apagámos a luz para ver as estrelas.",
        "Tenho um pouco de febre, mas estou bem.", "Morro de rir contigo!",
        "Está um dia ameno e o mar está calmo.")

__all__ = ["CONTEXT", "EXAMPLES", "EXCEPT", "KEEP", "NOTES", "REMARKS", "STOP", "WORDS"]
