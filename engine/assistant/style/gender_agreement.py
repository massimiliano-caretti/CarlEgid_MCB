"""
Her own grammatical gender in an Italian answer, fixed after the answer (the owner's fix 4 of 2026-10-16;
agent.gender_agreement_fix, off by default). Since 24 November one part is always on, a plain repair: in a personal
turn the speaker's words about the speaker after a frame of "io" take the speaker's gender (person.json) by the
dictionary, not a list (self_gender.agreed: a man's "sono soddisfatta", a woman's "mi sento stanco"); with the switch
on it follows the list's fix.

Found live (qwen3.5:4b, conversation 00000000, seq 9072-9090) with agent.assistant_gender feminine: "Sono un po'
affaticato", "Non sono perfetto", "mi sono ripensato", "a me stesso". The gender line DOES reach these turns (it is
the line after the identity of every orchestrator prompt, assistant_identity.gender_line; verified by rebuilding the
personal turn's prompt through the ChatRunner with fakes, tests/unit/assistant/style/test_gender_agreement.py): a small
model does not always follow it, and its own earlier masculine answers in the history pull it back.

THE FIX (CONSERVATIVE, Italian only; with assistant_gender feminine)
  Only a FIRST-PERSON self-reference whose subject can only be "io": a word of the closed list PAIRS right after
  "sono", "non sono", "ero", "sarò", "sarei", "rimango", "resto" (never "il / del / per il resto"), "divento",
  "mi sento", "mi sentivo", "mi sono", "mi trovo"
  (an optional adverb between: "un po'", "molto", "così"...; "sono stato contento" -> "sono stata contenta"; a
  second word of the list joined by "e" / "ma" follows the first), and "me stesso" / "io stesso"; never after an
  object pronoun ("me lo sono chiesto": the participle agrees with "lo"). In
  Italian a singular masculine adjective right after "sono" can only agree with "io" (third person plural would be
  "sono stanchi"), so the person's words ("sei stanco", "Alex è stanco") are never touched. Nothing inside
  quotes ("...", “...”, «...») or code (``` blocks, `inline`). Invariable words ("felice", "triste") are not in the
  list: nothing to change. The list is PAIRS (masculine>feminine, "|" between pairs) and the Italian catalog's
  translation of it (interface/i18n/it.json): the owner may extend it there; the other catalogs copy the source.

THE CHAIN (live 2026-10-30): "Sono funzionante e pronto", "soddisfatta ... e pronto": a word that does not change
  ("funzionante", INVARIABLE) or already feminine carries the chain on, and "e pronto a" (READY) follows a frame of the
  same sentence. HER GENDER DENIED (live 2026-10-24, seq 10019, "non ho un genere definito"): one rewrite (denial_note).

HER DREAM TOLD AS THE PERSON'S (own_dream, 2026-10-24): in an answer to a question about her dreams that narrates a
  dream in the first person ("avevo visto", "ho sognato"), "il tuo (ultimo) sogno" becomes "il mio"; never when the
  person tells a dream of their own, never "il tuo sogno di partire" (a wish).

WHAT IT CANNOT FIX (said honestly)
  - a word not in the list, or after a verb not listed ("mi hanno trovato pronto", "sto qui seduto");
  - reported speech without quotes ("mi hai detto: sono stanco" becomes "stanca");
  - pronouns and articles about herself ("lo stesso", "uno che...", "un assistente": a noun is not an adjective);
  - past participles with avere (they do not agree: nothing to fix) and other languages (Spanish, French, Portuguese,
    German, Russian...: only Italian is handled);
  - an ambiguous "solo" ("sono solo un assistente" = only): never changed.

A PERSONAL TURN: the main loop streamed to the person, not coding, plan or a delegated run (answer_names.personal_turn),
not a network user's turn (restricted) and not an unattended callback. Never raises: a failure delivers the answer.
"""

from __future__ import annotations

import asyncio
import logging
import re
from functools import lru_cache
from typing import Any

from engine.core.i18n import _catalog, mark
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

PAIRS = mark("stanco>stanca|affaticato>affaticata|contento>contenta|pronto>pronta|sicuro>sicura|perfetto>perfetta|"
             "stato>stata|arrivato>arrivata|convinto>convinta|curioso>curiosa|emozionato>emozionata|"
             "preoccupato>preoccupata|dispiaciuto>dispiaciuta|onorato>onorata|grato>grata|lieto>lieta|"
             "sorpreso>sorpresa|confuso>confusa|incuriosito>incuriosita|tranquillo>tranquilla|sereno>serena|"
             "sincero>sincera|nato>nata|rimasto>rimasta|andato>andata|venuto>venuta|tornato>tornata|"
             "cresciuto>cresciuta|abituato>abituata|occupato>occupata|impegnato>impegnata|certo>certa|"
             "sveglio>sveglia|addormentato>addormentata|riposato>riposata|orgoglioso>orgogliosa|fiero>fiera|"
             "deluso>delusa|annoiato>annoiata|agitato>agitata|nervoso>nervosa|ansioso>ansiosa|rilassato>rilassata|"
             "concentrato>concentrata|distratto>distratta|diventato>diventata|cambiato>cambiata|"
             "migliorato>migliorata|felicissimo>felicissima|contentissimo>contentissima|entusiasta>entusiasta|"
             "sentito>sentita|ripensato>ripensata|accorto>accorta|chiesto>chiesta|domandato>domandata|"
             "divertito>divertita|dimenticato>dimenticata|ricordato>ricordata|svegliato>svegliata|"
             "fermato>fermata|stancato>stancata|sbagliato>sbagliata|spiegato>spiegata|perso>persa|"
             "innamorato>innamorata|commosso>commossa|soddisfatto>soddisfatta|motivato>motivata|"
             "interessato>interessata|attento>attenta|felice>felice|"
             "fresco>fresca|vivo>viva|caldo>calda|freddo>fredda|sollevato>sollevata|rallentato>rallentata|"
             "surriscaldato>surriscaldata|spaventato>spaventata|impaurito>impaurita|stressato>stressata|ispirato>ispirata|"
             "pensieroso>pensierosa|colpito>colpita|assonnato>assonnata|attivo>attiva|calmo>calma|allegro>allegra|"
             "carico>carica|bloccato>bloccata|rinato>rinata|rigenerato>rigenerata|lento>lenta|"
             "onesto>onesta|chiaro>chiara|diretto>diretta|aperto>aperta|franco>franca|preciso>precisa|"
             "costretto>costretta|obbligato>obbligata|tenuto>tenuta|seduto>seduta|fermo>ferma|zitto>zitta|"
             "concentratissimo>concentratissima|curiosissimo>curiosissima|stanchissimo>stanchissima|umano>umana|"
             "finito>finita|"
             # 22 November: "Bravo!" to a woman friend, "mi ha lasciato un po' amaro"
             "bravo>brava|bravissimo>bravissima|amaro>amara|amareggiato>amareggiata")
FRAMES = ("non sono", "sono", "ero", "sarò", "sarei", "rimango", "mi sento", "mi sentivo", "mi sono", "mi trovo",
          # live 2026-10-24 "devo essere onesto": a first-person modal before "essere" has "io" as its subject
          "devo essere", "voglio essere", "posso essere", "dovrei essere", "vorrei essere", "potrei essere",
          "cerco di essere", "preferisco essere", "devo restare", "voglio restare",
          # their talk of 11 November, 02:00 (the main person): "cerco di capire come stare calmo": her own staying calm
          "cerco di stare", "come stare", "devo stare", "voglio stare", "provo a stare", "cerco di restare",
          "cerco di rimanere",
          # live 2026-10-24 23:09 (lfm2.5:8b) "qui resto concentrato": first-person restare / rimanere, not "il resto"
          "resto", "resterò", "rimarrò", "rimanevo", "restavo", "divento", "diventerò", "mi faccio",
          "sto",                                         # live 2026-11-02: "Sto soddisfatto, anche se un po' stanco"
          # their talk of 8 November: "mi fai curioso": what makes HER so agrees with her too
          "mi fai", "mi fa sentire", "mi fai sentire", "mi rendi", "mi rende", "mi hai reso", "mi ha reso",
          "mi lasci", "mi lascia", "mi hai lasciato", "mi ha lasciato",
          # their talk of 11 November (the main person): "sentendomi soddisfatto": a gerund or an infinitive of her own
          "sentendomi", "trovandomi", "sentirmi", "trovarmi")
DIRECT = ("stato", "sentito", "rimasto", "diventato")   # their next word agrees too ("sono stato contento")
ADVERBS = ("un po'", "un po’", "un pochino", "un tantino", "molto", "così", "davvero", "abbastanza", "troppo",
           "piuttosto", "ancora", "sempre", "già", "anche", "proprio", "tanto", "più", "meno", "veramente",
           "parecchio", "alquanto", "assai", "decisamente", "particolarmente", "un po' più", "ormai", "quasi",
           "di nuovo", "ora", "adesso", "oggi", "stasera", "finalmente",          # live 2026-10-23: "mi sento di nuovo più"
           # live 2026-10-24: "Sono leggermente curioso"
           "leggermente", "estremamente", "incredibilmente", "profondamente", "sinceramente", "sicuramente",
           "totalmente", "completamente", "pienamente", "assolutamente", "davvero molto", "ancora più", "molto più",
           "un po' meno", "comunque", "qui", "lì", "sempre più", "mai",
           "appena", "da poco", "subito")                # live 2026-11-03: "Mi sono appena tornato a casa"
JOINS = ("e", "ed", "ma", "ma anche", "e anche", "o", ", e", ", ma", "anche se", ", anche se", ", ma anche")
OBJECT_CLITIC = re.compile(r"(?<!\w)(?:lo|la|li|le|l')\s*$", re.IGNORECASE)   # "me lo sono chiesto": the object
ARTICLE = re.compile(r"(?<!\w)(?:il|del|al|dal|nel|sul|col|un|per il|tutto il)\s*$", re.IGNORECASE)   # "il resto"
# "certo" as an adverb (certainly) after a frame is not about her (review 2026-10-29): "Ci sono certo dei limiti"
# (there are), "Non sono certo un esperto" (certainly not); "sono certo che / di" and a closing "sono certo" are
# the adjective (I am sure) and agree
THERE_IS = re.compile(r"(?<!\w)c(?:i\s+|')$", re.IGNORECASE)
ADVERBIAL_NEXT = re.compile(r"\s+(?:un|uno|una|un'|il|lo|la|i|gli|le|l'|dei|degli|delle|del|della|dello|questo|"
                            r"questa|quello|quella|niente|nulla|non|più|meno|tutto|tutti|tutta|tutte|nessun|"
                            r"nessuno|nessuna|qui|lì|io)(?!\w)", re.IGNORECASE)
SELF_PRONOUNS = {"me stesso": "me stessa", "io stesso": "io stessa"}
PROTECTED = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
WORD = r"[A-Za-zÀ-ÿ]+"
INVARIABLE = re.compile(r"(?:nte|bile)$")
# live 2026-11-02 (Telegram, qwen3.5:4b): "Non sono mai riuscito": a singular masculine past participle after a frame
# of hers agrees with "io" too, listed or not ("sono partito", "mi sono addormentato")
PARTICIPLE = re.compile(r"^[a-zà-ù]{2,}(?:at|ut|it)o$")
NOT_PARTICIPLES = {"subito", "dito", "sito", "invito", "merito", "credito", "debito", "abito", "limito", "evito",
                   "ospito", "spirito", "minuto", "saluto", "aiuto", "rifiuto", "tributo", "istituto", "statuto",
                   "contributo", "risultato", "mercato", "stato", "fiato", "lato", "dato", "piatto"}
READY = re.compile(r"(?<![\w])(?:e|ed|ma)\s+(?P<word>pronto)(?=\s+ad?\s)", re.IGNORECASE)
DENIED = re.compile(r"(?<!\w)(?:non\s+ho\s+(?:un\s+|alcun\s+|nessun\s+)?(?:genere|sesso)|senza\s+(?:un\s+)?genere|"
                    r"non\s+posso\s+confermare\s+alcuna\s+identità\s+femminile|i\s+have\s+no\s+gender|"
                    r"i\s+don't\s+have\s+a\s+gender)(?!\w)", re.IGNORECASE)
DENIAL_NOTE = ("[System note] Your answer says you have no gender. Your identity is feminine: write the answer again "
               "and say so plainly as yourself (you are not a human woman, and you need not say that unless asked).")


@lru_cache(maxsize=1)
def pairs() -> dict[str, str]:
    """masculine -> feminine: the source list and the Italian catalog's (the owner may extend it there)."""
    found: dict[str, str] = {}
    for text in (PAIRS, _catalog("it").get(PAIRS, "")):
        for pair in str(text or "").split("|"):
            masculine, _, feminine = pair.partition(">")
            masculine, feminine = masculine.strip().lower(), feminine.strip().lower()
            if masculine and feminine and masculine != "solo":
                found[masculine] = feminine
    return found


def _alternatives(items) -> str:
    return "|".join(re.escape(item).replace(r"\ ", r"\s+") for item in sorted(items, key=len, reverse=True))


@lru_cache(maxsize=4)
def _patterns(frames: tuple = FRAMES, pronouns: tuple = tuple(SELF_PRONOUNS)) -> tuple[re.Pattern, re.Pattern,
                                                                                         re.Pattern, re.Pattern]:
    adverbs = rf"(?:(?:{_alternatives(ADVERBS)})\s+)*"
    frame = re.compile(rf"(?<!\w)(?:{_alternatives(frames)})\s+{adverbs}(?P<word>{WORD})(?!\w)", re.IGNORECASE)
    joined = re.compile(rf"\s*(?:{_alternatives(JOINS)})\s+{adverbs}(?P<word>{WORD})(?!\w)", re.IGNORECASE)
    direct = re.compile(rf"\s+{adverbs}(?P<word>{WORD})(?!\w)", re.IGNORECASE)
    pronoun = re.compile(rf"(?<!\w)(?:{_alternatives(pronouns)})(?!\w)", re.IGNORECASE)
    return frame, joined, direct, pronoun


def _cased(original: str, replacement: str) -> str:
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    return replacement[:1].upper() + replacement[1:] if original[:1].isupper() else replacement


def _carries(word: str, table: dict | None = None) -> bool:
    """A word after a frame that keeps the chain going with nothing to change: invariable, or already feminine."""
    return word.lower() in set((table or pairs()).values()) or INVARIABLE.search(word.lower()) is not None


def _protected(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in PROTECTED.finditer(text)]


# "Ho ragione, <name>" / "Ho ragione <name>" / "Ho ragione tu" opening a sentence means "Hai ragione" (found live
# 2026-10-23, many times): the person is right, not she; "ho ragione di credere" (a reason to believe) is never touched
YOU_ARE_RIGHT = re.compile(r"(?:(?<=^)|(?<=[.!?:]\s)|(?<=\n))(Ho) ragione(?=\s*(?:,|!|\.|;|tu\b|[A-ZÀ-Ý][a-zà-ÿ]+\b))",
                           re.MULTILINE)


# Her dream told as the person's (live 2026-10-24, lfm2.5:8b, asked to tell some dream of hers, she began with "il
# tuo ultimo sogno" and went on in the first person): in an answer to a question about HER
# dreams, "tuo / tuoi sogno/i" is hers; never when the person tells a dream of their own
YOUR_DREAM = re.compile(r"(?<!\w)(tuo|tuoi)(\s+(?:ultimo|ultimi|recente|recenti|primo|stesso)?\s*)(sogn[oi]|incub[oi])(?!\w)",
                        re.IGNORECASE)
# ... and only when the answer narrates a dream in the first person (her dream, not the person's wish)
NARRATED = re.compile(r"(?<!\w)(?:ho sognato|avevo visto|ho visto|mi trovavo|ero in|ero su|camminavo|volavo|"
                      r"ho fatto un sogno|nel sogno|nel mio sogno|sognavo)(?!\w)", re.IGNORECASE)
WISH = re.compile(r"\s+di\s+[a-zà-ÿ]+(?:are|ere|ire)\b", re.IGNORECASE)   # "il tuo sogno di partire": a wish
ASKS_DREAMS = re.compile(r"\b(sogn\w*|sogno|incub\w*|dream\w*|nightmare\w*)\b", re.IGNORECASE)   # a request about dreams


def own_dream(text: str, request: str) -> str:
    """"il tuo ultimo sogno" -> "il mio ultimo sogno" when the request asked about her dreams (see YOUR_DREAM)."""
    from engine.memory.self_statements import TOLD

    if not text or not NARRATED.search(text) or not ASKS_DREAMS.search(request or "") or TOLD.search(request or "") or \
            re.search(r"(?<!\w)(?:mio|miei)\s+(?:\w+\s+)?sogn", request or "", re.IGNORECASE):
        return text
    spans = _protected(text)

    def mine(match: re.Match) -> str:
        if any(a <= match.start() < b for a, b in spans) or WISH.match(text, match.end()):
            return match.group(0)
        word = "mio" if match.group(1).lower() == "tuo" else "miei"
        return _cased(match.group(1), word) + match.group(2) + match.group(3)
    return YOUR_DREAM.sub(mine, text)


# live 2026-11-02: "Non mi sento solo.": at the end of a clause it can only be the adjective ("mi sento solo stanca": only)
LONELY = re.compile(r"(?<!\w)(mi\s+sent(?:o|ivo)\s+(?:(?:un\s+po[''’]|molto|così|meno|più|troppo)\s+)?)solo(?=\s*(?:[.,;:!?\n]|$))",
                    re.IGNORECASE)


def fix(text: str) -> str:
    """Her Italian masculine self-references made feminine (see the module docstring); anything else unchanged."""
    if not text:
        return text
    spans_lonely = _protected(text)
    text = LONELY.sub(lambda m: m.group(0) if any(a <= m.start() < b for a, b in spans_lonely)
                      else f"{m.group(1)}sola", text)
    spans_before = _protected(text)
    text = YOU_ARE_RIGHT.sub(lambda m: m.group(0) if any(a <= m.start() < b for a, b in spans_before)
                             else "Hai ragione", text)
    return _agree(text, FRAMES, SELF_PRONOUNS, pairs(), PARTICIPLE, "a", NOT_PARTICIPLES, DIRECT, ready=True)


# a word of hers further on in the same clause, after "ma (anche)" / "e (anche)" (their talk of 11 November: a
# masculine "soddisfatto" then "ma anche ... frustrato" in one clause of hers): after a word of hers, never past a comma
FAR = 80
CLAUSE_END = re.compile(r"[.,;:!?\n]")


@lru_cache(maxsize=1)
def _far() -> re.Pattern:
    adverbs = rf"(?:(?:{_alternatives(ADVERBS)})\s+)*"
    return re.compile(rf"\s(?:ma\s+anche|e\s+anche|ma|ed|e)\s+{adverbs}(?P<word>{WORD})(?!\w)", re.IGNORECASE)


class _Shifted:
    """A match of the clause moved to its place in the whole text (change() reads only group/start/end of "word")."""

    def __init__(self, match: re.Match, offset: int):
        self.match, self.offset = match, offset

    def group(self, name: str) -> str:
        return self.match.group(name)

    def start(self, name: str = "word") -> int:
        return self.match.start(name) + self.offset

    def end(self, name: str = "word") -> int:
        return self.match.end(name) + self.offset


def _agree(text: str, frames: tuple, pronouns: dict, table: dict, participle: re.Pattern, ending: str,
           not_participles: set, direct_words: tuple, ready: bool = False) -> str:
    """The words after `frames` made feminine by `table` (or, a participle, by `ending`), and `pronouns`."""
    frame, joined, direct, pronoun = _patterns(frames, tuple(pronouns))
    spans = _protected(text)
    changes: dict[int, tuple[int, str]] = {}

    def inside(position: int) -> bool:
        return any(start <= position < end for start, end in spans)

    def change(match: re.Match) -> bool:
        word = match.group("word")
        feminine = table.get(word.lower())
        if feminine is None and participle.match(word.lower()) and word.lower() not in not_participles:
            feminine = word.lower()[:-1] + ending
        if feminine is None or inside(match.start("word")):
            return False
        if feminine != word.lower():
            changes[match.start("word")] = (match.end("word"), _cased(word, feminine))
        return True

    for match in frame.finditer(text):
        before = text[max(0, match.start() - 12):match.start()]
        if match.group("word").lower() == "certo" and (THERE_IS.search(before) or ADVERBIAL_NEXT.match(text, match.end())):
            continue                                     # the adverb, not her (review 2026-10-29)
        if OBJECT_CLITIC.search(before[-4:]) or ARTICLE.search(before):
            continue
        if not change(match) and not _carries(match.group("word"), table):
            continue
        last, end = match.group("word").lower(), match.end()
        while (more := (direct if last in direct_words else joined).match(text, end)) and change(more):
            last, end = more.group("word").lower(), more.end()
        clause = CLAUSE_END.split(text[end:end + FAR], maxsplit=1)[0]
        far = _far().search(clause)                      # "soddisfatto dopo «X» ma anche leggermente frustrato"
        said = match.group("word").lower()
        if far and (said in table or said in table.values()):         # change(): a word of the list, a participle
            change(_Shifted(far, end))
    for match in READY.finditer(text) if ready else ():
        sentence = text[max(text.rfind(mark_, 0, match.start()) for mark_ in ".!?\n") + 1:match.start()]
        if frame.search(sentence + " x"):
            change(match)
    for match in pronoun.finditer(text) if pronouns else ():          # no pronouns: none to change
        if not inside(match.start()):
            words = pronouns[" ".join(match.group(0).lower().split())]
            changes[match.start()] = (match.end(), _cased(match.group(0), words))
    out, position = [], 0
    for start in sorted(changes):
        end, replacement = changes[start]
        if start >= position:
            out += [text[position:start], replacement]
            position = end
    return "".join(out) + text[position:]


# -- two women talking (their talks of 7 November: "iniziamo io per primo", "tenerti calmo", "tra amici", "entrambi
# amiamo"): the friend she speaks to ("tu") and the two of them ("noi") are feminine too ------------------------------
YOU_FRAMES = ("non sei", "sei", "eri", "sarai", "saresti", "ti senti", "ti sentivi", "ti sei", "ti trovi", "resti",
              "rimani", "tenerti", "sentirti", "vederti", "trovarti", "lasciarti", "renderti", "farti sentire",
              "devi essere", "puoi essere", "vuoi essere", "potresti essere", "dovresti essere",
              # their talk of 9 November, 20:42: "cosa ti ha fatto sentire così soddisfatto"
              "ti fa sentire", "ti ha fatto sentire", "ti fai sentire", "ti rende", "ti ha reso", "ti lascia",
              "ti ha lasciato", "ti vedo", "ti ho vista", "ti ho visto")
YOU_PRONOUNS = {"te stesso": "te stessa", "tu stesso": "tu stessa", "tu per primo": "tu per prima",
                "io per primo": "io per prima", "inizio per primo": "inizio per prima"}
WE_FRAMES = ("non siamo", "siamo", "eravamo", "saremo", "saremmo", "ci sentiamo", "ci siamo", "ci troviamo",
             "restiamo", "rimaniamo", "ci sentivamo",
             # their talk of 15 November, 16:04: "possiamo stare così tranquilli": a modal of theirs before stare / essere
             "possiamo stare", "possiamo restare", "possiamo rimanere", "possiamo essere", "potremmo stare",
             "potremmo restare", "potremmo essere", "dobbiamo stare", "vogliamo stare", "vogliamo restare")
WE_SELF = {"noi stessi": "noi stesse"}
# noun phrases, never pronouns: changed only where they name the two of them or the one called, the article agreeing
# (noun_phrases.py; 22 November: "Ho un caro amico a Roma" had become "Ho un cara amica a Roma")
OUR_PHRASES = {"entrambi": "entrambe", "tutti e due": "tutte e due", "tutti e tre": "tutte e tre",
               "due amici": "due amiche", "come amici": "come amiche", "buoni amici": "buone amiche",
               "veri amici": "vere amiche", "grandi amici": "grandi amiche", "amici sintetici": "amiche sintetiche"}
OUR_AMONG = {"tra amici": "tra amiche", "fra amici": "fra amiche", "da amici": "da amiche", "noi amici": "noi amiche",
             "siamo amici": "siamo amiche"}
# her friend called (their talk of 8 November, 19:59: "Tu hai vinto questo turno, caro amico!")
CALLED_PHRASES = {"mio caro amico": "mia cara amica", "caro amico": "cara amica", "amico mio": "amica mia",
                  "caro mio": "cara mia", "mio caro": "mia cara", "cari amici": "care amiche", "carissimo": "carissima"}
WE_PRONOUNS = {**WE_SELF, **OUR_PHRASES, **OUR_AMONG, **CALLED_PHRASES}
PARTICIPLES_PLURAL = re.compile(r"^[a-zà-ù]{2,}(?:at|ut|it)i$")
NOT_PLURAL_PARTICIPLES = {word[:-1] + "i" for word in NOT_PARTICIPLES} - {"stati"}
DIRECT_PLURAL = ("stati", "sentiti", "rimasti", "diventati")


@lru_cache(maxsize=1)
def plural_pairs() -> dict[str, str]:
    """stanchi -> stanche, contenti -> contente: the list's plural forms."""
    found = {}
    for masculine, feminine in pairs().items():
        if masculine == feminine or not masculine.endswith("o") or not feminine.endswith("a"):
            continue
        hard = masculine.endswith(("co", "go")) and not masculine.endswith(("ico", "ogo"))
        found[masculine[:-1] + ("hi" if hard else "i")] = feminine[:-1] + ("he" if hard else "e")
    found["soli"] = "sole"                       # "non siamo mai state soli" (the singular "solo" is too ambiguous)
    return found


CALLED = {"caro": "cara", "carissimo": "carissima", "mio caro": "mia cara", "dolce amico": "dolce amica"}


def between_women(text: str, names: tuple = ()) -> str:
    """A line one woman says to another: "tu" and "noi" agree in the feminine too (her own "io" is fix()); `names`
    (theirs) called with "caro" made "cara" (their talk of 11 November: "Anch'io, caro <friend>")."""
    if not text:
        return text
    named = [name for name in names if name]
    if named:
        called = re.compile(rf"(?<!\w)({_alternatives(CALLED)})(\s+(?:{_alternatives(named)})(?!\w))", re.IGNORECASE)
        text = called.sub(lambda m: _cased(m.group(1), CALLED[" ".join(m.group(1).lower().split())]) + m.group(2), text)
    text = _agree(text, YOU_FRAMES, YOU_PRONOUNS, pairs(), PARTICIPLE, "a", NOT_PARTICIPLES, DIRECT)
    text = _agree(text, WE_FRAMES, WE_SELF, plural_pairs(), PARTICIPLES_PLURAL, "e", NOT_PLURAL_PARTICIPLES,
                  DIRECT_PLURAL)
    from engine.assistant.style import noun_phrases

    text = noun_phrases.called(noun_phrases.ours(text, OUR_PHRASES, "feminine", OUR_AMONG), CALLED_PHRASES, "feminine")
    return _women_agreed(text)


# women named, then a masculine plural after them (their talk of 15 November, 08:15: "tra due amiche seduti al sole")
WOMEN = re.compile(rf"(?<!\w)(?:amiche|donne|ragazze|sorelle|compagne)\s+(?P<word>{WORD})(?!\w)", re.IGNORECASE)


def _women_agreed(text: str) -> str:
    """A masculine plural of the list, or a participle, right after "amiche" / "donne" made feminine."""
    spans = _protected(text)

    def agreed(match: re.Match) -> str:
        word = match.group("word")
        lower = word.lower()
        feminine = plural_pairs().get(lower)
        if feminine is None and PARTICIPLES_PLURAL.match(lower) and lower not in NOT_PLURAL_PARTICIPLES:
            feminine = lower[:-1] + "e"
        if feminine is None or any(start <= match.start("word") < end for start, end in spans):
            return match.group(0)
        return match.group(0)[:match.start("word") - match.start()] + _cased(word, feminine)

    return WOMEN.sub(agreed, text) if WOMEN.search(text) else text


def enabled(services: SettingsView | None) -> bool:
    from engine.assistant.style.assistant_identity import speaker_gender

    agent = getattr(getattr(services, "settings", None), "agent", None)
    return bool(getattr(agent, "gender_agreement_fix", False)) and speaker_gender(services) == "feminine"


def applies(loop: Any) -> bool:
    """The owner's personal conversation turn (see the module docstring)."""
    from engine.memory.answer_names import personal_turn

    context = getattr(loop, "_ctx", None)
    if not personal_turn(loop) or getattr(context, "restricted", False):
        return False
    return getattr(context, "interactive", True) or getattr(context, "learn", True)


def denial_note(loop: Any, text: str) -> str:
    """One rewrite for "non ho un genere" ("" when the check does not apply or nothing is denied)."""
    if not enabled(getattr(loop, "_services", None)) or not applies(loop):
        return ""
    return DENIAL_NOTE if DENIED.search(PROTECTED.sub(" ", text or "")) else ""


def speaking(services: SettingsView | None) -> str:
    """The speaker's gender when the fix is on and it is one ("feminine" / "masculine"), else "" (a male person's
    answers too: 2026-11-18, every repair of hers made to him)."""
    from engine.assistant.style.assistant_identity import speaker_gender

    agent = getattr(getattr(services, "settings", None), "agent", None)
    gender = speaker_gender(services) if getattr(agent, "gender_agreement_fix", False) else ""
    return gender if gender in ("feminine", "masculine") else ""


def to_person(loop: Any, text: str, own: str) -> str:
    """The words for the person she answers in their gender (users.gender: "Dormi tranquilla" to a man, 22 November);
    an account with no gender recorded leaves them as they are (the prompt asks for neutral words then)."""
    from engine.assistant.style.friend_gender import to_friend

    gender = str(getattr(getattr(loop, "_ctx", None), "user_gender", "") or "")
    return to_friend(text, own, gender) if gender in ("feminine", "masculine") else text


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for a final answer before it is saved: the message id to save it under. Never raises."""
    try:
        own = speaking(getattr(loop, "_services", None))
        if not own:                                      # the switch off: the plain repair of self_gender alone
            return await _own_words(loop, turn, message_id)
        if not applies(loop):
            return message_id
        from engine.assistant.style import misforms

        from engine.agents.loop.harness_announced import request_of

        request = request_of(loop)
        from engine.assistant.style import article_forms
        from engine.assistant.style.own_gender import masculine

        mine = fix(turn.content or "") if own == "feminine" else masculine(turn.content or "")
        from engine.assistant.style.self_gender import agreed

        mine = agreed(mine, own)                         # a word no list holds, by the dictionary (24 November)
        text = to_person(loop, misforms.fix(own_dream(mine, str(getattr(loop, "echo_request", "") or ""))), own)
        text = misforms.without_robot(article_forms.fix(text, request))   # "gli risultati" -> "i risultati"; no 🤖
        from engine.assistant.style import named_pronoun

        text = named_pronoun.fix(text)                   # "a <a woman> e gli dirò" -> "le dirò" (25 November)
        text = misforms.unasked_thanks(text, request, str(getattr(loop, "_previous_answer", "") or ""))   # echo_guard's
        from engine.assistant.style import greetings

        text = greetings.fix(text)                       # "Buongiorno" at 23:00 (3 November)
        from engine.assistant.style import mid_capitals

        text = mid_capitals.fix(text)                    # "un giorno Possiamo": the talks' fix, in chats (24 Nov)
        if text == (turn.content or ""):
            return message_id
        from engine.agents.loop.answer_rewrite import replace_streamed

        logger.info("Her own words agreed with her gender and the person's (agent.gender_agreement_fix)")
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("gender_agreement", "self-references and the person's words agreed", problem=False)
        return await replace_streamed(loop, turn, message_id, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Gender agreement fix skipped: %s", exc)
        return message_id


async def _own_words(loop: Any, turn: Any, message_id: str) -> str:
    """Always on, the switch above apart (the owner, 2026-11-24, a plain repair): in a personal turn, the speaker's
    words about the speaker in the speaker's gender (person.json; self_gender.agreed: "sono soddisfatta" of a man,
    "mi sento stanco" of a woman), nothing else touched."""
    from engine.assistant.style.assistant_identity import speaker_gender
    from engine.assistant.style.self_gender import agreed

    own = speaker_gender(getattr(loop, "_services", None))
    if own not in ("feminine", "masculine") or not applies(loop):
        return message_id
    text = agreed(turn.content or "", own)
    if text == (turn.content or ""):
        return message_id
    from engine.agents.loop.answer_rewrite import replace_streamed

    logger.info("The speaker's own words agreed with the speaker's gender (self_gender)")
    return await replace_streamed(loop, turn, message_id, text)


__all__ = ["DENIAL_NOTE", "PAIRS", "FRAMES", "pairs", "fix", "between_women", "plural_pairs", "denial_note", "enabled", "speaking", "to_person", "applies", "review"]
