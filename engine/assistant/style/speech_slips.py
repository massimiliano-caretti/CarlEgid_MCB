"""
Italian slips of an answer written by a small local model, every word being a word: the dictionary and the agreement
lists let them through. Pure text, no model, Italian only, quotes left out; one entry point (found), each hit written
again once with its note (NOTES), never replaced by code.

  verb_order      "Non spedire abbiamo oggi": "non", an infinitive, then an auxiliary of "io", "tu", "noi" or "voi"
                  ("ho", "hai", "abbiamo", "avete"): an infinitive is never their subject ("non sapere è peggio" is
                  right and stays), nor after a preposition ("per non sbagliare ho chiesto").
  stare_finite    "come se stessi dicessi": a form of "stare" right before a finite verb (an imperfect
                  subjunctive "-assi / -essi / -isse...", an imperfect "-evo / -evi..."): its gerund goes there ("se
                  stessi dicendo"); "gli stessi interessi", "le stesse promesse" (the same) and nouns in -essi stay.
  plural_you      "raccontatelo", "ditemi" to the one person spoken to: a "voi" imperative with its pronoun
                  ("-atemi", "-itelo", "-etecelo"), never "tu"'s ("goditelo", "scordatelo", "raccontamelo"); for an
                  -are verb with "-telo" (both "voi" and "tu" to oneself) only the verbs of telling and showing.
  wrong_preposition  "consapevole sul rischio": an adjective that governs one preposition followed by another
                  (GOVERNS: "intenzionato a", "propenso a", "desideroso di", "consapevole di").
  broken_idiom    "<something> lo ha lasciato un po' amaro": the idiom is "mi ha lasciato l'amaro in bocca"
                  (the bitterness a noun, the person a pronoun of who felt it).
  confused_verb   "da piccola legavo ogni sera" in a chat about books: "legare" where "leggere" is meant ("leggevo"),
                  when the line or the chat speaks of reading and nothing is tied ("con", "a", an object).
  bare_participle "Oggi sono agita." (said of oneself): a first-person "sono" before a present of an -are verb whose
                  participle is meant ("agitata"), alone or chained to the next clause; the adjectives and nouns of the same
                  letters ("libera", "calma") and an imperative to the other ("Sono qui, ascolta.") stay.
  stare_state     "sta stanco": "stare" with a state that takes "essere" ("è stanco",
                  "sono felice"); "stai tranquillo", "sta zitto", "sto bene" are Italian and stay.
  (address_slips) the listener thanked as "lo", spoken to with an infinitive's "vi"; "io"
                  with a verb of another person; two gerunds side by side; a pronoun on "prendere forma".

found(text, language, heard, one_listener) gives (kind, start, end) of each sentence; `heard` is the rest of the
chat (what was read, said before), `one_listener` False in a group chat ("voi" is right there).
"""

from __future__ import annotations

import re

from engine.assistant.language.self_claim_words import SENTENCE
from engine.assistant.style import address_slips

QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»")

# -- verb_order ---------------------------------------------------------------------------------------------------------
VERB_ORDER = re.compile(r"(?<![\w'’])(?<!\bper\s)(?<!\bdi\s)(?<!\ba\s)(?<!\bda\s)(?<!\bpur\s)(?<!\bsenza\s)"
                        r"non\s+[a-zà-ù]{3,}(?:are|ere|ire)\s+(?:ho|hai|abbiamo|avete)(?![\w'’])", re.IGNORECASE)

# -- stare_finite -------------------------------------------------------------------------------------------------------
_STARE = (r"(?:sto|stai|sta|stiamo|stanno|stavo|stavi|stava|stavamo|stavate|stavano|stessi|stesse|stessimo|"
          r"steste|stessero)")
STARE_FINITE = re.compile(rf"(?<![\w'’])(?P<before>\w+\s+)?{_STARE}\s+(?P<verb>[a-zà-ù]{{2,}}(?:assi|essi|issi|asse|esse|"
                          r"isse|assero|essero|issero|evo|evi|e(?:v)a|evamo|evate|evano|avamo|avate|avano|ivamo|ivano))(?![\w'’])",
                          re.IGNORECASE)
SAME_BEFORE = {"gli", "le", "i", "degli", "delle", "dei", "agli", "alle", "ai", "negli", "nelle", "nei", "sugli",
               "sulle", "sui", "dagli", "dalle", "dai", "questi", "queste", "quegli", "quelle", "loro", "noi", "voi"}
NOT_FINITE = {"interessi", "processi", "successi", "accessi", "eccessi", "permessi", "compromessi", "progressi",
              "congressi", "riflessi", "sessi", "passi", "sassi", "massi", "bassi", "grassi", "tassi", "classi",
              "messi", "promessi", "ammessi", "espressi", "impressi", "stessi", "stesse", "interesse", "promesse",
              "scommesse", "messe", "eclisse", "adesso", "spesso"}

# -- plural_you ---------------------------------------------------------------------------------------------------------
_CLITIC = r"(?:mi|ci|lo|la|li|le|ne|gli|melo|mela|meli|mele|mene|celo|cela|celi|cele|cene|glielo|gliela|glieli|gliele|gliene)"
PLURAL_IMPERATIVE = re.compile(rf"(?<![\w'’])(?P<word>(?P<stem>[a-zà-ù]{{2,}})(?P<voi>ate|ete|ite)(?P<clitic>{_CLITIC}))"
                               r"(?![\w'’])", re.IGNORECASE)
TELLING = ("raccont", "spieg", "mostr", "present", "illustr", "elenc", "indic", "mand", "invi", "cant", "suon", "parl")
SELF_CLITICS = ("lo", "la", "li", "le", "ne")      # "-atelo": "voi" or "tu" to oneself ("scordatelo", "goditela")

# -- wrong_preposition --------------------------------------------------------------------------------------------------
_SU = r"(?:su|sul|sullo|sulla|sui|sugli|sulle|sull['’])"
GOVERNS = {"intenzionat": rf"(?:{_SU}|di|del|della|dello|dei|delle|in|nel|nella|per|con)",
           "propens": rf"(?:{_SU}|di|del|della|in|nel|nella)", "inclin": rf"(?:{_SU}|di|del|della)",
           "desideros": rf"(?:{_SU}|a|al|alla|per)", "consapevol": rf"(?:{_SU}|a|al|alla|per)",
           "memor": rf"(?:{_SU}|a|al|alla|per)", "capac": rf"(?:{_SU}|a|al|alla)"}
WRONG_PREPOSITION = re.compile(r"(?<![\w'’])(?:" + "|".join(
    rf"{stem}(?:[oaie]|i|e)\s+{wrong}(?=[\s\w'’])" for stem, wrong in GOVERNS.items()) + r")", re.IGNORECASE)

# -- broken_idiom -------------------------------------------------------------------------------------------------------
BROKEN_IDIOM = re.compile(r"(?<![\w'’])(?:lo|la|li|le|mi|ti|ci|vi)\s+(?:ha|hanno|aveva|avevano|avrà)\s+lasciat[oaie]\s+"
                          r"(?:(?:un\s+po['’]|molto|tanto|davvero|parecchio)\s+)?amar[oaie]\s+in\s+bocca", re.IGNORECASE)

# -- confused_verb ------------------------------------------------------------------------------------------------------
LEGARE = re.compile(r"(?<![\w'’])legav(?:o|i|a|amo|ate|ano)(?![\w'’])(?!\s*,?\s*(?:con|a|al|alla|ai|alle|insieme|il|lo|"
                    r"la|i|gli|le|un|una|uno|l['’]|quest\w*|quell\w*|mi|ti|ci|si|vi|me|te|stretto|forte)\b)",
                    re.IGNORECASE)
READING = re.compile(r"(?<![\w'’])(?:legg\w+|lett[oaie]|lettur\w*|libr[oi]|pagin\w*|romanz\w*|articol\w*|capitol\w*|"
                     r"saggi[oi]?|voce\s+di\s+wikipedia|wikipedia)(?![\w'’])", re.IGNORECASE)

# -- bare_participle ----------------------------------------------------------------------------------------------------
# "sono agita." alone, or after "ancora," when a first-person clause follows ("Sono ancora, agita e ho fame"):
# never "Sono qui, ascolta." (an imperative to the other)
BARE_PARTICIPLE = re.compile(r"(?<![\w'’])sono\s+(?:(?P<word>[a-zà-ù]{3,}a)(?=\s*(?:[,.;!?]|$))|(?:qui|qua|lì|ancora|già)"
                             r"\s*,\s+(?P<chained>[a-zà-ù]{3,}a)\s+(?:e|ma)\s+(?:ho|sono|mi|ero|avevo)(?![\w'’]))",
                             re.IGNORECASE)

# -- stare_state --------------------------------------------------------------------------------------------------------
ESSERE_STATES = (r"(?:stanc[oaie]|stanchissim[oaie]|felic[ei]|felicissim[oaie]|trist[ei]|content[oaie]|contentissim[oaie]|"
                 r"affaticat[oaie]|esaust[oaie]|sfinit[oaie]|stremat[oaie]|malat[oaie]|annoiat[oaie]|delus[oaie])")
STARE_STATE = re.compile(rf"(?<![\w'’]){_STARE}\s+(?:(?:davvero|molto|proprio|così|un\s+po['’]|ancora|tanto|troppo|"
                         rf"veramente|parecchio)\s+){{0,2}}{ESSERE_STATES}(?![\w'’])", re.IGNORECASE)


def _stare_finite(plain: str) -> bool:
    for match in STARE_FINITE.finditer(plain):
        before = (match.group("before") or "").strip().lower()
        if match.group("verb").lower() not in NOT_FINITE and before not in SAME_BEFORE:
            return True
    return False


def _plural_you(plain: str) -> bool:
    """A "voi" imperative with its pronoun, whose infinitive the dictionary has (see the docstring)."""
    from engine.assistant.style.italian_words import _load

    dictionary = _load()[0]
    if dictionary is None:
        return False
    for match in PLURAL_IMPERATIVE.finditer(plain):
        stem, voi, clitic = (match.group(name).lower() for name in ("stem", "voi", "clitic"))
        infinitive = stem + voi[0] + "re"                     # raccont+are, dir... -> "dire" below
        if stem == "d" or (infinitive not in dictionary.words and stem + "re" not in dictionary.words):
            continue
        if voi == "ate" and clitic in SELF_CLITICS and not stem.startswith(TELLING):
            continue                                          # "scordatelo", "goditela": tu to oneself
        return True
    return bool(re.search(r"(?<![\w'’])dite(?:mi|ci|melo|mela|celo|lo|la|gli|glielo)(?![\w'’])", plain, re.IGNORECASE))


# adjectives of a state in the feminine singular, some spelled like a present of an -are verb ("calma", "attiva")
STATES = frozenset("""abituata accorta addormentata affaticata agitata allegra amara amareggiata andata annoiata ansiosa aperta
arrivata assonnata attenta attiva bloccata brava bravissima calda calma cambiata carica certa chiara chiesta
colpita commossa concentrata concentratissima confusa contenta contentissima convinta costretta cresciuta
curiosa curiosissima delusa dimenticata diretta dispiaciuta distratta diventata divertita domandata emozionata
entusiasta felice felicissima ferma fermata fiera finita franca fredda fresca grata impaurita impegnata
incuriosita innamorata interessata ispirata lenta lieta migliorata motivata nata nervosa obbligata occupata
onesta onorata orgogliosa pensierosa perfetta persa precisa preoccupata pronta rallentata ricordata rigenerata
rilassata rimasta rinata ripensata riposata sbagliata seduta sentita serena sicura sincera soddisfatta sollevata
sorpresa spaventata spiegata stanca stancata stanchissima stata stressata surriscaldata sveglia svegliata tenuta
tornata tranquilla umana venuta viva zitta""".split())


def _bare_participle(plain: str) -> bool:
    """"sono agita": a word known only as a verb form whose participle in -ata the dictionary has."""
    from engine.assistant.style.italian_words import _load
    from engine.assistant.style.word_sense import stems

    dictionary = _load()[0]
    if dictionary is None:
        return False
    for match in BARE_PARTICIPLE.finditer(plain):
        word = (match.group("word") or match.group("chained")).lower()
        bases = stems(word)
        if word in STATES or not bases or not all(base.endswith(("are", "ere", "ire")) for base in bases):
            continue
        if word[:-1] + "are" in dictionary.words:             # "riposa" -> "riposare": "riposata" was meant
            return True
    return False


def kinds(sentence: str, heard: str = "", one_listener: bool = True) -> list[str]:
    """The kinds of this module one sentence holds (quotes left out)."""
    plain = QUOTED.sub(" ", sentence)
    found = ["verb_order"] * bool(VERB_ORDER.search(plain)) + ["stare_finite"] * _stare_finite(plain)
    found += ["plural_you"] * (one_listener and _plural_you(plain))
    found += ["wrong_preposition"] * bool(WRONG_PREPOSITION.search(plain))
    found += ["broken_idiom"] * bool(BROKEN_IDIOM.search(plain))
    found += ["confused_verb"] * bool(LEGARE.search(plain) and READING.search(f"{plain}\n{heard}"))
    found += ["bare_participle"] * _bare_participle(plain) + ["stare_state"] * bool(STARE_STATE.search(plain))
    return found + address_slips.kinds(plain, one_listener)       # the listener spoken to


def found(text: str, language: str = "it", heard: str = "", one_listener: bool = True) -> list[tuple[str, int, int]]:
    """(kind, start, end) of each sentence of an Italian line or answer holding one of these slips."""
    if not str(language or "it").lower().startswith("it") or not text:
        return []
    return [(kind, sentence.start(), sentence.end()) for sentence in SENTENCE.finditer(text)
            for kind in dict.fromkeys(kinds(sentence.group(0), heard, one_listener))]


NOTES = {
    "verb_order": "One of your sentences has its words in the wrong order (\"non indovinare ho\"): say it plainly, "
                  "\"non ho ancora indovinato\", in correct Italian.",
    "stare_finite": "After \"stare\" a gerund goes (\"se stessi dicendo\"), never another verb (\"se stessi dicessi\"):"
                    " write your sentence again in correct Italian.",
    "plural_you": "You speak to one person: say \"tu\" (\"raccontamelo\", \"dimmi\", \"proporti\"), never \"voi\" "
                  "(\"raccontatelo\", \"ditemi\", \"proporvi\").",
    "wrong_preposition": "A word of yours takes another preposition (\"intenzionata a\", \"desiderosa di\", never "
                         "\"intenzionata sul\"): write your sentence again in correct Italian.",
    "broken_idiom": "Say the idiom whole: \"mi ha lasciato l'amaro in bocca\" (who felt it is \"mi\", the bitterness "
                    "\"l'amaro\"); \"prendere forma\", \"prendere vita\" take no pronoun (\"vedere le idee prendere "
                    "forma\").",
    "confused_verb": "You mean reading: \"leggevi\", \"leggevo\" (leggere), never \"legavi\" (legare, to tie).",
    "bare_participle": "After \"sono\" say how you are with the whole word (\"sono riposata\", never \"sono riposa\").",
    "stare_state": "A state goes with \"essere\": \"sono stanca\", \"è stanchissimo\", never \"sta stanchissimo\".",
} | address_slips.NOTES

__all__ = ["NOTES", "found", "kinds"]
