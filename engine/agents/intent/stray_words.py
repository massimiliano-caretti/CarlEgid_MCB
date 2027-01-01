"""
Word lists of the stray-message check (engine/agents/intent/stray_message.py): multilingual user-input data in the 9
interface languages (en, it, fr, es, de, pt, ru, zh, ja), matched on lower-cased text with the punctuation stripped.

  ACKNOWLEDGEMENTS  greetings, thanks, ok, yes / no, "continue": NEVER a stray message
  IGNORE_ANSWERS    "ignore it, go on": the answer that tells the assistant to drop the stray message
  REVERSALS         "no wait", "the other one", "not that": a reversal that does not say what to do instead
  DANGLING          "do the same", "like before": a reference that needs something earlier in the chat
  TRAILING          words a sentence cannot end with (a message cut off mid-sentence)
  REQUEST_VERBS     requests to act that the Intent detectors (detectors.action_of) do not cover
  QUESTION_START    a question without its question mark
  STOPWORDS         a few frequent words per Latin-script language (the language of a message)
  UKRAINIAN_*       the letters and words that tell Ukrainian from Russian
  CHAT_COMMANDS     the chat's own "/" commands a bare word may be (typed without the slash, or misspelt)
"""

from __future__ import annotations

import re

from engine.core.i18n import LANGUAGE_NAMES  # noqa: F401 (the interface languages' English names, read as W.LANGUAGE_NAMES)

# --------------------------------------------------------------------------- #
# Never stray: acknowledgements, greetings, yes / no, "continue"
# --------------------------------------------------------------------------- #

ACKNOWLEDGEMENTS = frozenset(item.strip() for item in """
ok | okay | okk | k | kk | okey | va bene | vabbe | vabbè | perfetto | perfect | great | good | fine | nice |
cool | bene | benissimo | ottimo | esatto | exactly | right | correct | giusto | yes | yep | yeah | sure | si |
sì | certo | no | nope | nah | grazie | grazie mille | thanks | thank you | thx | ty | ciao | hello | hi | hey |
salve | buongiorno | buonasera | buonanotte | good morning | good night | bye | arrivederci | merci | oui | non
| d'accord | bonjour | salut | gracias | sí | vale | hola | danke | ja | nein | hallo | gut | obrigado |
obrigada | sim | não | olá | continue | continua | continua pure | vai | vai avanti | avanti | procedi |
prosegui | go | go on | go ahead | proceed | carry on | keep going | dai | fallo | do it | done | fatto | capito
| understood | got it | continuez | vas-y | sigue | adelante | weiter | mach weiter | continuar | siga | да |
нет | спасибо | привет | хорошо | ок | продолжай | понятно | 好 | 好的 | 是 | 不 | 谢谢 | 你好 | 继续 | 嗯 | はい | いいえ |
ありがとう | こんにちは | 続けて | 了解 | わかった | please | per favore | of course | ovviamente
""".replace("\n", " ").split("|"))

# --------------------------------------------------------------------------- #
# The answer to the stray-message question: "ignore it, go on"
# --------------------------------------------------------------------------- #

IGNORE_ANSWERS = re.compile(
    r"\b(?:ignore|ignora\w*|ignor\w+|non (?:considerarlo|considerare|ci badare|farci caso|importa|serve|c'entra)|"
    r"lascia (?:stare|perdere)|lascia perdere|niente|nulla|lascia|vai avanti|continua|prosegui|procedi|"
    r"never ?mind|forget (?:it|that|about it)|skip (?:it|that)|disregard|go on|carry on|keep going|continue|"
    r"(?:it was|that was) (?:a )?(?:mistake|typo|nothing)|by mistake|per sbaglio|errore mio|my bad|"
    r"oublie|laisse tomber|continue[zr]?|olvídalo|olvida|sigue|continúa|vergiss (?:es|das)|egal|mach weiter|weiter|"
    r"esquece|deixa (?:pra lá|para lá)|continua|siga)\b"
    r"|игнорируй|забудь|продолжай|не обращай|忽略|别管|继续|無視|気にしないで|続けて",
    re.IGNORECASE)

# --------------------------------------------------------------------------- #
# A reversal that does not say what to do instead
# --------------------------------------------------------------------------- #

REVERSALS = frozenset(item.strip() for item in """
no wait | wait | wait a moment | hold on | no hold on | the other one | the other | not that | not that one |
not like that | no not that | actually no | no no | no no no | undo | aspetta | no aspetta | aspetta un attimo |
un attimo | l'altro | l'altra | quell'altro | non quello | non quella | non così | no non così | no non quello |
anzi no | anzi | no no aspetta | attends | non attends | l'autre | pas ça | pas comme ça | espera | no espera |
el otro | la otra | eso no | así no | warte | nein warte | der andere | das andere | nicht das | nicht so |
espera | não espera | o outro | a outra | isso não | assim não | подожди | нет подожди | не то | другой | 等等 |
不是这个 | 另一个 | 待って | それじゃない
""".replace("\n", " ").split("|"))

# --------------------------------------------------------------------------- #
# A reference that needs something earlier in the chat
# --------------------------------------------------------------------------- #

DANGLING = re.compile(
    r"^(?:(?:and|now|e|ora|adesso|poi)\s+)?(?:do the same(?: thing)?|same (?:thing|as before)|like before|as before|"
    r"the same again|again|that file|this file|that one|the usual|"
    r"fai lo stesso|fai la stessa cosa|stessa cosa|come prima|come l'altra volta|di nuovo|ancora una volta|"
    r"quel file|questo file|il solito|la solita|fais pareil|comme avant|haz lo mismo|como antes|otra vez|"
    r"mach das gleiche|wie vorher|nochmal|faça o mesmo|como antes|de novo|"
    r"сделай так же|как раньше|снова|照旧|再来一次|同じように|もう一度)$",
    re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Words a sentence cannot end with: the message was cut off. The ones that also close a sentence are left out
# (precision first): English prepositions ("what is it for"), "so", "then", "that", "poi", "però", "come", "mit"
# --------------------------------------------------------------------------- #

TRAILING = frozenset("""
and or but without the an a which because than into
e ed o oppure ma con senza per di da su al alla del della dei degli il lo la gli le un una che se tra fra verso
et ou mais avec sans pour de du des le les une qui que dans sur parce
y pero con sin para por del los las una que porque en sobre
und oder aber ohne für von der ein eine einen dass als im
ou com sem para por do da dos das um uma que porque em sobre
""".split())
TRAILING_PUNCTUATION = (",", ":", ";", "(", "[", "{", "-", "–", "/", "\\")

# --------------------------------------------------------------------------- #
# Requests to act beyond the Intent detectors (detectors.action_of): they make a message an instruction
# --------------------------------------------------------------------------- #

REQUEST_VERBS = re.compile(
    r"\b(?:run|rerun|test|check|show|open|read|look|try|stop|start|install|commit|merge|save|undo|revert|list|"
    r"tell|give|help|answer|reply|translate|summari[sz]e|recap|explain|use|go to|let'?s|please|can you|could you|"
    r"esegui|lancia|rilancia|testa|controlla|verifica|mostra|apri|leggi|guarda|prova|ferma|fermati|avvia|installa|"
    r"salva|annulla|elenca|dimmi|dammi|aiutami|rispondi|traduci|riassumi|usa|vai (?:a|su|in)|facciamo|puoi|"
    r"potresti|fai|fammi|exécute|lance|vérifie|montre|ouvre|lis|essaie|arrête|ejecuta|lanza|comprueba|muestra|"
    r"abre|lee|prueba|führe|starte|prüfe|zeig\w*|öffne|lies|versuch\w*|stopp\w*|execute|rode|verifique|mostre|"
    r"abra|leia|tente)\b"
    r"|запусти|проверь|покажи|открой|исправь|сделай|напиши|运行|检查|显示|打开|修复|写|実行|確認|表示|開いて|直して|書いて",
    re.IGNORECASE)

# A question without its question mark ("what is it for", "perché no")
QUESTION_START = re.compile(
    r"^(?:what|why|how|when|where|who|which|whose|is|are|do|does|did|can|could|should|would|will|"
    r"cosa|che cosa|perché|perche|come|quando|dove|chi|quale|quali|quanto|quanti|"
    r"quoi|pourquoi|comment|quand|où|qui|quel|quelle|qué|que|por qué|cómo|cuándo|dónde|quién|cuál|"
    r"was|warum|wie|wann|wo|wer|welche[rs]?|o que|porque|por que|quando|onde|quem|qual|"
    r"что|почему|как|когда|где|кто|什么|为什么|怎么|なぜ|何|どう)\b",
    re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Language of a message: frequent function words per Latin-script language (scripts tell ru / uk / el / zh / ja / ko)
# --------------------------------------------------------------------------- #

STOPWORDS = {
    "en": frozenset("the and is are was were you your this that what with have has not for of to it i we they my".split()),
    "it": frozenset("il lo la gli le che è non per con una sono del della di ma anche questo questa mi ti ci io".split()),
    "fr": frozenset("le la les est et une des du pour pas avec que qui je tu nous vous ce cette mais".split()),
    "es": frozenset("el los las es y una del para con que no por pero yo tú usted esta este muy".split()),
    "de": frozenset("der die das und ist nicht ein eine ich du wir mit für auf den dem zu auch aber".split()),
    "pt": frozenset("o os as é e uma do da para com que não por mas eu você este esta muito".split()),
    # LANG-1: none of these is a word of another list nor an everyday word of the languages above, checked against
    # every string of the en / it / fr / es / de / pt / nl catalogs (dropped: nl "je" fr, "of" en, "als" de, "dit"
    # fr, "van" hu; sv "den" / "du" de, "till" / "men" en, "vi" it, "som" pt, "kan" nl; pl "nie" / "sie" de; pl / cs
    # "to", "na", "ale", "co", "jak", "tak", "se", "je", "ze"; ro "nu", "este" es, "eu" pt, "la", "ce", "mai", "dar",
    # "ai", "si", "in"; hu "a", "is", "mi", "de", "most" en, "nem" pt). Lower bound, written without a native reader.
    "nl": frozenset("het een niet ik jij wij hebt heeft wordt deze wat hoe waarom maar ook nog geen mijn zijn kun moet "
                    "zou graag bedankt".split()),
    "sv": frozenset("och att är för med jag inte på har ett av vad hur också detta eller skulle bara mycket "
                    "kanske det tack".split()),
    "pl": frozenset("się że jest czy mnie jestem być mam dla może tylko bardzo proszę dlaczego który która jeszcze już "
                    "teraz gdzie też jeśli".split()),
    "cs": frozenset("že jsem jsi není také který která proč ještě už bych byl mám můžete prosím děkuji velmi teď kde "
                    "nebo jsou jen taky když tady tohle tahle".split()),
    "ro": frozenset("și şi că cu în din sunt pentru acest această foarte poți poţi vă rog mulțumesc mulţumesc unde cum "
                    "să îmi aici acum doar fost".split()),
    "hu": frozenset("az és hogy egy meg már csak még ez kérem köszönöm nagyon vagy nincs lesz akkor miért hol itt ezt "
                    "kell vagyok tudsz".split()),
}
# Cyrillic messages: Ukrainian by its own letters (і ї є ґ, none of them Russian) or its commonest words without them
UKRAINIAN_LETTERS = re.compile(r"[іїєґІЇЄҐ]")
UKRAINIAN_WORDS = frozenset("що це або дякую чи щоб".split())

# --------------------------------------------------------------------------- #
# The chat's own "/" commands a bare word may be (a subset of slash_invocation.BUILTIN_COMMANDS: the ones whose bare
# name is no request of its own: "help", "stop", "continue", "resume", "retry", "run", "plan", "review" are left out,
# and "clear" - also "understood")
# --------------------------------------------------------------------------- #

CHAT_COMMANDS = frozenset({
    "add-dir", "archive", "chats", "compact", "context", "doctor", "effort", "export", "fork", "hints", "hooks",
    "init", "init-chat", "model", "permissions", "profile", "rename", "rewind", "settings", "share", "stats",
    "style", "temporary", "trash", "worktree",
})
# A command whose one argument is a setting of the chat ("model qwen3", "effort deep"); rename too, outside coding
# turns (in a coding chat "rename x" may be a refactoring)
COMMANDS_WITH_ARGUMENT = frozenset({"add-dir", "compact", "effort", "fork", "model", "profile", "style", "worktree"})
