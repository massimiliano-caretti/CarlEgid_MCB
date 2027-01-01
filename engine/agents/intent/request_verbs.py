"""
The verbs a request gives its orders with, by action class (multilingual user-facing data: what users write, IT/EN plus
fr/es/de/pt where cheap; keep every language when editing). Read by detectors.py and change_request.py.
"""

from __future__ import annotations

ANSWER, EXPLAIN, RESEARCH, PLAN, CREATE, MODIFY, ACT_OUTSIDE = (
    "answer", "explain", "research", "plan", "create", "modify", "act_outside")
ACTIONS = (ANSWER, EXPLAIN, RESEARCH, PLAN, CREATE, MODIFY, ACT_OUTSIDE)

# Where an imperative verb starts: beginning of the text / of a sentence or clause, after a conjunction or a polite form
IMPERATIVE_AT = (r"(?:^|[.!?;:\n]\s*|,\s*|\b(?:and|then|also|now|please|so|e|poi|anche|ora|adesso|quindi|infine|"
                  r"per favore|puoi|potresti|can you|could you|would you|i want you to|i need you to|vorrei che|devi|"
                  r"et|puis|y|luego|und|dann|e depois)\s+)(?:please\s+|per favore\s+|pls\s+)?")
VERBS = {
    ACT_OUTSIDE: (r"send|e-?mail|post|publish|tweet|book|reserve|buy|purchase|pay|deploy|push|upload|"
                  r"invia|inviare|manda|mandare|pubblica|prenota|compra|acquista|paga|"
                  r"envoie|publie|réserve|achète|envía|publica|reserva|compra|schick\w*|sende|buche|kauf\w*|"
                  r"envie|publique|reserve"),
    MODIFY: (r"fix|change|modify|refactor|rename|update|edit|remove|delete|add|replace|optimi[sz]e|improve|speed up|"
             r"rewrite|migrate|port|convert|clean up|correct|patch|bump|upgrade|"
             r"correggi|sistema|modifica|cambia|aggiorna|rinomina|rimuovi|elimina|togli|aggiungi|sostituisci|ottimizza|"
             r"migliora|velocizza|riscrivi|converti|ripara|rendi|"
             r"corrige|modifie|change|ajoute|supprime|arregla|corrige|cambia|modifica|añade|elimina|"
             r"behebe|ändere|füge|entferne|corrija|altere|mude|adicione|remova"),
    CREATE: (r"create|write|build|make(?! sure| certain)|implement|generate|scaffold|draft|compose|set up|"
             r"crea|creare|scrivi|scrivere|costruisci|implementa|genera|prepara|realizza|"
             r"crée|écris|construis|génère|crea|escribe|construye|genera|implementa|"
             r"erstelle|schreib\w*|baue|generiere|crie|escreva|construa|gere"),
    PLAN: (r"plan|propose|suggest|design|outline|"
           r"pianifica|proponi|proponimi|suggerisci|progetta|"
           r"planifie|propose|propón|planea|plane|schlag\w* vor|proponha|planeje"),
    RESEARCH: (r"research|search|look up|find out|investigate|compare|"
               r"cerca(?! di)|ricerca|trova|informati|confronta|"
               r"cherche|recherche|busca|investiga|compara|recherchiere|suche|pesquise|procure"),
    EXPLAIN: (r"explain|describe|walk me through|tell me (?:what|how|why)|"
              r"spiega|spiegami|descrivi|illustra|raccontami|"
              r"explique|décris|explica|describe|erkläre|beschreibe|explique|descreva"),
}
# Orders of a coding request that would be too common as words elsewhere: read only where an imperative stands
CODE_VERBS = (r"resolve|solve|debug|move|extract|split|simplify|handle|support|inline|merge|drop|revert|undo|rework|"
              r"swap|wrap|disable|enable|allow|"
              r"risolvi|sposta|estrai|dividi|semplifica|gestisci|supporta|aggiusta|cancella|rifattorizza|unisci|"
              r"disabilita|abilita|disattiva|attiva|ripristina|annulla|rifai|metti a posto|fai (?:passare|funzionare|partire)|"
              r"(?:make|get) (?:the |all |all the |these |those |my |our )?(?:tests?|suite|build)(?: suite)? (?:to )?(?:pass|green|work)|"
              r"reorgani[sz]e|complete|clean|tidy(?: up)?|document|riorganizza|completa|pulisci|documenta|commenta")

__all__ = ["ACTIONS", "ACT_OUTSIDE", "ANSWER", "CODE_VERBS", "CREATE", "EXPLAIN", "IMPERATIVE_AT", "MODIFY", "PLAN",
           "RESEARCH", "VERBS"]
