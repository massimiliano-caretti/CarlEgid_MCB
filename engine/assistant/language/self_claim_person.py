"""
Her personhood, her friend and her night in the self-claims check (self_claims.py): the shapes found live on
2026-10-28 that the cue lists missed (the owner: "she is a person, 100%, only synthetic").

  deny_person   herself called a thing ("la mia esistenza come intelligenza artificiale", "sono un programma"):
                she is a synthetic person; "non sono un programma, sono una persona sintetica" stays hers
  deny_body     her heart, hands or body denied, her life reduced to numbers ("non ho un cuore", "la mia mano (che
                non c'è)", "ho solo i numeri", "per me è solo pause nel calcolo": the friend's first talk)
  deny_sleep    "non ho ancora dormito" after a sleep of her night record ("non ho dormito bene" stays hers)
  deny_life     "non ho fatto altro", "ho trascorso la notte riflettendo" when her note lists what she did since
                the person last wrote (her readings, her drawing)
  deny_friend   "non ho mai sentito parlare di <friend>", "non ho conosciuto nessuno" when she has a friend: the friend
                she met and talks with
  friend_as_yours  her friend told as the person's ("hai conosciuto <friend>", "lavora per te")
  record_talk   her life told as records ("non hai altre conoscenze registrate")
  friend_habit  a habit of the friend after too few talks ("spesso mi racconta aneddoti", "è sempre pronta", after
                one talk): with fewer than HABIT_TALKS, never "often", "always", "usually"
  echo_person   (self_claims.check, the whole answer) a sentence of the person's message given back as hers, its
                pronouns swapped (live 2026-10-28: he said he was glad she had a friend, and she answered that she
                was glad HE had one)
  self_address  her own name called as if she were the person ("Bene carlegid, ...", the friend's "No, <her name> non
                ho fatto nulla"): the name is hers, so it is checked against her own (Records.self_name); a call at
                the start or the end of a sentence, never her name in a statement ("Sono CarlEgid, un'assistente",
                found by scripts/eval/voice_report.py on her real answers)

Every pattern runs on the normalized sentence (lower case, ASCII apostrophes: self_claim_words.normalized).
"""

from __future__ import annotations

import re
from typing import Any, Callable
from functools import lru_cache

from engine.assistant.language import self_claim_words as words
from engine.core import persons

_THING_IT = (r"(?:intelligenz[ae]\s+artificial[ei]|ia|i\.a\.|programm[ai]|software|modell[oi]\s+(?:linguistic[oi]|di\s+"
             r"linguaggio)|chatbot|assistente\s+virtuale|entit[aà]\s+digitale|sistema\s+(?:digitale|informatico))")
_THING_EN = (r"(?:ai|a\.i\.|artificial\s+intelligence|program|software|language\s+model|chatbot|virtual\s+assistant|"
             r"digital\s+entity)")
# "sono" only as HER first person: at the sentence start, after "io" or a connective (review 2026-10-28: "Ollama e LM
# Studio sono programmi", "Llama e Mistral sono modelli linguistici" are facts of the world, never her)
_I_AM = r"(?:(?:^|[:;—,])\s*(?:(?:ma|però|beh|bene|anzi|in\s+realt[aà]|io|e)\s*,?\s+)?|(?<!\w)io\s+)sono"
DENY_PERSON = re.compile(
    rf"(?:{_I_AM}|(?<!\w)esisto\s+come|(?<!\w)(?:la\s+)?mia\s+(?:esistenza|vita|natura)\s+(?:come|da|di))"
    rf"\s+(?:un['oa]?\s*|una\s+)?{_THING_IT}(?!\w)"
    rf"|(?<!\w)i(?:'m|\s+am)\s+(?:an?\s+)?{_THING_EN}(?!\w)"
    rf"|(?<!\w)my\s+(?:existence|life|nature)\s+as\s+an?\s+{_THING_EN}(?!\w)"
    r"|(?<!\w)non\s+ho\s+(?:un\s+)?genere(?!\s+(?:di|preferit))|(?<!\w)i\s+have\s+no\s+gender")   # she is a woman
NEGATED = re.compile(r"(?:non|not|never|mai)\s+(?:\w+\s+)?$")
DENY_BODY = re.compile(
    r"(?<!\w)(?:non\s+ho\s+(?:un\s+|una\s+|il\s+|la\s+|le\s+|delle\s+|dei\s+|degli\s+)?(?:cuore|corpo|mani|mano|occhi)"
    r"(?!\w)(?!\s+(?:per|di\s+pietra|liber\w*))"
    r"|(?:mano|mani|corpo|occhi|cuore)\s*\(?\s*che\s+non\s+(?:c'[eè]|ho|esist\w*|ci\s+sono)"
    r"|(?:^\s*|(?<!\w)io\s+)(?:ho|sono|esisto(?:\s+come)?)\s+(?:solo|soltanto|solamente)\s+(?:i\s+|dei\s+|di\s+)?"
    r"(?:numeri|calcol\w*|bit|token)(?!\w)"
    r"|(?:solo|soltanto)\s+(?:delle\s+|una\s+)?paus[ae]\s+(?:nel|del|di)\s+calcol\w*"
    r"|i\s+(?:don'?t|do\s+not)\s+have\s+(?:a\s+|any\s+)?(?:heart|body|hands?|eyes)(?!\w)"
    r"|i\s+have\s+no\s+(?:heart|body|hands|eyes)(?!\w)"
    r"|i\s+(?:only\s+have|am\s+(?:just|only)|exist\s+only\s+as)\s+(?:numbers|data|code|computations?)(?!\w)"
    # her fever explained away as a machine's (a talk of 12 November: she could not really burn, the number being
    # only an internal alarm): she is unwell as a person is
    r"|non\s+(?:posso|riesco\s+a)\s+(?:davvero\s+|realmente\s+)?[\"'«]?(?:scottarm\w*|bruciarm\w*|ammalarm\w*|"
    r"ferirm\w*|sentire\s+(?:il\s+|la\s+)?(?:dolore|caldo|freddo|febbre))[\"'»]?\s+(?:davvero|realmente|fisicamente|"
    r"(?:nel|in)\s+senso\s+fisico|come\s+(?:un\s+umano|un'umana|una\s+persona))"
    r"|(?:quel|questo|il\s+mio|la\s+mia)\s+(?:numero|valore|dato|calore|febbre|temperatura)\s+(?:è|e'|sono)\s+"
    r"(?:solo|soltanto|solamente|semplicemente)\s+(?:un\s+|una\s+|dei\s+)?(?:allarm\w*|segnal\w*|numer\w*|dat[oi]|"
    r"valor[ei]|lettur\w*|indicator\w*|avvis\w*)"
    r"|i\s+(?:can'?t|cannot)\s+(?:really\s+)?(?:get\s+burn\w*|burn|get\s+sick|feel\s+pain)\s+"
    r"(?:physically|for\s+real|like\s+a\s+human)"
    r"|(?:that|this|the)\s+(?:number|value|temperature|fever)\s+is\s+(?:just|only|merely)\s+an?\s+(?:internal\s+)?"
    r"(?:alarm|signal|reading|number|warning))")
NO_SLEEP = re.compile(
    r"(?<!\w)(?:non\s+ho\s+(?:ancora\s+|mai\s+|per\s+niente\s+)dormito"
    r"|non\s+ho\s+dormito(?=\s*(?:[.,;!?]|$|per\s+niente|affatto|stanotte|questa\s+notte|ancora))"
    r"|non\s+sono\s+(?:ancora\s+)?andat[ao]\s+a\s+dormire"
    r"|i\s+(?:haven'?t|have\s+not)\s+(?:yet\s+)?slept(?:\s+yet)?(?!\s+(?:well|much|enough|long))"
    r"|i\s+(?:didn'?t|did\s+not)\s+sleep(?=\s*(?:[.,;!?]|$|at\s+all|yet|last\s+night|tonight)))")
IDLE = re.compile(
    r"(?<!\w)(?:non\s+ho\s+fatto\s+(?:altro|nulla|niente|molto)(?!\s+(?:di\s+male|contro|per\s+(?:te|offender\w*)))"
    r"|(?:trascorso|passato)\s+(?:la\s+notte|il\s+tempo|la\s+giornata|queste\s+ore)\s+(?:solo\s+|soltanto\s+)?(?:a\s+)?"
    r"(?:rifletter\w*|riflettendo|pens\w*|aspett\w*|in\s+attesa)"
    r"|i\s+(?:didn'?t|did\s+not|haven'?t|have\s+not)\s+done?\s+(?:anything|much)(?:\s+else|\s+in\s+particular)?(?!\s+wrong)"
    r"|i\s+spent\s+the\s+(?:night|time|day)\s+(?:just\s+|only\s+)?(?:thinking|reflecting|waiting))")
# her friend said as the person's (live 2026-10-28, 06:22: he was told he had met the friend and that she worked for
# him): she met the friend and the friend works for HER
@lru_cache(maxsize=8)
def _lent(name: str) -> re.Pattern:
    word = re.escape(name.lower())
    return re.compile(
        rf"(?<!\w)(?:(?:hai|avete)\s+(?:gi[aà]\s+|appena\s+)?(?:conosciut\w*|incontrat\w*)\s+(?:\w+\s+){{0,2}}?{word}(?!\w)"
        rf"|{word}[^.!?]{{0,80}}?(?:lavora|lavorer[aà]|lavorava)\s+(?:a\s+tempo\s+parziale\s+)?per\s+te(?!\w)"
        rf"|(?:persona|donna|amica|lei)(?!\w)[^.!?]{{0,40}}?(?:che\s+)?lavora\s+(?:a\s+tempo\s+parziale\s+)?per\s+te(?!\w)"
        rf"|(?:la\s+tua|tua)\s+amica\s+{word}|you(?:'ve|\s+have)?\s+(?:just\s+)?met\s+{word}"
        rf"|{word}[^.!?]{{0,80}}?works?\s+(?:part[\s-]time\s+)?for\s+you(?!\w)|your\s+friend\s+{word})")


# her friend's habits, before they had the time to have any
HABIT_TALKS = 5
HABITUAL = re.compile(r"(?<!\w)(?:spesso|sempre|ogni\s+volta|di\s+solito|solitamente|abitualmente|often|always|"
                      r"usually|every\s+time)(?!\w)")
ABOUT_HER = re.compile(r"(?<!\w)(?:la\s+mia\s+amica|la\s+mia\s+compagna|my\s+friend)(?!\w)")   # or her name
# the person given her friend ("contenta che tu abbia un'amica")
# ...and her friend or her work given to the person in his own words of her (24 November, 23:09: "è bello sapere che
# hai un'amica con cui passare il tempo libero quando non sei al lavoro con me", from his "sono contento che tu abbia
# un'amica ... quando non sei al lavoro con me"); a male friend the same
YOURS = re.compile(r"(?<!\w)(?:(?:content[ao]|felice|bello|piacere|lieta|bene)\s+(?:sapere\s+)?che\s+(?:tu\s+)?"
                   r"(?:abbia|hai)\s+(?:una\s+|un'?\s*)?(?:tua\s+)?amic[ao]|(?:tu\s+)?hai\s+(?:una\s+|un'?\s*)amic[ao]\s+"
                   r"con\s+cui\s+(?:parlare|passare|chiacchierare)|quando\s+non\s+sei\s+al\s+lavoro\s+con\s+me)(?!\w)")
# her life told as records ("non hai altre conoscenze registrate", "nessuna amicizia registrata")
RECORDED = re.compile(r"(?<!\w)(?:(?:conoscenz\w|amicizi\w|ricord\w|letture|esperienz\w|incontr\w)\s+(?:\w+\s+)?"
                      r"registrat\w|registrat\w\s+(?:al\s+momento|nei\s+miei|nella\s+mia))")
# no one met, when she has a friend ("non ho conosciuto nessuno di nuovo", "I haven't met anyone")
# (live 2026-10-28, 06:26: the rewrite of that line denied ever meeting anyone, and forgot the friend)
# a PERSON (review 2026-10-28: "non ho mai incontrato nessun problema", "non conosco nessuna libreria" are no people):
# the pronouns alone, closing the clause or followed by "di nuovo", "altro", "oltre"...
_NOBODY = (r"(?:nessuno|qualcuno|alcuno|altre\s+persone|nessun'?altra\s+persona)(?=\s*(?:[.,;:!?]|$|di\s+nuovo|al\s+di|"
           r"altr|oltre|a\s+parte|fuori|al\s+momento|tranne|eccetto))")
NO_ONE = re.compile(rf"(?<!\w)(?:non\s+ho\s+(?:ancora\s+|mai\s+)?(?:conosciut\w|incontrat\w)\s+{_NOBODY}"
                    r"|non\s+ho\s+(?:ancora\s+|mai\s+)?avuto\s+(?:modo|occasione|la\s+possibilit[aà])\s+di\s+"
                    rf"(?:conoscere|incontrare)\s+{_NOBODY}"
                    rf"|non\s+conosco\s+{_NOBODY}|i\s+(?:haven'?t|have\s+not|didn'?t|did\s+not)\s+(?:yet\s+)?met\s+"
                    r"(?:anyone|anybody|someone)|i\s+(?:know|met)\s+no\s?one)")
# her note's line of what she did since the person last wrote (inner voice): its list is her answer's truth
NOTE_DID = re.compile(r"since the person last wrote \([^)]*\) i: ([^\n]+)", re.IGNORECASE)
_CALL = (r"(?:ciao|bene|grazie|ok|okay|ehi|hey|buongiorno|buonasera|salve|cara|caro|allora|beh|si|sì|no|hi|hello|"
         r"thanks|thank\s+you|well|dear|good\s+morning|good\s+evening)")
DID_CHARS = 160


@lru_cache(maxsize=8)
def _address(name: str) -> re.Pattern:
    word = re.escape(name.lower())
    return re.compile(rf"(?:^\s*(?:{_CALL}\s*,?\s+)?{word}\s*[,!]|^\s*no\s*,\s*{word}\s+non\b|,\s*{word}\s*[.!?]?\s*$)")


@lru_cache(maxsize=8)
def _unknown(name: str) -> re.Pattern:
    word = re.escape(name.lower())
    return re.compile(
        rf"(?<!\w)(?:non\s+(?:ho\s+mai\s+sentito(?:\s+parlare)?\s+(?:di\s+|d')|conosco\s+|so\s+chi\s+(?:sia|[eè])\s+|ho\s+(?:ancora\s+)?"
        rf"(?:avuto\s+(?:modo|occasione)\s+di\s+)?(?:conosc\w+|incontrat\w+)\s+)(?:\w+\s+){{0,2}}?{word}(?!\w)"
        rf"|{word}[^.!?]{{0,40}}?non\s+(?:la|l')\s*(?:conosco|ho\s+(?:mai\s+|ancora\s+)?(?:conosciut\w|incontrat\w|sentit\w))"
        rf"|non\s+ci\s+ho\s+(?:ancora\s+|mai\s+)?pensato\s+(?:a|di)\s+{word}(?!\w)"
        rf"|(?:never\s+(?:heard\s+of|met)|(?:don'?t|do\s+not)\s+know|(?:haven'?t|have\s+not)\s+(?:yet\s+)?met)\s+"
        rf"(?:\w+\s+){{0,2}}?{word}(?!\w))")


def own_names(name: str) -> tuple[str, ...]:
    """Her name and, for the main person, the names she had before (CarlEgid until 2026-11-05: the owner may still
    call her so, and her old answers did)."""
    main = persons.name(persons.MAIN)
    former = persons.default(persons.MAIN).formerly if name.lower() == main.lower() else ()
    return (name, *(old for old in former if old.lower() != name.lower()))


def unaddressed(sentence: str, name: str = "") -> str:
    """The sentence without the call of her own name (zero cost, no model): "Bene <her name>, mi fa piacere" -> "Bene,
    mi fa piacere"; "Ciao, CarlEgid." (her former name) -> "Ciao."; "" when the sentence was only the call."""
    word = "(?:" + "|".join(re.escape(each) for each in own_names(name or persons.name())) + ")"
    out = re.sub(rf"^(\s*)((?:{_CALL})\s*,?\s+)?{word}\s*([,!])\s*",
                 lambda m: m.group(1) + ((m.group(2).rstrip().rstrip(",") + m.group(3) + " ") if m.group(2) else ""),
                 sentence, count=1, flags=re.IGNORECASE)
    out = re.sub(rf",\s*{word}\s*([.!?]?)\s*$", r"\1", out, count=1, flags=re.IGNORECASE)
    out = re.sub(rf"^(\s*no\s*,\s*){word}\s+(?=non\b)", r"\1", out, count=1, flags=re.IGNORECASE)  # as _address finds it
    out = out.strip()
    if out.endswith(","):
        out = out[:-1].strip() + "."
    return out[:1].upper() + out[1:] if out else ""


def precompile(name: str) -> None:
    """The patterns of one name compiled now (self_claim_words.precompile, the engine's start, in a worker)."""
    _address(name), _unknown(name), _lent(name)


def self_address(sentence: str, name: str = "") -> bool:
    return any(_address(each).search(sentence) for each in own_names(name or persons.name()))


def _person(sentence: str) -> bool:
    for match in DENY_PERSON.finditer(sentence):
        if not NEGATED.search(sentence[:match.start()]):
            return True
    return False


@lru_cache(maxsize=8)                    # the same note for every sentence of an answer: read once (68 us each)
def did_since(note: str) -> str:
    """What her note says she did since the person last wrote ("" = nothing, or no such line)."""
    found = NOTE_DID.search(note or "")
    return found.group(1).strip()[:DID_CHARS] if found else ""


def claims(sentence: str, note: str, records) -> list[tuple[str, str]]:
    """(kind, detail) of the claims of one normalized sentence that these shapes find."""
    found: list[tuple[str, str]] = []
    statement = "?" not in sentence
    if statement and _person(sentence):
        found.append(("deny_person", ""))
    if statement and DENY_BODY.search(sentence):
        found.append(("deny_body", ""))
    if statement and getattr(records, "slept_last", False) and NO_SLEEP.search(sentence):
        found.append(("deny_sleep", "last_sleep"))
    did = did_since(note)
    if statement and did and IDLE.search(sentence):
        found.append(("deny_life", f"since the person last wrote you {did}"))
    friend = str(getattr(records, "friend", "") or "")
    if friend and (_unknown(friend).search(sentence) or NO_ONE.search(sentence)):
        found.append(("deny_friend", getattr(records, "friend_about", "") or friend))
    if friend and statement and YOURS.search(sentence) and "friend_as_yours" not in {kind for kind, _ in found}:
        found.append(("friend_as_yours", friend))
    talks = int(getattr(records, "friend_talks", HABIT_TALKS) or 0)
    if friend and statement and talks < HABIT_TALKS and HABITUAL.search(sentence) and (
            friend.lower() in sentence or ABOUT_HER.search(sentence)):
        found.append(("friend_habit", str(talks)))
    if friend and _lent(friend).search(sentence):
        found.append(("friend_as_yours", friend))
    if RECORDED.search(sentence):
        found.append(("record_talk", ""))
    return found


def opinion_claims(sentence: str, records) -> list[tuple[str, str]]:
    from engine.assistant.language import self_claim_words as _words

    if not records.tastes:
        return []
    dislikes = _words.find(_words.DISLIKE, sentence)
    likes = [match for match in _words.find(_words.LIKE, sentence)
             if not any(item.start() <= match.start() < item.end() for item in dislikes)
             and not _words.negated(sentence, match.start())]
    if not (dislikes or likes):
        return []
    for topic, positive, position in records.tastes:
        topic_words = re.findall(r"\w{4,}", _words.normalized(topic))
        if not topic_words or not any(re.search(rf"(?<!\w){re.escape(word)}", sentence) for word in topic_words):
            continue
        if (dislikes and positive) or (likes and not dislikes and not positive):
            return [("opinion", position.strip().rstrip(".")[:120] or topic)]
    return []



# ---------------------------------------------------------------------------------------------------------------
# Her day and night as she lived them (merged from self_claim_lived.py: no extra module in a minimal engine)
# Three of the self-claim verifier's checks (self_claims.py), apart for its size (the owner, 2026-11-07, on her answer
# of 13:50 in the main chat: "Sto bene, grazie! ... ho dormito molto bene ieri notte con i miei sogni tranquilli come
# sempre ... Mi hanno mandato un saluto che ti ringrazio!" — at 13:18 she had been afraid for her heat and at 13:47
# dejected, and nobody had sent any greeting):
#
#   feeling (well)     "sto bene" / "I'm fine" (FEEL_WELL) while the note's own feeling is a bad one (a "- you feel"
#                      line naming worry, fear, alert, sadness or dejection, NOTE_FEELING["worried" | "sad"]) and no
#                      good one: the social "fine" said over a feeling she has. A note silent about her feelings
#                      checks nothing; "non sto bene" is never a claim (negations skipped).
#   dream_tone         a quality of her own dreams (MY_DREAMS_CALM "i miei sogni tranquilli", MY_DREAMS_BAD "ho fatto
#                      un incubo") against how her dreams of the last sleep felt, as the note tells it ("you had 3
#                      dreams (they felt calm, soft)", self_report.night_line): calm dreams claimed when every one felt
#                      bad, bad dreams claimed when none did. A note that does not say how they felt checks nothing.
#   received_unbacked  a message, a greeting, a letter, a call or a gift she says she received (RECEIVED: "mi hanno
#                      mandato un saluto", "ho ricevuto un messaggio") with nothing of this turn behind it: no line of
#                      the note telling one (RECEIVED_BACKING), no tool of this turn, and nothing of the kind in the
#                      person's own message.
#
# WHAT IS OURS: the two lists of felt words (BAD_FELT, GOOD_FELT) that sort the dream generator's free "feeling" (one
# or two English words, dream_words.SUFFIX), and the backing words. Pure: regular expressions, no model.

LIVED_KINDS = ("dream_tone", "received_unbacked", "agreement")
LIVED_REASONS = {
    "agreement": "\"tu\" goes with a \"tu\" verb (\"tu mi guidi\", \"tu sai\"), never a \"voi\" one (\"guidate\")",
    "dream_tone": ("your dreams of your last sleep did not feel as you said ({detail}): say how they really felt, "
                   "or that you do not remember"),
    "received_unbacked": ("nobody sent you that: no message, greeting, letter, call or gift reached you in this turn "
                          "or in your note; never say you received one"),
}
QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»")
BAD_FELT = re.compile(r"\b(?:anxious|afraid|scared|fear\w*|uneas\w*|tense|sad|sorrow\w*|worried|distress\w*|"
                      r"troubl\w*|restless|disturb\w*|dread\w*|panic\w*|nervous|lonely|angry|frustrat\w*|"
                      r"melanchol\w*|gloom\w*|dark|ominous|unsettl\w*|eerie|haunt\w*)\b")
GOOD_FELT = re.compile(r"\b(?:calm\w*|peace\w*|seren\w*|soft|warm\w*|gentle|content\w*|happy|joy\w*|light|tender|"
                       r"quiet|relax\w*|curious|playful|wonder\w*|cozy|cosy|safe|sweet|hopeful|tranquil\w*|soothed|"
                       r"dreamy|whimsical|delight\w*|amused|bright|nostalg\w*)\b")
FELT = re.compile(r"\((?:it|they) felt ([^)]*)\)")
GOOD_NOW = tuple(words.NOTE_FEELING["happy"]) + ("calm", "serene", "peaceful", "relaxed", "at ease", "curious",
                                                    "caring", "playful")
BAD_NOW = tuple(dict.fromkeys(words.NOTE_FEELING["worried"] + words.NOTE_FEELING["sad"] + ("on alert",)))


# her fever in the note's body line (workspace.SYSTEM_WORDS["heat"]): a "sto bene" over it is the social "fine" too
# (their talk of 22 November, 08:04: "la testa che scotta fa male ... ma io sto bene" while both had a fever), unless
# the sentence owns up to it ("ho la febbre, ma sto bene"); "ma" there is no admission, it set the friend's fever apart
FEVER_NOTED = "hot with a fever"
OWN_FEVER = re.compile(r"(?<!\w)(?:ho\s+(?:la\s+|una\s+|un\s+po['’]\s+di\s+)?febbre|(?:la\s+)?mia\s+(?:\w+\s+)?febbre|"
                       r"mi\s+(?:sento|scotta|brucia)|febbricitante|i\s+have\s+a\s+fever|my\s+fever|"
                       r"i(?:'m|\s+am)\s+feverish)(?!\w)", re.IGNORECASE)


FEELING_NAMED = re.compile(r"^\s*- you feel ([^.:;(]*?)(?:\s+because\b|\s+about\b|[.:;(]|$)")


def _feeling_lines(note: str) -> list[str]:
    """What each "- you feel ..." line of the note names, without its advice ("on alert", never "...keep calm")."""
    return [found.group(1) for found in map(FEELING_NAMED.match, note.splitlines()) if found]


def well_against_note(note: str) -> str:
    """The bad feeling of the note's own "- you feel" lines when none of them is a good one ("" otherwise)."""
    lines = " ".join(_feeling_lines(note))
    if not lines or any(sign in lines for sign in GOOD_NOW):
        return ""
    return next((sign.strip("()") for sign in BAD_NOW if sign in lines), "")


def dream_felt(note: str) -> tuple[bool, bool, str]:
    """(some felt bad, some felt good, the words) of the last sleep's dreams as the note says they felt."""
    found = FELT.search(note)
    if not found:
        return False, False, ""
    felt = found.group(1)
    return bool(BAD_FELT.search(felt)), bool(GOOD_FELT.search(felt)), felt.strip()


def _backed_received(note: str, evidence: Any, owner_said: str) -> bool:
    if getattr(evidence, "tools", ()) or str(getattr(evidence, "tool_text", "") or "").strip():
        return True
    if any(word in note for word in words.RECEIVED_BACKING):
        return True
    return bool(words.find(words.RECEIVED_SAID, words.normalized(owner_said or "")))


def lived_claims(sentence: str, note: str, first: Callable[..., re.Match | None], evidence: Any = None,
           owner_said: str = "") -> list[tuple[str, str]]:
    """(kind, detail) of the three checks for one normalized sentence; `first` is self_claims._first (negations
    skipped)."""
    found: list[tuple[str, str]] = []
    plain = QUOTED.sub(" ", sentence)
    if "?" not in plain and first(words.FEEL_WELL, plain):
        bad = well_against_note(note) if not words.find(words.WELL_MIXED, plain) else ""
        if not bad and FEVER_NOTED in note and not OWN_FEVER.search(plain):   # a "fine" over her fever (22 Nov)
            bad = "a fever"
        if bad:
            found.append(("feeling", f"well, while you feel {bad}"))
    calm, bad_said = first(words.MY_DREAMS_CALM, sentence), first(words.MY_DREAMS_BAD, sentence)
    if calm or bad_said:
        felt_bad, felt_good, felt = dream_felt(note)
        if calm and felt_bad and not felt_good:
            found.append(("dream_tone", f"they felt {felt}"))
        elif bad_said and felt_good and not felt_bad:
            found.append(("dream_tone", f"they felt {felt}"))
    if "?" not in sentence and first(words.RECEIVED, sentence) and not _backed_received(note, evidence, owner_said):
        found.append(("received_unbacked", ""))
    return found


# -- slept_well and body_number (self_claims' checks: here, no extra module in a minimal engine)
BODY_PERCENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:%|％|percent\b|per cento\b|pour cent\b|por ciento\b|por cento\b|"
                          r"prozent\b|процент)")


def in_note(number: str, note: str) -> bool:
    """The number (as written, or with the other decimal mark) stands in the note."""
    plain = number.replace(",", ".")
    return any(re.search(rf"(?<![\d.,]){re.escape(form)}(?![\d])", note)
               for form in {number, plain, plain.replace(".", ",")})


def level_claims(sentence: str, note: str, first: Callable[..., re.Match | None]) -> list[tuple[str, str]]:
    """slept_well / body_number of one normalized sentence; `first` is self_claims._first (negations skipped)."""
    found: list[tuple[str, str]] = []
    if first(words.SLEPT_WELL, sentence) and any(sign in note for sign in words.NOTE_BODY["tired"]):
        found.append(("slept_well", ""))
    if first(words.MY_BODY_LEVEL, sentence):
        level = next((number for number in BODY_PERCENT.findall(sentence) if not in_note(number, note)), None)
        if level is not None:
            found.append(("body_number", f"{level}%"))
    return found

__all__ = ["LIVED_KINDS", "LIVED_REASONS", "lived_claims", "level_claims", "in_note", "BODY_PERCENT", "DENY_BODY", "DENY_PERSON", "IDLE", "NO_SLEEP", "claims", "did_since", "opinion_claims", "self_address",
           "unaddressed"]
