"""The words of a request about something that went wrong in a past turn ("perché è venuto male?", "why did the video
fail?", "cosa è andato storto"): diagnose_turn (SG-3; keywords.py puts DIAGNOSIS_REQUEST in OPTIONAL_KEYWORD_TOOLS).
Multilingual user-input data (it, en, fr, es, pt, de, ru, zh, ja), matched on the lower-cased request. A plain "why"
question ("perché il cielo è blu?", "why do startups fail?") is not one: the phrase needs a failure said of a result,
of a pronoun or of an output word (video, image, script, page...), so an ordinary turn's tools stay as they were."""

from __future__ import annotations

_A = r"['’]"
_OUT_IT = (r"(?:video|filmat\w*|immagin\w*|foto\w*|scena|render\w*|animazion\w*|clip|file|pagin\w*|script|codice|"
           r"test|canzon\w*|bran[oi]|musica|audio|document\w*|pdf|presentazion\w*|risultat\w*|lavoro|comando|"
           r"programma|app|applice|strument\w*|tool|modello 3d|scena 3d)")
_OUT_EN = (r"(?:videos?|images?|pictures?|photos?|renders?|rendering|scenes?|animations?|clips?|files?|pages?|"
           r"scripts?|code|tests?|songs?|music|audio|documents?|pdfs?|slides?|results?|outputs?|jobs?|tools?|runs?|"
           r"calls?|commands?|builds?|apps?|applice|model)")
_SUBJ_EN = rf"(?:it|that|this|they|these|those|you|(?:the|my|your|this|that) (?:\w+ ){{0,2}}{_OUT_EN})"
_WHY_IT = r"(?:perch[eé]|come mai)\b"
_ITALIAN = (
    rf"{_WHY_IT}.{{0,60}}\b(?:venut|uscit|andat|riuscit)[oaie] (?:male|malissimo|storto|storta|sbagliat\w*|così|"
    r"in quel modo)|"
    rf"{_WHY_IT}.{{0,60}}\bnon (?:ha|hanno|hai|è|e{_A}|sono|si è|si sono) (?:funzionat|riuscit|venut|andat|partit|"
    r"caricat|completat|finit)\w*|"
    rf"{_WHY_IT}.{{0,60}}\b{_OUT_IT}\b.{{0,40}}\b(?:è|e{_A}|si è|sono) (?:fallit|bloccat|interrott|rott|vuot|ner|"
    r"bianc|sfocat|troppo cort|sbagliat)\w*|"
    rf"\b{_OUT_IT}\b.{{0,50}}\bnon (?:si vede|si vedono|si sente|c{_A}è|compare|appare|parte)\b|"
    rf"\bnon (?:si vede|si vedono|si sente|c{_A}è|compare|appare)\b.{{0,50}}\b(?:nel|nella|nello|nell{_A})\s?"
    rf"{_OUT_IT}|"
    rf"\b(?:cosa|cos{_A}|che cosa|che)\s?(?:è|e{_A}) (?:andat[oa] (?:storto|male)|successo (?:al|alla|allo|all{_A}|"
    rf"con (?:il|la|lo|l{_A})|col|nel|nella|nello)\s?{_OUT_IT})|"
    r"\bcosa non (?:ha funzionato|va (?:nel|nella|nello|con|in))\b|"
    rf"\b{_OUT_IT}\b.{{0,40}}\b(?:è|e{_A}|sono) venut[oaie] (?:male|malissimo|storto|storta|sbagliat\w*)|"
    rf"\bnon è (?:venut[oa] )?(?:quello|ciò|come) (?:che )?(?:ho|avevo|ti ho) chiesto|\bnon è come (?:lo )?volevo|"
    rf"\bdiagnos\w* (?:del|di quel|dell{_A}|della|il|la|l{_A})\s?(?:ultimo |precedente )?(?:turno|risultato|"
    rf"errore|fallimento|{_OUT_IT})")
_ENGLISH = (
    rf"\bwhy (?:did|does|has|had|is|was|were|are) {_SUBJ_EN}\b.{{0,30}}\b(?:fail\w*|break|broke|broken|crash\w*|"
    r"go wrong|went wrong|come out|came out|turn(?:ed)? out|stop\w*|not (?:work\w*|load\w*|render\w*|show\w*|"
    r"finish\w*|run)|empty|blank|black|invisible|missing|wrong|so (?:bad|short|dark|blurry))|"
    rf"\bwhy (?:didn{_A}?t|doesn{_A}?t|isn{_A}?t|wasn{_A}?t|won{_A}?t|hasn{_A}?t) (?:{_SUBJ_EN} )?(?:work|load|"
    r"render|show|finish|run|come out|turn out)|"
    rf"\bwhat went wrong\b|\bwhat{_A}?s? (?:is )?wrong with {_SUBJ_EN}\b|\bwhat happened (?:to|with) {_SUBJ_EN}\b|"
    rf"\b{_OUT_EN}\b.{{0,40}}\b(?:came|come|turned|turns) out (?:wrong|bad|badly|broken|blank|black|empty)|"
    rf"\b(?:it|that|this) (?:came|turned) out (?:wrong|bad|badly|broken|blank|black|empty)|"
    rf"\b(?:not|isn{_A}?t) what i (?:asked|wanted)\b|"
    rf"\bdiagnos\w* (?:the|that|this|my|your) (?:last |previous )?(?:turn|run|result|failure|error|output|{_OUT_EN})")
_OTHERS = (
    # French
    r"\bpourquoi\b.{0,60}(?:(?:a|ont|est|sont) (?:raté|échoué|planté|mal tourné)|(?:n'a|n'ont|n'est|n’a|n’est) pas "
    r"(?:marché|fonctionné|réussi|chargé)|(?:est|sont) (?:vides?|noire?s?|cassée?s?))|"
    r"\bqu['’]est-ce qui (?:a|s['’]est) mal (?:passé|tourné)|\bqu['’]est-ce qui n['’]a pas (?:marché|fonctionné)|"
    # Spanish
    r"\bpor ?qu[ée]\b.{0,60}(?:sali[óo] mal|ha salido mal|fall[óo]|ha fallado|no (?:funcion[óo]|ha funcionado|"
    r"sali[óo] bien|carg[óo])|(?:est[áa]|qued[óo]) (?:vac[ií]o|negro|en blanco))|"
    r"\bqu[ée] (?:sali[óo]|fue|ha ido|ha salido) mal\b|\bqu[ée] (?:fall[óo]|ha fallado)\b|"
    # Portuguese
    r"\bpor ?que\b.{0,60}(?:deu errado|saiu (?:mal|errado)|falhou|não (?:funcionou|deu certo|carregou)|"
    r"(?:ficou|está) (?:vazio|preto|em branco))|\bo que (?:deu errado|saiu errado|correu mal|falhou)\b|"
    # German
    r"\bwarum\b.{0,60}(?:schief ?(?:gegangen|gelaufen)|fehlgeschlagen|nicht (?:funktioniert|geklappt|geladen)|"
    r"(?:ist|war) (?:leer|schwarz|kaputt))|\bwas (?:ist|lief|ging) (?:da )?schief\b|"
    r"\bwas hat nicht (?:funktioniert|geklappt)\b|"
    # Russian
    r"почему.{0,60}(?:не (?:получил\w*|сработал\w*|вышл\w*|вышел|загрузил\w*)|сломал\w*|(?:плохо|неправильно) "
    r"(?:получил\w*|вышл\w*|вышел))|что пошло не так|"
    # Chinese
    r"(?:为什么|为何|怎么).{0,20}(?:失败|出错|没成功|不成功|错了|有问题|是空的|是黑的|没有显示|看不到)|"
    r"哪里出了?(?:错|问题)|出了什么(?:问题|错)|"
    # Japanese
    r"(?:なぜ|どうして|何で).{0,20}(?:失敗|うまくいかな|おかしい|間違|動かな|表示されな|見えな|真っ黒)|"
    r"何が(?:悪かった|いけなかった|問題だった|おかしかった)")
DIAGNOSIS_REQUEST = rf"{_ITALIAN}|{_ENGLISH}|{_OTHERS}|\bdiagnose_turn\b"
# keywords.OPTIONAL_KEYWORD_TOOLS entry: offered only while registered (the catalogue's "core" feature)
KEYWORD_TOOLS = [(DIAGNOSIS_REQUEST, ("diagnose_turn",))]
