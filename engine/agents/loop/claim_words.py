"""
The words of the self-correction check (SG-6, self_correction.py): what an answer says it did, what retracts it, and
what a tool result shows. Multilingual model-output data (it, en, fr, de, es, pt: keep all when editing); pure data,
compiled once at import, no model.

  DONE         claim kind -> the words that tell it as done or as a state ("ho riavviato", "is running", "created")
  TARGETS      claim kind -> the kinds of target it can be about (a service, a path, a url, a commit...)
  CONTRADICTS  claim kind -> the states of a later result that contradict it
  NEGATED / HEDGED / APPROX   a sentence that denies, asks, offers or estimates claims nothing
  CORRECTED    a line that corrects an earlier answer (it retracts, never claims); STRONG also tells a correction made
               without naming the target
  STATE_WORDS  the words an answer uses to say a target is down, missing or not done (the correction was made)
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------- #
# Claims: what an earlier answer tells as done, by kind
# --------------------------------------------------------------------------- #

DONE_WORDS: dict[str, str] = {
    "running": r"riavviat\w*|ripartit\w*|avviat\w*|rilanciat\w*|(?:è|sono|risulta|risultano) (?:di nuovo )?attiv\w*|"
               r"in esecuzione|in funzione|restarted|started|relaunched|(?:is|are) (?:now )?(?:running|active|up)\b|"
               r"up and running|red[ée]marr[ée]\w*|d[ée]marr[ée]\w*|relanc[ée]\w*|(?:est|sont) actif\w*|"
               r"en cours d'ex[ée]cution|neu gestartet|gestartet|l[äa]uft|ist aktiv|reiniciad\w*|iniciad\w*|"
               r"arrancad\w*|est[áa] activ\w*|en ejecuci[óo]n|em execu[çc][ãa]o|est[áa] ativ\w*",
    "stopped": r"fermat\w*|arrestat\w*|disattivat\w*|spent[oaie]\b|stopped|disabled|shut down|arr[êe]t[ée]\w*|"
               r"d[ée]sactiv[ée]\w*|gestoppt|angehalten|deaktiviert|detenid\w*|desactivad\w*|parad[oa]s?\b|"
               r"desativad\w*",
    "exists": r"creat[oaie]\b|pront[oaie]\b|salvat[oaie]\b|scritt[oaie]\b|generat[oaie]\b|esportat[oaie]\b|"
              r"created|saved|written|wrote|generated|exported|is ready|cr[ée]{2}s?\b|enregistr[ée]\w*|[ée]crit\w*|"
              r"g[ée]n[ée]r[ée]\w*|erstellt|gespeichert|geschrieben|generiert|cread[oa]s?\b|guardad[oa]s?\b|"
              r"escrit[oa]s?\b|generad[oa]s?\b|criad[oa]s?\b|salv[oa]s?\b|gravad[oa]s?\b",
    "deleted": r"eliminat[oaie]\b|cancellat[oaie]\b|rimoss[oaie]\b|deleted|removed|supprim[ée]\w*|gel[öo]scht|"
               r"entfernt|borrad[oa]s?\b|eliminad[oa]s?\b|apagad[oa]s?\b|removid[oa]s?\b",
    "pushed": r"push(?:ed|ato|ata|ati|ate|é|ée|ado|ada)?\b|pushat\w*|gepusht",
    "committed": r"commit(?:ted|tato|tata|ato|té|eado|ado)?\b|eingecheckt",
    "published": r"pubblicat[oaie]\b|published|deployed|deployat\w*|(?:è|is|est|ist) online|publi[ée]{1,2}s?\b|"
                 r"d[ée]ploy[ée]\w*|ver[öo]ffentlicht|publicad[oa]s?\b",
    "sent": r"inviat[oaie]\b|mandat[oaie]\b|spedit[oaie]\b|\bsent\b|delivered|envoy[ée]\w*|gesendet|verschickt|"
            r"enviad[oa]s?\b",
    "scheduled": r"programmat[oaie]\b|pianificat[oaie]\b|fissat[oaie]\b|scheduled|booked|added to (?:the|your) "
                 r"calendar|planifi[ée]\w*|geplant|eingetragen|programad[oa]s?\b|agendad[oa]s?\b",
}
DONE: dict[str, re.Pattern] = {kind: re.compile(rf"(?<!\w)(?:{words})", re.IGNORECASE)
                               for kind, words in DONE_WORDS.items()}

TARGETS: dict[str, tuple[str, ...]] = {
    "running": ("service", "url"), "stopped": ("service",), "exists": ("path",), "deleted": ("path",),
    "pushed": ("branch",), "committed": ("sha",), "published": ("url",), "sent": ("address",),
    "scheduled": ("id",), "count": ("path",),
}

# a later result's state that makes the claim false (a "count" is contradicted by another number of the same unit)
CONTRADICTS: dict[str, frozenset[str]] = {
    "running": frozenset({"inactive", "unreachable"}), "stopped": frozenset({"active"}),
    "exists": frozenset({"absent"}), "deleted": frozenset({"present"}), "pushed": frozenset({"not_pushed"}),
    "committed": frozenset({"absent"}), "published": frozenset({"unreachable"}), "sent": frozenset({"not_sent"}),
    "scheduled": frozenset({"absent"}),
}

# a number of lines / rows told about a file ("report.csv ha 120 righe")
COUNT = re.compile(r"(?<![\w.,])(\d{1,9}(?:[.,']\d{3})*)\s*(?:righe|linee|lines?|rows?|lignes?|zeilen|l[íi]neas|"
                   r"linhas|filas)\b", re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Sentences that claim nothing, and lines that retract
# --------------------------------------------------------------------------- #

NEGATED = re.compile(r"\b(?:non|not|no|never|mai|nessun\w*|pas|nicht|kein\w*|nunca|ning[úu]n\w*|n[ãa]o|nada)\b|"
                     r"n['’]t\b|\b(?:failed|fallit\w*|errore|error|purtroppo|unfortunately|impossibile|unable|"
                     r"[ée]chou\w*|fehlgeschlagen|fall[óo]|falhou)\b", re.IGNORECASE)
HEDGED = re.compile(r"\?|\b(?:if|whether|qualora|wenn|ob|caso|vuoi|want me|shall|should|could|would|will|can|may|"
                    r"might|ll|posso|potrei|potresti|dovrebbe|dovrei|probabilmente|probably|forse|maybe|perhaps|"
                    r"peut-être|vielleicht|quiz[áa]s|talvez|verifico|controllo|check|checking|verify|verifica|"
                    r"controlla|prova|try|let me|lasciami|ora (?:lo |la )?(?:riavvio|avvio))\b",
                    re.IGNORECASE)
APPROX = re.compile(r"\b(?:circa|about|around|roughly|approx\w*|oltre|più di|over|more than|almeno|at least|"
                    r"environ|etwa|unos|unas|cerca de|aproximadamente)\b|~", re.IGNORECASE)
STRONG = (r"correzion\w*|mi correggo|rettific\w*|corrections?|correct myself|i was wrong|mi sbagliavo|"
          r"avevo sbagliato|ho sbagliato|errata corrige|rectific\w*|korrektur|berichtig\w*|correcci[óo]n|"
          r"corre[çc][ãa]o|me equivoqu[ée]|je me suis tromp[ée]|ich habe mich geirrt")
STRONG_CORRECTION = re.compile(rf"\b(?:{STRONG})", re.IGNORECASE)
CORRECTED = re.compile(rf"\b(?:{STRONG}|in realtà|actually|invece|instead|en realidad|na verdade|en fait|"
                       r"tatsächlich)\b", re.IGNORECASE)

# the answer says the target is down, missing or not done (with the target named: a correction made)
STATE_WORDS = re.compile(r"inattiv\w*|ferm[oa]\b|spent[oa]\b|non attiv\w*|non esiste|mancant\w*|assente|"
                         r"inactive|not running|stopped|dead\b|failed|down\b|missing|not found|does not exist|"
                         r"doesn't exist|absent|inactif|arrêté|introuvable|inaktiv|gestoppt|existiert nicht|fehlt|"
                         r"inactivo|detenido|no existe|inativo|parado|não existe|unreachable|irraggiungibile|"
                         r"non raggiungibile|non risponde|refused|rifiutat\w*|ahead of|avanti rispetto", re.IGNORECASE)

# --------------------------------------------------------------------------- #
# The cheap first tests, on LOWERCASE text (no IGNORECASE, word starts only: 5-10 times faster on long answers)
# --------------------------------------------------------------------------- #

_WORD_START = r"\b(?=[^\W\d_])"
ANY_CLAIM = re.compile(_WORD_START + "(?:" + "|".join(DONE_WORDS.values()) + "|" + STATE_WORDS.pattern + ")")
ANY_CORRECTION = re.compile(_WORD_START + "(?:" + CORRECTED.pattern.removeprefix(r"\b") + ")")

__all__ = ["ANY_CLAIM", "ANY_CORRECTION", "APPROX", "CONTRADICTS", "CORRECTED", "COUNT", "DONE", "DONE_WORDS", "HEDGED",
           "NEGATED", "STATE_WORDS", "STRONG_CORRECTION", "TARGETS"]
