"""
Word lists of the away detector (engine/agents/away/phrases.py): multilingual user-input data in the 9 interface
languages (en, it, fr, es, de, pt, ru, zh, ja), matched on the lower-cased message with code, quotes and links taken
out. Three kinds, one regular expression each per language:

  STRONG    the user says he is not at the computer, or asks for the questions later: enough on its own
            ("non sono davanti al computer", "le domande me le fai dopo", "I'm away from my desk", "AFK")
  LEAVING   he is leaving, which says nothing about the work by itself ("vado via", "I have to go"): it counts only
            with a GO_ON in the same message ("vado via, procedi")
  GO_ON     go on with the work ("procedi", "carry on", "continue")

A leaving phrase followed by "from / da / dal ..." something that is not a place ("vado via dal file", "I'm leaving
the test as it is") is not a departure: the lookaheads below exclude it.
"""

from __future__ import annotations

# "vado via dal file" is no departure, "vado via dal computer" is: a following "da/dal/..." must name a place
_IT_NOT_FROM = r"(?!\s+(?:da|dal|dalla|dallo|dai|dagli|dalle|dall'|di)\b(?!\s*(?:computer|pc|ufficio|casa|scrivania|qui)))"
_IT_PLACE = r"(?:computer|pc|portatile|scrivania|tastiera|monitor|schermo)"
_IT_LATER = r"(?:dopo|più tardi|piu tardi|al (?:mio )?ritorno|quando torno|quando rientro)"
_EN_DESK = r"(?:the |my )?(?:computer|pc|laptop|desk|keyboard|screen)"
_EN_BACK = r"(?:later|when i(?:'m| am) back|when i get back|for when i(?:'m| am) back|for my return|on my return)"

STRONG = {
    "it": [
        rf"\bnon sono (?:più |piu )?(?:davanti|vicino|vicina|seduto|seduta) (?:al|alla|allo) {_IT_PLACE}\b",
        rf"\bnon sono (?:al|alla) {_IT_PLACE}\b",
        r"\b(?:sarò|saro|starò|staro) (?:via|assente|fuori|lontano|lontana)\b",
        rf"\bsono (?:via|assente|lontano dal {_IT_PLACE}|lontana dal {_IT_PLACE})\b",
        rf"\bdomande (?:me le |te le )?(?:fai|farai|fammele|falle|tienile|salvale|raccoglile|lasciale|"
        rf"mettile da parte)(?: pure)? {_IT_LATER}",
        rf"\bfammi (?:le )?domande {_IT_LATER}",
        rf"\b(?:chiedimelo|chiedimi|chiedimele) (?:tutto )?{_IT_LATER}",
    ],
    "en": [
        rf"\b(?:i'?m|i am|i'll be|i will be) (?:away|afk|offline|not (?:at|near|in front of) {_EN_DESK})\b",
        rf"\b(?:away|stepping away) from {_EN_DESK}\b",
        rf"\bnot (?:at|near|in front of) {_EN_DESK}\b",
        rf"\bask me (?:any |the |your )?(?:questions? )?{_EN_BACK}",
        rf"\b(?:save|keep|hold|collect|queue) (?:your |the |any |all )?questions? (?:for )?{_EN_BACK}",
        rf"\bquestions? (?:can )?wait (?:until |for )?{_EN_BACK}",
        r"\bafk\b",
    ],
    "fr": [
        r"\bje (?:ne )?suis (?:pas|plus) (?:devant|à|a) (?:l'|mon |le )?(?:ordinateur|ordi|pc|bureau|clavier)\b",
        r"\bje serai (?:absent|absente|parti|partie)\b",
        r"\b(?:pose|garde|gardez|posez)(?:-moi)? (?:les |tes |vos )?questions (?:pour )?(?:plus tard|après|mon retour)",
    ],
    "es": [
        r"\bno estoy (?:delante|frente|en frente|enfrente) (?:del|de la|al) (?:ordenador|computador|computadora|pc)\b",
        r"\bestaré (?:fuera|ausente)\b",
        r"\b(?:hazme|guárdame|guardame|déjame|dejame) (?:las |tus )?preguntas (?:para )?(?:luego|después|despues|más tarde"
        r"|cuando vuelva)",
    ],
    "de": [
        r"\bich bin nicht (?:am|vor dem|beim) (?:computer|rechner|pc|schreibtisch)\b",
        r"\bich bin (?:weg|abwesend|nicht da)\b",
        r"\b(?:stell|stelle|frag|frage)(?: mir)? (?:die )?fragen (?:bitte )?(?:später|wenn ich zurück bin)",
    ],
    "pt": [
        r"\bnão estou (?:em frente|na frente|diante) (?:ao|do|à) (?:computador|pc)\b",
        r"\bestarei (?:fora|ausente)\b",
        r"\b(?:faz|faça|deixa|guarda)(?:-me)? (?:as )?perguntas (?:para )?(?:depois|mais tarde|quando eu voltar)",
    ],
    "ru": [
        r"я не (?:у|за|возле) компьютер",
        r"меня не будет",
        r"вопросы (?:задашь |задай )?(?:потом|позже)",
    ],
    "zh": [
        r"我不在电脑(?:前|旁|边)",
        r"问题(?:等我回来|之后|稍后|晚点)(?:再)?问",
    ],
    "ja": [
        r"(?:パソコン|pc|コンピュータ|コンピューター)の前にいない",
        r"離席(?:します|する|中)",
        r"質問は(?:後で|あとで|戻ってから)",
    ],
}

LEAVING = {
    "it": [
        rf"\bvado via{_IT_NOT_FROM}",
        rf"\bdevo (?:scappare|uscire|staccare){_IT_NOT_FROM}",
        rf"\bdevo andare(?!\s+(?:a capo|avanti|indietro|oltre|su|giù|giu|a vedere|a controllare)\b){_IT_NOT_FROM}",
        rf"\bsto (?:uscendo|andando via|per uscire){_IT_NOT_FROM}",
        rf"\besco{_IT_NOT_FROM}",
        rf"\bmi allontano{_IT_NOT_FROM}",
        r"\btorno (?:tra|fra|dopo|più tardi|piu tardi|stasera|domani)\b",
    ],
    "en": [
        r"\bi(?:'m| am) (?:leaving|heading out|stepping out|going out|off)\b(?!\s+(?:the|this|that|it|a|an|as|by)\b)",
        r"\bi (?:have|need|gotta|got) to go\b(?!\s+(?:through|over|back|with|and|to the|into|on|for)\b)",
        r"\bi (?:have|need|gotta|got) to (?:leave|head out)\b(?!\s+(?:the|this|that|it|a|an|as)\b)",
        r"\bgotta (?:go|run)\b", r"\bbrb\b", r"\bi'?ll be back\b",
        r"\bback in (?:an?|\d+) ?(?:min|mins|minutes?|hours?|hrs?|h|bit|while|moment)\b",
    ],
    "fr": [r"\bje (?:pars|m'en vais|sors|dois (?:partir|y aller|filer|sortir))\b(?!\s+(?:de|du|des)\b)"],
    "es": [r"\b(?:me voy|tengo que (?:irme|salir)|salgo)\b(?!\s+(?:de|del)\b)"],
    "de": [r"\bich (?:gehe jetzt|muss (?:los|weg|gehen)|bin dann weg)\b"],
    "pt": [r"\b(?:vou sair|vou embora|tenho que (?:sair|ir))\b(?!\s+(?:de|do|da)\b)"],
    "ru": [r"я ухожу", r"мне (?:надо|нужно) (?:идти|уйти|уходить)"],
    "zh": [r"我(?:先)?(?:走了|出去一下|离开一下|要离开)"],
    "ja": [r"出かけ(?:ます|る)", r"席を外し"],
}

GO_ON = {
    "it": [r"\b(?:procedi|prosegui|continua|vai avanti|va' avanti|andate avanti|fai tu|fai pure|vai pure|porta avanti"
           r"|lavora (?:pure|tu)|finisci|completa)\b"],
    "en": [r"\b(?:go on|carry on|keep going|keep working|proceed|continue|go ahead|get on with|finish (?:it|the))\b"],
    "fr": [r"\b(?:continue|continuez|vas-y|allez-y|poursuis|poursuivez|avance)\b"],
    "es": [r"\b(?:sigue|continúa|continua|adelante|procede)\b"],
    "de": [r"\b(?:mach weiter|weiter|fortfahren|leg los|arbeite weiter)\b"],
    "pt": [r"\b(?:continua|continue|prossiga|segue|siga|vai em frente)\b"],
    "ru": [r"продолжай|действуй|работай дальше"],
    "zh": [r"继续"],
    "ja": [r"続けて|進めて"],
}
