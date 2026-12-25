"""
The change a coding request asks for, when no plain order says so (action_of(..., coding=True)). People state what is
missing or wrong: "I need a CLI flag --json for report.py", "La funzione media deve ignorare i None", "Non funziona il
pulsante salva". Read as answer / research, a "Done" with an empty diff was not challenged (no_change.py).

  code_action(text)   MODIFY | CREATE, or "" when the general reading decides (questions, plans, real outside actions)

  1. the first order of the request: a change (change_request.py), or an act outside the project ("push the branch"). The
     verb of an outside act that describes the program is no act: "Send an email when an order ships: implement it in
     notify.py", "Post comments must be sorted by date"
  2. a statement of what is needed, of what the code must do, or of a malfunction (coding/turn/malfunction.py). Never next
     to a question or to an order to explain, look for or plan something: then the person wants that first

Multilingual user-input data (English and Italian: keep both when editing); linear in the length of the text.
"""

from __future__ import annotations

import re

from engine.agents.intent.change_request import change_orders
from engine.agents.intent.request_verbs import ACT_OUTSIDE, EXPLAIN, IMPERATIVE_AT, MODIFY, PLAN, RESEARCH, VERBS
from engine.coding.turn.request_text import sentences
from engine.coding.turn.task_detection import SOURCE_FILE

_OUTSIDE = re.compile(IMPERATIVE_AT + r"(?P<verb>" + VERBS[ACT_OUTSIDE] + r")\b(?!-)", re.IGNORECASE)
_NEVER_THE_PROGRAM = re.compile(r"(?:push|deploy|buy|purchase|compra|acquista)$", re.I)
_FOR_ME = re.compile(r"\s*(?:me|us|it to me|mi|ci)\b", re.I)
_EVENT = re.compile(r"\b(?:when(?:ever)?|every time|each time|on (?:each|every)|quando|ogni volta che|a ogni|ad ogni|appena)\b"
                    r"(?!\s+(?:you|i|we|the (?:tests|build)|hai|ho|abbiamo|finisci|i test|la build)\b)", re.I)
_IN_FILE = re.compile(r"(?:\b(?:in|into|dentro|nel|nella|to|a)\s+|[(`])(?P<file>[\w./-]{1,120})", re.I)
_MODAL_NEAR = re.compile(r"^\s+(?:[\w'`-]+\s+){1,4}?(?:should|must|has to|have to|needs? to|are|is|deve|devono|dovrebbe|"
                         r"dovrebbero|vanno)\b", re.I)
_OTHER_ORDER = re.compile(IMPERATIVE_AT + r"(?:" + "|".join(VERBS[kind] for kind in (PLAN, RESEARCH, EXPLAIN))
                          + r"|tell me|show me|help me (?:understand|decide)|dimmi|mostrami|aiutami a (?:capire|decidere))\b(?!-)",
                          re.IGNORECASE)
_ASKS = re.compile(r"^\W*(?:(?:and|but|so|e|ma|quindi|allora)\s+)?(?:what|which|who|why|how|is|are|can|could|does|do|did|should|"
                   r"shall|would|cosa|che cosa|chi|dove|perch[eé]|come|quale|quali|quanto|quanti|dovrei|dovremmo|devo|"
                   r"dobbiamo|posso|possiamo|conviene|i wonder|i'm wondering|wondering|mi chiedo|mi domando)\b", re.I)
_OPINION = re.compile(r"\b(?:i (?:think|guess|suppose|believe|assume)|maybe|perhaps|not sure|penso|credo|suppongo|immagino|"
                      r"forse|magari|secondo me|non so)\b", re.I)

_TO_KNOW = (r"(?:help|advice|time|more (?:info\w*|time|details)|you\b|nothing|to (?:understand|know|see|learn|check|decide|"
            r"find out|talk|discuss|think|ask|be sure|make sure|read|look)|(?:an?|some|your|the)\s+(?:quick\s+|short\s+|brief\s+)?"
            r"(?:explanation|answer|opinion|hint|summary|overview|review|idea|suggestions?|advice|help|info\w*|second|"
            r"moment|clarification|recommendation)s?)\b")
_SAPERE = (r"(?:aiuto|sapere|capire|vedere|chiedere|chiederti|leggere|decidere|parlare|solo|nulla|niente|tempo|a\b|ad\b|"
           r"per\b|da\b|che (?:mi|tu)\b|(?:di )?(?:un|una|un'|il tuo|qualche)\s*(?:mano|spiegazione|consigli\w*|parere|opinione|"
           r"chiarimento|riassunto|aiuto|informazion\w*|idea|momento|dritta|panoramica))")
NEED = re.compile(
    rf"\b(?:i|we|users?|customers?|clients?)(?:\s+(?:really|also|just|now|still))?\s+(?:need|want|require|would like|"
    rf"(?:am|are) missing)\s+(?!{_TO_KNOW})|\b(?:i|we)'d (?:like|love)\s+(?!{_TO_KNOW})|"
    r"\bneeds\s+(?:an?|to|some|better|proper)\s+(?!be sure|know|help)|"
    r"\bthere (?:should|must) be\b|\bit would be (?:nice|great|good|useful|handy) (?:to|if)\b|"
    rf"(?<!\bnon )(?<!\ba cosa )\b(?:serv(?:e|ono|irebbe|irebbero)|occorr(?:e|ono)|ci (?:vuole|vorrebbe)|manca(?:no)?)\s+"
    rf"(?!{_SAPERE})|(?<!\bnon )\b(?:vorrei|voglio|vogliamo|vorremmo|mi piacerebbe|ci piacerebbe|bisogna)\s+(?!{_SAPERE})|"
    rf"(?<!\bnon )\b(?:ho|abbiamo|avrei|avremmo|c'è|gli utenti hanno) bisogno di\s+(?!{_SAPERE})", re.I)
MUST = re.compile(
    r"(?<=[\w)'\"\]])\s+(?:should|must|has to|have to|ought to|deve|devono|dovrebbe|dovrebbero|dovr[àa]|"
    r"dovranno)\s+(?!(?:work|be (?:fine|ok|okay|enough|good|easy|possible to (?:see|tell))|help|do it|suffice|have worked|"
    r"funzionare\s*$|andare bene|bastare|essere (?:facile|sufficiente|ok)|avere ragione)\b)\w", re.I)
_NOT_THE_CODE = re.compile(r"\b(?:i|you|it|this|that|io|tu|(?:the|your|la|la tua|le tue|una) (?:answer|reply|explanation|summary|"
                           r"rispost[ae]|spiegazione|riassunto))\s*$|"
                           r"\b(?:which|what|whether|why|quali?|cosa|perch[eé])\b[^,;:]*$", re.I)
TO_BE_DONE = re.compile(r"\b(?:va|vanno|andrebbe|andrebbero) (?:aggiunt|rimoss|corrett|cambiat|sistemat|spostat|rinominat|"
                        r"aggiornat|sostituit|gestit|tolt|scritt|implementat|rifattorizzat|ordinat|ignorat)[oaie]\b", re.I)
# Everyday verbs: an order about the code only with a piece of code next to them ("Use pathlib in paths.py")
_SOFT = re.compile(r"^\W*(?:please |per favore )?(?:use|set|return|raise|ensure|make sure|keep|sort|call|expose|log|cache|validate|"
                   r"usa|imposta|restituisci|solleva|assicurati|fai (?:in modo|sì)|ordina|chiama|esponi|valida|ignora|ignore)\b", re.I)
_CODE = re.compile(r"\bquoted\b|\b\w+\(\)?|\b[a-z]+_\w+\b|--\w|\b(?:instead of|rather than|invece di|anziché)\b", re.I)


def code_action(text: str) -> str:
    found = sentences(text or "")
    orders = change_orders(text)
    order = orders[0] if orders else None
    outside = next(((number, match) for number, sentence in enumerate(found) if not sentence.endswith("?")
                    for match in [_OUTSIDE.search(sentence)] if match), None)
    if outside is not None and (order is None or (outside[0], outside[1].start()) < (order.sentence, order.start)):
        # "with capacity 4, push 1 2 3, pop twice ... Fix it.": a verb inside a story, and the order comes on its own
        told = outside[1].start() > 0 and any(later.strict for later in orders)
        described = told or _describes(found[outside[0]], outside[1], order is not None)
        return "" if not described else order.kind if order else MODIFY
    if order is not None:
        return order.kind
    if any(sentence.rstrip(" )\"'").endswith("?") or _OTHER_ORDER.search(sentence) for sentence in found):
        return ""
    if any(states_a_change(sentence) for sentence in found):
        return MODIFY
    from engine.agents.modes.debug_mode.detection import is_bug_task
    return MODIFY if not any(_ASKS.match(sentence) for sentence in found) and is_bug_task(text) else ""


def states_a_change(sentence: str) -> bool:
    """The sentence says what is needed or what the code must do (never a question, an opinion or a doubt)."""
    if _ASKS.match(sentence) or _OPINION.search(sentence):
        return False
    if NEED.search(sentence) or TO_BE_DONE.search(sentence):
        return True
    if any(not _NOT_THE_CODE.search(sentence[max(0, match.start() - 80):match.start()]) for match in MUST.finditer(sentence)):
        return True
    return bool(_SOFT.match(sentence) and (SOURCE_FILE.search(sentence) or _CODE.search(sentence)))


def _describes(sentence: str, match: re.Match, change_asked: bool) -> bool:
    """The outside verb says what the program does, or it is a noun ("Post comments must be sorted")."""
    after = sentence[match.end():]
    if _NEVER_THE_PROGRAM.match(match.group("verb")) or _FOR_ME.match(after):
        return False
    if _EVENT.search(sentence) or _MODAL_NEAR.match(after[:120]):
        return True
    names_file = any(SOURCE_FILE.search(found.group("file")) for found in _IN_FILE.finditer(after))
    return names_file and (change_asked or not re.search(r"\b(?:to|a|al|alla|su|on)\s+\w+\W*$", after[:200]))


__all__ = ["code_action", "states_a_change"]
