"""
A malfunction stated in plain words, without "bug", "error" or an exception name: "Il totale delle fatture è sbagliato",
"Users see duplicated rows", "The app hangs when the list is empty", "L'export CSV perde l'ultima riga".

  reports_malfunction(text)   some sentence says that the program does something wrong

Precision first, a false one costs a debugging protocol. A sentence does not count when it is the condition of something
else ("if the total is wrong, show a warning"), a wish or a negation ("must never hang"), a relative ("mark the rows that
are wrong"), an order to add something, about a text of the project (README, comment, label), or a question: that one
counts only next to an order to change ("Why is the total wrong? Fix it").

Multilingual user-input data (English and Italian: keep both when editing). Linear in the length of the text.
"""

from __future__ import annotations

import re

from engine.coding.turn.request_text import sentences

_DATA = (r"(?:rows?|records?|lines?|entr(?:y|ies)|items?|e-?mails?|messages?|orders?|users?|values?|events?|results?|"
         r"notifications?|columns?|characters?|digits?|decimals?|"
         r"rig(?:a|he)|record|voc[ei]|element[oi]|messagg[io]o?|ordin[ei]|utent[ei]|valor[ei]|event[oi]|risultat[oi]|"
         r"notific(?:a|he)|colonn[ae]|caratter[ei]|decimal[ei]|dat[oi]|precision(?:e)?|data)")
_HOW_EN = (r"(?:(?:always|sometimes|often|slightly|completely|totally|still|now|all|just|randomly|occasionally|also|"
           r"suddenly|simply|plain)\s+){0,2}")
_HOW_IT = (r"(?:(?:sempre|a volte|spesso|leggermente|completamente|totalmente|ancora|ora|tutt[oaie]|anche|proprio|"
           r"semplicemente)\s+){0,2}")
_NOT_VERBS = r"save|update|respond|load|open|close|start|refresh|render|compile|run|build|launch|connect|persist|stop|finish"
_SENT = (r"(?:sent|shown|counted|charged|saved|inserted|added|rendered|listed|printed|displayed|applied|processed|invoiced)")
_SENT_IT = (r"(?:inviat|mostrat|contat|addebitat|salvat|inserit|aggiunt|stampat|elencat|applicat|elaborat|fatturat|mandat)"
            r"[oaie]")
STATES = re.compile(
    # English: a wrong state, a program that stops, lost or repeated data
    rf"\b(?:is|are|was|were|looks?|seems?|comes? out|came out|gets?|goes)\s+{_HOW_EN}(?:wrong|incorrect|garbled|corrupted|"
    rf"mangled|stuck|out of sync)\b|\b(?:is|are)\s+(?:the|my|our|this|these|those)\s[^.,;:\n]{{1,40}}?\s(?:wrong|incorrect|"
    rf"missing|duplicated|truncated|stuck)\b|\b{_DATA}\s[^.,;:\n]{{0,25}}?\b(?:is|are|gets?|come out)\s+{_HOW_EN}(?:missing|"
    rf"lost|truncated|cut off|duplicated?|doubled|repeated)\b|\boff[- ]by[- ](?:one|1|a)\b|"
    r"(?<=\w )(?<!\bto )(?<!\bthe )(?<!\ba )(?<!\bcan )(?<!\band )(?:hangs?|freezes?|deadlocks|locks up|stops? responding|"
    r"loops? forever|misbehaves?|never (?:returns|ends|finishes|stops|terminates))\b|\binfinite loop\b|"
    rf"\b(?:loses?|losing)\s+(?:(?:the|its|a|some|every|all|any|one)\s+)?(?:last\s+|first\s+)?{_DATA}\b|"
    r"\b(?:loses?|cuts? off|drops?|skips?|omits?|swallows?|misses)\s+(?:the\s+)?(?:last|some|every other)\b|"
    r"\bsilently (?:drops|skips|ignores|fails|loses|swallows)\b|"
    rf"\b(?:users?|customers?|clients?|people|we|i|they|admins?|you)\s+(?:\w+\s+)?(?:see|sees|get|gets|receive|receives)\s+"
    rf"(?:\w+\s+)?(?:duplicated?|doubled?|wrong|incorrect|stale|repeated)\b|"
    r"\b(?:returns|shows|prints|gives|displays|computes|calculates|picks|uses|reports|sends|produces|outputs)\s+"
    r"(?:the\s+|an?\s+)?(?:wrong|incorrect|stale|garbled)\b|"
    rf"\b(?:is|are|gets?|appears?|appear)\s+(?:{_SENT}\s+)?twice\b|"
    rf"(?<!\bi )(?<!\bwe )(?<!\byou )(?<!\band )(?<!\bplease )(?<!\bbut )(?<=[\w)] )(?:doesn'?t|does not|don'?t|do not|"
    rf"won'?t|no longer)\s+(?:{_NOT_VERBS})s?\b|"
    r"\b(?:there(?:'s| is| are)|has|have|fix|solve|find)\s+(?:an?\s+|the\s+|some\s+)?(?:memory leaks?|leak|race conditions?|"
    r"deadlocks?|(?:issue|problem)s?\s+(?:with|in|when)|cause)\b|\bfind the (?:problem|issue)\b|"
    # Italian
    rf"(?<!\bnon )\b(?:è|sono|era|erano|risultano?|esce|escono|viene|vengono|sembrano?|appaiono|appare)\s+{_HOW_IT}"
    r"(?:sbagliat[oaie]|errat[oaie]|scorrett[oaie]|corrott[oaie]|sfasat[oaie]|sballat[oaie])\b|"
    rf"\b{_DATA}\s[^.,;:\n]{{0,25}}?\b(?:sono|è|vengono|viene|escono|esce|risultano?)\s+{_HOW_IT}(?:doppi[eao]?|duplicat[oaie]|"
    r"troncat[oaie]|pers[oaie]|tagliat[oaie]|ripetut[oaie])\b|"
    r"\bnon tornan?o?\b(?!\s+(?:un|una|il|la|i|gli|le|lo|nulla|niente|none|null|vero|falso|true|false|\d)\b)|"
    r"^\W*non tornan?o? (?:il |la |le |i |gli |l')|"
    r"\b(?:non (?:quadra|quadrano|risponde|rispondono|funzionano|vanno)|non si (?:aggiorna|salva|apre|chiude|"
    r"carica|avvia|aggiornano|salvano|aprono|chiudono|caricano|avviano)|non (?:salva|aggiorna|carica|parte|partono))\b|"
    r"\b(?:si (?:bloccano|piantano|congelano?|inchiodano?)|(?:resta|rimane|restano|rimangono) bloccat[oaie]|va in (?:loop|"
    r"timeout|stallo)|sbagliano?)\b|"
    rf"\b(?:perde|perdono|duplica|duplicano|raddoppia|raddoppiano|mangia|tronca|troncano)\s+(?:l'|un'|(?:la|le|il|i|gli|un|"
    rf"una|alcun[ie]|qualche|ogni|sempre)\s+)?(?:ultim[oaie]\s+|prim[oaie]\s+)?{_DATA}\b|"
    r"\b(?:salta|saltano|omette|omettono|ignora|ignorano|mancano?)\s+(?:l'ultim|gli ultim|le ultim|alcun|qualche)\w*|"
    rf"\b(?:ved(?:o|e|ono|iamo)|compa(?:re|iono)|appa(?:re|iono)|esc(?:e|ono)|ci sono|trov(?:o|ano|iamo)|otten(?:go|gono)|"
    rf"ricev(?:o|ono))\s+(?:\w+\s+)?{_DATA}\s+(?:doppi[eao]?|duplicat[oaie]|sbagliat[oaie]|errat[oaie]|ripetut[oaie])\b|"
    rf"\b{_SENT_IT} due volte\b|\b(?:c'è|ha|ho|abbiamo|dà)\s+(?:un|qualche)\s+(?:problem\w+|perdita di memoria)\b|"
    r"\b(?:trova|individua|cerca|risolvi|correggi|sistema)\s+(?:il|questo|la causa del)\s+problema\b",
    re.IGNORECASE)
CONDITION = re.compile(r"\b(?:if|when|whenever|whether|unless|in case|se|quando|qualora|nel caso|ogni volta che)\b[^,;:]*", re.I)
_TIME_FIRST = re.compile(r"^\W*(?:when|whenever|every time|quando|ogni volta che|appena)\b[^,;:]*$", re.I)
# Before the match: a wish, a negation, a relative or an indirect question, a text of the project as its subject
_NOT_A_REPORT = re.compile(
    r"\b(?:should|must|shall|needs? to|has to|have to|can|could|may|might|would|will|never|deve|devono|dovrebbe|dovrebbero|"
    r"pu[òo]|possono|potrebbe|mai)\b[^,;:]*$|\b(?:that|which|what|who|whose|where|che|cui|cosa|dove|quali?)\s+(?:\w+\s+)?$|"
    r"\b(?:readme|docs?|documentation|changelog|comments?|docstrings?|labels?|titles?|wording|naming|typo|indentation|"
    r"documentazione|comment[oi]|etichett[ae]|titol[oi]|indentazione)\b[^,;:]*$", re.I)
_INDIRECT = re.compile(r"\b(?:tell|explain|show|dimmi|spiega\w*)\b"
                       r"[^,;:]{0,40}\b(?:why|how|perch[eé]|come)\b", re.I)
_RELATIVE = re.compile(r"^(?:is|are|was|were|è|sono|era|erano)\b", re.I)
_ADDS = re.compile(r"^\W*(?:(?:please|also|then|now|and|per favore|anche|poi|ora|e|can you|could you|puoi|potresti)[ ,]+){0,3}"
                   r"(?:add|create|implement|write|build|introduce|support|highlight|mark|show|list|"
                   r"aggiungi|aggiungere|crea|implementa|scrivi|introduci|supporta|evidenzia|segna|mostra|elenca)\b", re.I)


def reports_malfunction(text: str) -> bool:
    found = [sentence for sentence in sentences(text or "") if not _ADDS.match(sentence) and _states(sentence)]
    if not found:
        return False
    if any(not sentence.rstrip(" )\"'").endswith("?") for sentence in found):
        return True
    from engine.agents.intent.change_request import asked_change
    return bool(asked_change(text))


def _states(sentence: str) -> bool:
    if _INDIRECT.search(sentence) and not sentence.rstrip(" )\"'").endswith("?"):
        return False                                     # "Dimmi perché il totale è sbagliato": asked, not reported
    if _TIME_FIRST.match(sentence):                      # "Quando salvo il file l'app si blocca": no comma, said last
        return any(len(sentence[match.end():].split()) <= 2 and not _RELATIVE.match(match.group(0))
                   and not _NOT_A_REPORT.search(sentence[max(0, match.start() - 80):match.start()])
                   for match in STATES.finditer(sentence))
    said = CONDITION.sub(" ", sentence)
    return any(not _NOT_A_REPORT.search(said[max(0, match.start() - 80):match.start()]) for match in STATES.finditer(said))


__all__ = ["reports_malfunction"]
