"""
Does the request order a change of the code, and where? One reading for the read-only decision ("Perché il totale è 0?
Correggilo" asks for the correction, "Spiegami come correggerlo" does not) and for the action of a coding turn.

An order is an imperative at the start of a sentence or of a clause, or a polite question ("Can you fix it?", "Puoi
sistemarlo?"). A sentence that ends with "?" orders nothing else ("Fix or rewrite?", "Dovrei aggiungere un indice?").
Quotations and code never order (request_text.py), nor does a text asked for the reader ("write me a summary").

  change_orders(text)   the orders, in the order they are written
  asked_change(text)    MODIFY | CREATE | "" of the first; strict: only an order that stands on its own (the start of a
                        sentence, after ":" or ";", after "then" / "poi", or on a pronoun: "and fix it", "e sistemalo"),
                        not a verb that may go on with "how to add and remove a column"
  waits_for_consent(text)  the change is ordered only for later, once the person agrees

Multilingual user-input data (English and Italian: keep both when editing); linear in the length of the text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.agents.intent.request_verbs import CODE_VERBS, CREATE, MODIFY, VERBS
from engine.coding.turn.request_text import sentences

_FILLER = (r"(?:(?:please|pls|now|also|then|so|ok|okay|and|just|first|finally|instead|"
           r"per favore|per piacere|ora|adesso|anche|allora|quindi|poi|e|prima|infine|invece|dopo)[ ,]+){0,4}")
_POLITE = (r"(?:can|could|would|will) you|i(?:'d| would) like you to|i (?:want|need) you to|you (?:should|must|have to|can)|"
           r"feel free to|go ahead and|"
           r"puoi|potresti|riusciresti a|riesci a|vorrei che tu|devi|dovresti|ti chiedo di")
_CLAUSE = r"[,;:(]\s*|\s(?:-|–|—)\s+|\b(?:and|then|but|e|poi|ma|quindi|and also|e anche|and then|e poi)\s+"
_CHANGING = VERBS[MODIFY] + "|" + CODE_VERBS + r"|do it|fix"
# "correggilo", "sistemali", "rimuovile", "rendilo più veloce": the imperative with its object
_ENCLITIC = (r"(?:correggi|sistema|modifica|cambia|aggiorna|rinomina|rimuovi|elimina|togli|aggiungi|sostituisci|ottimizza|"
             r"migliora|riscrivi|converti|ripara|rendi|risolvi|implementa|sposta|estrai|semplifica|aggiusta|cancella|"
             r"rifattorizza|abilita|disabilita|fa|rifa|crea|genera)l?(?:mel|cel|l|n)[oaie]|fallo|falla|falli|falle|"
             r"mettil[oaie] a posto")
_POLITE_ENCLITIC = (r"(?:corregger|sistemar|modificar|cambiar|aggiornar|rinominar|rimuover|eliminar|toglier|aggiunger|"
                    r"sostituir|ottimizzar|migliorar|riscriver|convertir|riparar|render|risolver|implementar|spostar|"
                    r"estrarr|semplificar|aggiustar|cancellar|rifattorizzar|crear|generar|far|metter)"
                    r"(?:e|(?:mel|cel|l|n)[oaie])")
ORDER = re.compile(
    rf"(?P<lead>^{_FILLER}|(?:{_CLAUSE}){_FILLER})(?:(?P<polite>{_POLITE})\s+{_FILLER})?"
    rf"(?:(?P<enclitic>(?:{_ENCLITIC})|(?:{_POLITE_ENCLITIC}))|(?P<change>{_CHANGING})|(?P<create>{VERBS[CREATE]}))"
    r"\b(?!-)(?=(?P<after>[^\n]{0,60}))", re.IGNORECASE)
_INFINITIVE = re.compile(_POLITE_ENCLITIC, re.IGNORECASE)
NOT_ENCLITIC = frozenset({"generale", "generali", "cambiale", "cambiali", "creale"})
_PRONOUN = re.compile(r"\s+(?:it|them|this|these|that|those|both|all of (?:it|them)|everything)\b(?!\s+(?:way|time)\b)", re.I)
# "Build fails on CI", "Update: it works", "la modifica del file": the verb is a noun here
_NOUN = re.compile(r"\s*(?:\s(?:is|are|was|were|has|had|fails?|failed|failing|breaks?|broke|does|doesn't|did|didn't|works|"
                   r"succeeds|errors?|times?|logs?|output|steps?|\d{2,5}|d(?:i|el|ella|ello|ei|egli|elle))\b|\sdell'|=|\()", re.I)
_HEADING = re.compile(r"\s*:", re.I)
# A text for the reader, not a file of the project
_FOR_READER = re.compile(
    r"\s+(?:me\s+)?(?:down\s+)?(?:(?:a|an|the|your|un|una|uno|il|la|lo|short|brief|breve|small|quick|one-line|clear|"
    r"detailed|step-by-step|simple|semplice|chiara?)\s+){0,4}"
    r"(?:summary|explanation|answer|reply|plan|list|comparison|recap|overview|message|sense|sure|assumptions?|guess|"
    r"riassunto|spiegazione|risposta|piano|elenco|lista|confronto|riepilogo|messaggio|panoramica|esempio|example)\b"
    r"(?! (?:page|view|component|endpoint|command|class|function|method|in \S+\.\w))", re.I)
# "e fallo in breve", "e rendilo semplice": how to answer
_ANSWER_STYLE = re.compile(r"\s+(?:in (?:breve|sintesi|modo \w+|un[ao]? \w+|due|poche|italiano|inglese)|brevemente|"
                           r"(?:più )?(?:brev[ei]|semplic[ei]|chiar[oaie]|comprensibil[ei]|concis[oaie]|cort[oaie]|facil[ei]|divertent[ei]))\b", re.I)
_READER_VERBS = re.compile(r"(?:write|make|draft|compose|prepare|generate|create|build|schreib\w*|scrivi|scrivere|prepara|"
                           r"genera|crea|realizza)$", re.I)
_QUESTION_WORD = re.compile(r"\b(?:how to|how (?:do|can|should|would|could) (?:i|we|you|one)|ways? to|"
                            r"come (?:si|posso|potrei|fare|faccio|\w+[aei]re?(?:l[oaie])?\b)|modo (?:di|per))", re.I)
_LATER = re.compile(
    r"\b(?:after|once|when|as soon as|if|until|wait for|only with)\s+(?:i(?:'ve| have)?\s+(?:confirm|approve|agree|say so|"
    r"tell you|give (?:you )?(?:the|my))|(?:my|you have my)\s+(?:ok|okay|confirmation|approval|go|consent|go-ahead))|"
    r"\b(?:dopo|quando|appena|se|finch[eé]|con|senza|aspetta|attendi)\s+(?:che\s+)?(?:(?:la|il)\s+)?(?:mi[oa]\s+(?:ok|conferma|"
    r"approvazione|consenso|via libera)|(?:te lo dico|te lo confermo|confermo|approvo|ti do|ti dico|ti confermo|"
    r"sono d'accordo|sar[òo] d'accordo|avr[òo] (?:confermato|approvato)))", re.I)


@dataclass(frozen=True)
class Order:
    kind: str                  # MODIFY | CREATE
    sentence: int
    start: int
    strict: bool               # it stands on its own (module docstring)


def change_orders(text: str) -> list[Order]:
    return [order for number, sentence in enumerate(sentences(text or "")) for order in _orders_in(sentence, number)]


def asked_change(text: str, strict: bool = False) -> str:
    return next((order.kind for order in change_orders(text) if order.strict or not strict), "")


def waits_for_consent(text: str) -> bool:
    return any(_LATER.search(sentence) for sentence in sentences(text or ""))


def _orders_in(sentence: str, number: int) -> list[Order]:
    asks = sentence.rstrip(" )\"'").endswith("?")
    how = _QUESTION_WORD.search(sentence)
    found = []
    for match in ORDER.finditer(sentence):
        polite, enclitic = match.group("polite"), match.group("enclitic") or ""
        verb = enclitic or match.group("change") or match.group("create")
        after = match.group("after")
        if asks and not polite or enclitic.lower() in NOT_ENCLITIC:
            continue
        if enclitic and bool(_INFINITIVE.fullmatch(enclitic)) != bool(polite) and _INFINITIVE.fullmatch(enclitic):
            continue                                            # "come correggerlo": an infinitive orders only after "puoi"
        if enclitic and _ANSWER_STYLE.match(after):
            continue
        if not enclitic and (_NOUN.match(after) and not polite
                             or _HEADING.match(after) and verb.lower() in ("update", "edit", "change", "patch", "document", "aggiorna")
                             or _READER_VERBS.match(verb) and _FOR_READER.match(after)):
            continue
        lead = match.group("lead").strip().lower()
        joined = bool(re.match(r"(?:and|e|but|ma|,|\(|-|–|—)", lead)) and match.start() > 0
        embedded = how is not None and how.start() < match.start("lead") and joined
        if embedded and not (enclitic and not _INFINITIVE.fullmatch(enclitic)):
            continue                                            # "how to find it and fix it": still the question
        own = not joined or bool(re.search(r"\b(?:then|poi|dopo|quindi)\b", lead))
        found.append(Order(CREATE if match.group("create") else MODIFY, number, match.start(),
                           own or bool(enclitic) or bool(_PRONOUN.match(after))))
    return found


__all__ = ["Order", "asked_change", "change_orders", "waits_for_consent"]
