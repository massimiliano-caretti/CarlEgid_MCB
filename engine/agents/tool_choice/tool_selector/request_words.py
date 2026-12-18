"""
The words of requests that offer one keyword-only tool or make a turn an AppliCE turn (split from keywords.py, which
re-exports them; one module, not three, so the start-up stays within its module budget). Multilingual user-input
data, matched on the lower-cased request.

AppliCE   The words that name an AppliCE (artifact) or the Showcase in every language, and the tools that step aside for
an AppliCE asked for by name (split from keywords.py, which re-exports them).

Mod       The words of a request for an interface mod (RG-9, mod_create; split from keywords.py, which uses MOD_REQUEST in
OPTIONAL_KEYWORD_TOOLS): a theme with a colour or contrast word, a panel beside the chat or with the to-dos, a status
line, a slash command, a mod named as such. Multilingual user-input data (Italian and English), matched on the
lower-cased request; the tool is offered only while interface.mods registered it.

Diagnosis The words of a request about something that went wrong in a past turn ("perché è venuto male?", "why did the video
fail?", "cosa è andato storto"): diagnose_turn (SG-3; keywords.py puts DIAGNOSIS_REQUEST in OPTIONAL_KEYWORD_TOOLS).
Multilingual user-input data (it, en, fr, es, pt, de, ru, zh, ja), matched on the lower-cased request. A plain "why"
question ("perché il cielo è blu?", "why do startups fail?") is not one: the phrase needs a failure said of a result,
of a pronoun or of an output word (video, image, script, page...), so an ordinary turn's tools stay as they were.
"""

from __future__ import annotations

import re

# ---- AppliCE (artifact) words and the Showcase -------------------------------------------------------------------

# The word "artifact" in the 8 languages (docs/ARTIFACTS.md), the name the user sees since 2026-12-14 ("AppliCE", the
# same in the singular, the plural and every language; matched on the lower-cased request, also before a Korean
# particle, AppliCE를, or a Hungarian hyphenated ending, AppliCE-t), the forms people may still type from its first
# week (applici, applices, the Czech applicí, the Hungarian applicét / applicék...; never "applica" or "application")
# and the artifact tools named in a request the interface writes ("Customize")
ARTIFACT_WORDS = (r"artefatt|\bartifacts?\b|\bartefacts?\b|\bartefactos?\b|\bartefatos?\b|\bartefakte?\b|артефакт|"
                  r"工件|アーティファクト|\bapplic(?:e|es|i|í|é\w*)(?![a-zà-ÿ])|\bartifact_(?:read|publish|list)\b")
# The place that lists them ("Vetrina", the Showcase): offers the artifact tools, never makes a turn an artifact turn
# (a shop window is a "vetrina" too)
SHOWCASE_WORDS = (r"\bvetrin[ae]\b|\bshowcase\b|\bvitrine\b|\bschaufenster\b|\bescaparate\b|\betalage\b|"
                  r"\bskyltfönst\w*|\bgablot\w*|\bvýloh\w*|\bvitrin[aeă]\b|\bkirakat\w*|витрин|вітрин|βιτρίν|"
                  r"橱窗|ショーケース|쇼케이스")
# An artifact asked for by name (the owner, 2026-11-15: work in artifacts as in the big chat assistants): the tools
# that would make a FILE instead step aside for that turn, so a small local model publishes the artifact
ARTIFACT_INTENT = re.compile(ARTIFACT_WORDS)
ARTIFACT_RIVALS = frozenset({"create_spreadsheet", "create_document", "create_svg", "create_diagram",
                             "compile_latex", "write_file", "text_to_audio", "speak_with_voice"})   # voice: the studio
# The same rule in the displacement table (displacement.py): always, in a non-coding turn, nothing keeps a rival
DISPLACES = {"intent": ARTIFACT_WORDS, "rivals": dict.fromkeys(sorted(ARTIFACT_RIVALS), "")}

# ---- An interface mod (RG-9, mod_create) -------------------------------------------------------------------------

_THEME = r"(?:themes?|tem[ai])"
_LOOK = (r"(?:high[- ]contrast|alto contrasto|contrast\w*|colou?r\w*|color[ei]|palette|dark|light|scur[oa]|chiar[oa]|"
         r"green|verde|blue|blu|red|ross[oa]|purple|viola|orange|arancion\w|pink|rosa|yellow|giall[oa]|black|ner[oa]|"
         r"white|bianc[oa]|gr[ae]y|grigi[oa]|neon|pastel\w*)")
_PANEL = r"(?:panels?|pannell[oi])"
_MAKE = r"(?:make|create|build|add|draft|design|give me|crea|fammi|fai|aggiungi|prepara|disegna|metti)"
MOD_REQUEST = (rf"\b{_THEME}\b.{{0,40}}\b{_LOOK}\b|\b{_LOOK}\b.{{0,30}}\b{_THEME}\b|"
               rf"\b{_PANEL}\b.{{0,50}}\b(?:to-?dos?|cose da fare|attivit\w+|beside|next to|accanto|side|lato|chat)\b|"
               rf"\b{_MAKE}\w*\b.{{0,30}}\b{_PANEL}\b(?! data)|"
               r"\bstatus[ -]?(?:line|bar|segment)s?\b|\b(?:barra|riga|linea|segmento) di stato\b|"
               r"\bslash[ -]?commands?\b|\bcomand\w* (?:slash|/)|\bcomando personalizzat\w*|"
               r"\binterface mods?\b|\bmods? (?:(?:of|for) (?:the |my )?|dell'|per l')interfac\w*|\bmod_create\b")

# ---- Why a past turn came out wrong (SG-3, diagnose_turn) --------------------------------------------------------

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
# keywords.KEYWORD_TOOLS entry: offered only while registered (the catalogue's "core" feature)
DIAGNOSIS_TOOLS = [(DIAGNOSIS_REQUEST, ("diagnose_turn",))]
