"""
A correction kept as a GENERAL rule (the owner, 2026-12-18): "the horse's legs float, from now on keep things on the
ground" becomes "In any 3D scene, keep every object on the ground", never "Keep the horse on the ground".

The learner's background rewrite (learner.py refine: the same one model call as before; common.py LEARN_PROMPT now
asks for the general principle) is checked here with no model call:

  instance   the rule names a thing of the triggering exchange (the assistant's previous message, its reply, the
             user's other sentences) that the user's own words do not name: a word that is neither a function word
             nor a general word (GENERAL: kinds of work and things, "every", "always"...), an identifier, a number;
  dropped    it leaves out most of the user's key terms (stems: "oggetti" keeps "oggetto");
  turned     the user's words say "not / never" and the rule no longer does;
  long       it is much longer than the user's words (a rule that adds duties nobody stated).

A rule with a problem is asked again once (RETRY_PROMPT: short, strict JSON, made for small local models); if the
second answer fails too, or the model fails, the rule is the user's own words (own_words): never lost, never empty,
never a thing of this one case. The result says which (generalised True: the model's general rule was kept), so the
learner can show "General rule: ... / Your words: ..." with Keep general / Keep my words / Edit (proposals.py).

When the user's message carries no words of the rule (an undone change, a discarded plan) there is nothing to compare
with: the model's wording stays a proposal the user confirms, as before.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Awaitable, Callable

from engine.memory.correction_learner.common import CORRECTION_LEAD, MAX_RULE_CHARS
from engine.memory.correction_learner.rules import parse_rule
from engine.memory.correction_learner.signals import _sentences, clean_user_text, heuristic_rule

RETRY_PROMPT = """Rewrite this rule as ONE general imperative sentence that holds for every case of the same kind.
User's words: "{own}"
Your rule: "{rule}"
Problem: {problem}
Keep the user's words and meaning, add no new duty, write in the user's language.
Answer ONLY with JSON: {{"rule": "..."}}"""

MIN_KEY_TERMS = 2                    # fewer key terms in the rule's sentence: the user's whole message is his words
MAX_KEPT_NEEDED = 3                  # at most this many of the user's key terms must survive the rewrite
LONG_FACTOR, LONG_FLOOR = 2.5, 40    # a rule longer than this (words) adds what nobody said
STEM = 5

_WORD = re.compile(r"[^\W_][\w'’.\-/]*", re.UNICODE)

# Function words of the interface's main languages: never a thing of the case, never a key term
STOPWORDS = frozenset("""
a an the and or but if then than that this these those there here it its it's i you he she we they me him her us them
my your his our their to of in on at by for from with without into onto over under about as is are was were be been
being do does did done have has had will would shall should can could may might must need needs not no nor never
always also only just very more most less least so such too again once all any each every some other another same
own please when while where which who whom whose what how why after before during until up down out off now just yet
il lo la i gli le un uno una di da in con su per tra fra a e o ma se che chi cui non né mai sempre anche solo
del dello della dei degli delle al allo alla ai agli alle dal dallo dalla dai dagli dalle nel nello nella nei negli
nelle sul sullo sulla sui sugli sulle col coi è sono era erano sia siano essere ha hanno avere fare fai fa
deve devono devi dovresti dovete puoi può possono vuoi voglio questo questa questi queste quello quella quelli quelle
ogni ciascun ciascuno ciascuna tutto tutti tutta tutte qualsiasi qualunque altro altra altri altre stesso stessa
come quando dove mentre prima dopo poi già ancora più meno molto molti molta molte poco per favore grazie ti mi ci vi si
el los las unos unas del al con sin por para sobre entre y o pero si que no nunca siempre también todo todos cada
le les des du au aux avec sans pour sur entre et ou mais si que ne pas jamais toujours aussi tout tous chaque
der die das den dem des ein eine einen einem einer und oder aber wenn dass nicht nie immer auch alle jede jeder
jedes mit ohne für auf über unter
remember ricorda ricordati ricordatelo ricordalo d'ora ora adesso avanti poi favore prego next time volta prossima
future futuro going forward now
o os as um uma uns umas do da dos das no na nos nas com sem para por e ou mas se que não nunca sempre também
todo toda todos todas cada
""".split())

# General words: the kinds of work, of things and of cases a general rule names (a rule may bring them in even when
# only the exchange used them: "scene" for the horse's scene). Stems, so the inflections match.
GENERAL = frozenset("""
3d 2d scene scena escena object oggett objet objekt element elemen item thing cosa cose case caso casi kind tipo
type sort class classe genere categor every ogni any qualsias qualunq each always sempre never mai whenever
image immagin imagen picture foto photo video clip animat frame render model modell mesh texture material materia
light luce lumin shadow ombra camera ground terren suolo floor pavimen sky cielo color colore colour size dimension
scale scala position posizi motion moviment animaz sound suono audio music musica song canzon voice voce speech
text testo word parola parole sentence frase paragraph paragraf section sezion title titol heading list lista elenco
table tabell chart grafic diagram document documen report page pagina file cartell folder director path percors
code codice function funzion method metodo variable variabil name nome class modul module package librer library
test commit branch error errore bug warning log output input result risult answer rispost reply message messagg
email mail chat conversa question domand request richiest task compito step passo tool strument agent agente
command comando script program programm project progett language lingua linguag english inglese italian italian
format formato style stile tone tono comment comment note nota summary riassunt explanation spiegaz example esempi
source fonte link date data time tempo hour orario number numero unit unità value valore data dati
user utente person persona write scrivi scriver use usa usare usar check controll verify verific ask chiedi
add aggiung remove rimuov delete cancell change cambi modify modific keep tieni mantien show mostr explain spieg
make crea creat build costru place metti mettere put stand appogg touch tocca toccar follow segui avoid evita
before prima after dopo first primo last ultimo short breve brev long lungh simple semplic clear chiar
""".split())

NEGATIONS = frozenset("""not no never don't dont doesn't isn't avoid stop without non mai niente nessun nessuna nessuno
evita evitare smetti smettere senza nunca jamais nicht nie kein keine keinen não sem ne""".split())


# --------------------------------------------------------------------------- #
# Words
# --------------------------------------------------------------------------- #

def fold(text: str) -> str:
    """Lower case without accents (so "città" and "citta" are one word)."""
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).replace("’", "'")


def _elided(token: str) -> str:
    """"l'oggetto" -> "oggetto", "dell'immagine" -> "immagine" ("don't" stays)."""
    head, _, tail = token.partition("'")
    return tail if tail and len(tail) >= 3 and len(head) <= 5 and "'" not in tail else token


def words(text: str) -> list[str]:
    found = (_elided(token.strip(".-/'")) for token in _WORD.findall(fold(text)))
    return [token for token in found if token]


def _same(a: str, b: str) -> bool:
    """Two words are the same term: equal, or one stem (STEM letters, or all but the last two of a shorter word)."""
    if a == b:
        return True
    if not a[:1].isalpha() or not b[:1].isalpha():
        return False
    shorter = min(len(a), len(b))
    n = min(STEM, max(3, shorter - 2))
    return shorter >= 4 and a[:n] == b[:n]


def _contains(vocabulary: list[str], word: str) -> bool:
    return any(_same(word, other) for other in vocabulary)


def _identifier(word: str) -> bool:
    return any(ch in word for ch in "._/") or any(ch.isdigit() for ch in word)


def general(word: str) -> bool:
    return word in STOPWORDS or word in NEGATIONS or any(word.startswith(stem) for stem in GENERAL)


def key_terms(text: str) -> list[str]:
    """The words that carry the user's rule (no function word, no lead-in, no "please")."""
    found: list[str] = []
    for word in words(CORRECTION_LEAD.sub("", str(text or ""), count=1)):
        if (len(word) >= 3 or _identifier(word)) and word not in STOPWORDS and word not in NEGATIONS \
                and not _contains(found, word):
            found.append(word)
    return found


def own_words(sentence: str, user_text: str) -> str:
    """The user's own rule: his sentence without the lead-in; his whole message when that sentence carries too few
    words of its own ("Remember it from now on.")."""
    rule = heuristic_rule(sentence) if str(sentence or "").strip() else ""
    if len(key_terms(rule)) >= MIN_KEY_TERMS:
        return rule
    whole = " ".join(_sentences(clean_user_text(user_text)))
    whole = heuristic_rule(whole) if whole else ""
    return whole if len(key_terms(whole)) > len(key_terms(rule)) else rule


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #

def instance_terms(rule: str, own: str, exchange: list[str]) -> list[str]:
    """Words of the rule that only the exchange has: things of this one case."""
    mine = words(own)
    seen = [word for text in exchange for word in words(text)]
    found = []
    for word in words(rule):
        if len(word) < 3 and not _identifier(word):
            continue
        if _contains(mine, word) or word in GENERAL or (general(word) and not _identifier(word)):
            continue
        if _contains(seen, word) and word not in found:
            found.append(word)
    return found


def problems(rule: str, own: str, exchange: list[str]) -> list[str]:
    """What is wrong with a rewritten rule ([] = keep it)."""
    rule = " ".join(str(rule or "").split())
    if not rule:
        return ["it is empty"]
    found = []
    named = instance_terms(rule, own, exchange)
    if named:
        found.append(f"it names {', '.join(named[:6])}, which belong only to this case")
    terms = key_terms(own)
    if terms:
        kept = [term for term in terms if _contains(words(rule), term)]
        needed = min(MAX_KEPT_NEEDED, math.ceil(len(terms) / 2))
        if len(kept) < needed:
            missing = [term for term in terms if term not in kept]
            found.append(f"it leaves out the user's words {', '.join(missing[:6])}")
    negative = words(CORRECTION_LEAD.sub("", own, count=1))             # a leading "No," is not part of the rule
    if any(word in NEGATIONS for word in negative) and not any(word in NEGATIONS for word in words(rule)):
        found.append("it drops the user's 'not' / 'never'")
    if len(words(rule)) > max(LONG_FLOOR, LONG_FACTOR * len(words(own))):
        found.append("it is much longer than the user's words")
    return found


def differs(rule: str, own: str) -> bool:
    """The general rule says more than a new wording of the user's words (the user is asked which one to keep)."""
    content = lambda text: {word for word in words(text) if word not in STOPWORDS and len(word) >= 3}   # noqa: E731
    return bool(own.strip()) and content(rule) != content(own)


def _one_line(text: str) -> str:
    return " ".join(str(text or "").split())[:MAX_RULE_CHARS]


async def settle(data: dict | None, own: str, exchange: list[str],
                 ask: Callable[[str], Awaitable[str | None]] | None = None) -> dict | None:
    """
    The model's answer with its rule checked: kept (generalised True), asked again once (ask(prompt) -> the model's
    text), or replaced by the user's own words (generalised False). own: the user's words ("" = none: unchecked).
    Extra keys: own_words, generalised, problems.
    """
    if data is None or not data.get("durable") or not str(data.get("rule") or "").strip():
        return data
    data = dict(data)
    rule = _one_line(data["rule"])
    if not own.strip():
        data.update(rule=rule, own_words="", generalised=True, problems=[])
        return data
    wrong = problems(rule, own, exchange)
    if wrong and ask is not None:
        try:
            again = parse_rule(await ask(RETRY_PROMPT.format(own=own[:400], rule=rule, problem="; ".join(wrong))) or "")
        except Exception:                                      # the model failed: the user's words below
            again = None
        second = _one_line((again or {}).get("rule") or "")
        if second and not problems(second, own, exchange):
            rule, wrong = second, []
    if wrong:
        rule = _one_line(own)
        named = [term for text in (data.get("why"), data.get("how_to_apply")) for term in
                 instance_terms(str(text or ""), own, exchange)]
        if named:                                              # its reasons name the case too: not kept
            data["why"] = data["how_to_apply"] = ""
    data.update(rule=rule, own_words=_one_line(own), generalised=not wrong, problems=wrong)
    return data
