"""
The words that make a sentence a checkable requirement (LAB-3): data only, no logic.

Multilingual user-input data (what users write in requests, specs and issues): English and Italian in full, French,
Spanish, German and Portuguese for the common cues. Keep the languages when editing; a new kind is a new KINDS row
(and its check in probe_script.py), never a rule for one example.

KINDS: kind -> (cue regex, needs a requirement word). A positive cue preceded by a negation ("not sorted", "non
ordinati") is no requirement. The parameters of a kind (bounds, keys, sizes, input classes) are read by extract.py
with the PARAMETER regexes below.
"""

from __future__ import annotations

import re

I = re.IGNORECASE

# A sentence that states a requirement: a modal, a quantifier or a verb of what the code gives back
REQUIREMENT_WORDS = re.compile(
    r"\b(must|should|shall|has to|have to|needs? to|always|never|every|each|all|any|ensure|make sure|guarantee\w*|"
    r"returns?|returned|outputs?|produces?|gives?|yields?|result|"
    r"deve|devono|dovrebbe\w*|sempre|mai|ogni|ognun\w*|tutt[ie]|qualsiasi|qualunque|assicura\w*|garanti\w*|"
    r"restitui\w*|ritorn\w*|produc\w*|risultat\w*|"
    r"doit|doivent|toujours|jamais|chaque|tous|toutes|renvo\w*|retourn\w*|"
    r"debe|deben|siempre|nunca|cada|todos|todas|devuelv\w*|devolver|retorn\w*|"
    r"muss|müssen|soll|sollte|immer|nie|niemals|jede[rsnm]?|alle|gibt|liefert|"
    r"precisa|sempre|nunca)\b", I)
# A positive cue right after a negation is not a requirement ("not necessarily sorted", "non deve essere in UTC")
NEGATION_BEFORE = re.compile(
    r"\b(not|no|never|without|needn'?t|don'?t|doesn'?t|non|né|senza|nessun\w*|pas|sans|sin|ohne|nicht|kein\w*|não)"
    r"(?:\s+\S+){0,3}\s*$", I)
# Sentences about something else than a function's results (the suite, the page, the build)
OTHER_SUBJECT = re.compile(
    r"\b(test suite|tests? (?:run|pass)|the build|CI|pipeline|deploy\w*|page load\w*|start-?up|avvio|caricamento "
    r"della pagina|la suite)\b", I)
# A question asks, it does not require
QUESTION = re.compile(r"\?\s*$")

UTC, AWARE, ISO_DATE, JSON, RANGE, NON_EMPTY, IDEMPOTENT, SORTED, UNIQUE, NO_EXCEPTION, RAISES, ROUNDTRIP, \
    PERFORMANCE, DETERMINISTIC, PURE, NOT_NONE, RETURNS_TYPE, FORMAT = (
        "utc", "aware", "iso_date", "json", "range", "non_empty", "idempotent", "sorted", "unique", "no_exception",
        "raises", "roundtrip", "performance", "deterministic", "pure", "not_none", "returns_type", "format")

NUM = r"(-?\d+(?:[.,]\d+)?)"

# FORMAT: name -> check of every string returned: "method:<m>" (s == s.<m>()), "isascii", or a regex it fully matches
FORMATS = {
    "lowercase": "method:lower", "uppercase": "method:upper", "trimmed": "method:strip",
    "slug": r"(?:[a-z0-9]+(?:-[a-z0-9]+)*)?",
    "uuid": r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
    "snake_case": r"(?:[a-z0-9]+(?:_[a-z0-9]+)*)?", "ascii": "isascii", "hex": r"(?:0x)?[0-9a-fA-F]+",
}
FORMAT_CUES = {
    "lowercase": re.compile(r"\blower[- ]?case\b|\bminuscol\w*|\bminuscule\w*|\bminúscul\w*|\bKleinbuchstaben\b|"
                            r"\bkleingeschrieben\b", I),
    "uppercase": re.compile(r"\bupper[- ]?case\b|\bmaiuscol\w*|\bmajuscule\w*|\bmayúscul\w*|\bGroßbuchstaben\b", I),
    "trimmed": re.compile(r"\b(?:no|without|senza|sans|sin|ohne)\s+(?:leading|trailing|spazi|espaces?|espacios)\b|"
                          r"\btrimmed\b|\bstripped\b", I),
    "slug": re.compile(r"\bslugs?\b|\burl[- ]safe\b", I),
    "uuid": re.compile(r"\bUUIDs?\b", I),
    "snake_case": re.compile(r"\bsnake[_ ]case\b", I),
    "ascii": re.compile(r"\bASCII\b", I),
    "hex": re.compile(r"\bhex(?:adecimal)?\b|\besadecimal\w*", I),
}

# kind -> (cue, the sentence must also hold a requirement word)
KINDS: dict[str, tuple[re.Pattern, bool]] = {
    UTC: (re.compile(r"\bUTC\b|\bGMT\b|\bZulu\b|\+00:00", I), True),
    AWARE: (re.compile(r"\b(?:timezone|time zone|tz)[- ]aware\b|\bnever naive\b|\bnot naive\b|\bmai naive\b|"
                       r"\bcon (?:il )?fuso orario\b|\bfuso orario esplicito\b|\bavec fuseau horaire\b|"
                       r"\bcon zona horaria\b|\bmit Zeitzone\b", I), True),
    ISO_DATE: (re.compile(r"\bISO[- ]?8601\b|\bISO[- ](?:format\w*|date|datetime|timestamp|string)s?\b|"
                          r"\bformato ISO\b|\bformat ISO\b|\bISO-Format\b", I), True),
    JSON: (re.compile(r"\b(?:valid|serial[iz]\w*|well[- ]formed|valido|valida|serializzabil\w*|valide|válido|"
                      r"gültige?s?)\s+(?:in\s+|as\s+|come\s+|en\s+)?JSON\b|\bJSON[- ](?:serial[iz]\w*|valid\w*|"
                      r"compatib\w*|string|object|oggetto|stringa)\b|\b(?:returns?|outputs?|produces?|restituisc\w*|"
                      r"ritorna|produce|renvoie|devuelve|liefert)\s+(?:an?\s+|un\s+|una\s+|du\s+)?(?:valid\s+)?JSON\b",
                      I), False),
    RANGE: (re.compile(rf"\b(?:between|tra|fra|entre|zwischen)\s+{NUM}\s+(?:and|e|et|y|und)\s+{NUM}|"
                       rf"\b(?:at most|no more than|not more than|never (?:more|greater|larger|higher) than|"
                       rf"never exceeds?|does not exceed|cannot exceed|up to|maximum(?: of)?|al massimo|non più di|"
                       rf"non superiore a|mai più di|mai superiore a|non supera|massimo|au plus|pas plus de|"
                       rf"como máximo|no más de|höchstens|maximal|no máximo)\s+{NUM}|"
                       rf"\b(?:at least|no less than|not less than|never (?:less|smaller|lower) than|minimum(?: of)?|"
                       rf"almeno|non meno di|mai meno di|non inferiore a|minimo|au moins|como mínimo|al menos|"
                       rf"mindestens|no mínimo)\s+{NUM}|(?:<=|≤|>=|≥)\s*{NUM}|"
                       r"\bnon[- ]?negative\b|\bnever negative\b|\bnon negativ\w*|\bmai negativ\w*|"
                       r"\bpositif ou nul\b|\bno negativ\w*|\bnicht negativ\b|\bnão negativ\w*|"
                       r"\b(?:strictly )?positive\b|\bpositiv[io]\b|\bpositiv[ae]\b|"
                       r"\bpercentages?\b|\bpercent\b|\bper ?cento\b|\bpercentual\w*|\bpourcentage\b|\bporcentaje\b|"
                       r"\bProzent\w*|\bprobabilit\w*|\bprobabilidad\b|\bWahrscheinlichkeit\b", I), True),
    NON_EMPTY: (re.compile(r"\bnever (?:returns? )?(?:an? )?empty\b|\b(?:must|should|cannot|can'?t) not "
                           r"(?:be|return) (?:an? )?empty\b|\bnon[- ]empty\b|\bnon (?:deve |dovrebbe |può )?(?:mai )?(?:essere|restituire)"
                           r" (?:una |un |uno )?(?:\w+ )?vuot\w*|\bmai vuot\w*|\bnon vuot\w*|\bjamais vide\b|"
                           r"\bnon vide\b|\bnunca vac[ií]\w*|\bno vac[ií]\w*|\bnie leer\b|\bnicht leer\b|"
                           r"\bnunca vazi\w*", I), False),
    IDEMPOTENT: (re.compile(r"\bidempot\w*|\bappl(?:ying|ied) (?:it )?twice\b|\btwice gives the same\b|"
                            r"\bapplicat\w* due volte\b|\bdue volte (?:dà|da) lo stesso\b|\bappliqué\w* deux fois\b|"
                            r"\baplicad\w* dos veces\b|\bzweimal angewendet\b|"
                            r"(\w+)\(\s*\1\(\s*\w+\s*\)\s*\)\s*==\s*\1\(\s*\w+\s*\)", I), False),
    SORTED: (re.compile(r"\bsorted\b|\bordered\b|\bin (?:ascending|descending|alphabetical|chronological|increasing|"
                        r"decreasing|reverse) order\b|\b(?:ascending|descending)\b|\bordinat[aeio]\b|"
                        r"\bin ordine (?:crescente|decrescente|alfabetico|cronologico|inverso)\b|"
                        r"\bordine (?:crescente|decrescente)\b|\btri[ée]e?s?\b|\bordre (?:croissant|décroissant|"
                        r"alphabétique|chronologique)\b|\bordenad[ao]s?\b|\borden (?:ascendente|descendente|"
                        r"alfabético|cronológico)\b|\bsortiert\b|\b(?:aufsteigend|absteigend)\b", I), True),
    UNIQUE: (re.compile(r"\bno duplicates?\b|\bwithout duplicates?\b|\bduplicate[- ]free\b|\bunique (?:items|values|"
                        r"elements|entries|ids|names)\b|\ball unique\b|\bdistinct\b|\bdeduplicat\w*|"
                        r"\bremoves? (?:the )?duplicates\b|\bsenza duplicati\b|\bnessun duplicato\b|"
                        r"\b(?:elementi|valori|voci) unic[ihe]\b|\bdistint[ie]\b|\b(?:rimuov|elimin)\w* (?:i )?"
                        r"duplicati\b|\bsans doublons?\b|\bsin duplicados\b|\bohne Duplikate\b|\bsem duplicados\b",
                        I), False),
    NO_EXCEPTION: (re.compile(r"\bnever (?:raises?|throws?|crash\w*|fails?)\b|\b(?:must|should|shall|does|do|will) "
                              r"not (?:raise|throw|crash|fail)\b|\b(?:doesn'?t|won'?t|mustn'?t|shouldn'?t) "
                              r"(?:raise|throw|crash|fail)\b|\bwithout (?:raising|throwing|crashing|an? (?:error|"
                              r"exception))\b|\bnon (?:deve |dovrebbe |può )?(?:mai )?(?:sollevare|lanciare|generare) "
                              r"(?:eccezioni|errori|un'eccezione|alcuna eccezione)\b|\bnon (?:deve |dovrebbe |può )?(?:mai )?"
                              r"(?:andare in crash|crashare|bloccarsi|fallire)\b|\bsenza (?:sollevare|lanciare|"
                              r"eccezioni|errori|andare in crash)\b|\bmai (?:eccezioni|errori|in crash)\b|"
                              r"\bne (?:doit|devrait) (?:pas|jamais) (?:planter|échouer|lever)\b|\bsans (?:planter|"
                              r"erreur|exception)\b|\bno debe (?:fallar|lanzar|romperse)\b|\bnunca (?:falla|lanza)\b|"
                              r"\bsin (?:fallar|errores|excepciones)\b|\bdarf nicht (?:abstürzen|werfen|fehlschlagen)\b|"
                              r"\bohne (?:Absturz|Fehler|Ausnahme)\b|\bnão deve (?:falhar|lançar)\b", I), False),
    RAISES: (re.compile(r"\b(?:raises?|throws?|solleva|sollevare|lancia|lanciare|genera|lève|lever|lanza|lanzar|"
                        r"wirft|werfen|lança)\s+(?:an?\s+|un[oa']?\s*|une\s+|una\s+|ein(?:e|en)?\s+)?"
                        r"`?([A-Z]\w*(?:Error|Exception|Warning))`?", 0), False),
    ROUNDTRIP: (re.compile(r"\bround[- ]?trip\w*|\binverse of\b|\binvers[ae] (?:di|de)\b|\bandata e ritorno\b|"
                           r"\breversib\w*|\blossless\b|\bsenza perdit\w*|\baller[- ]retour\b|\bida y vuelta\b|"
                           r"\bverlustfrei\b|\bsem perdas?\b|(\w+)\(\s*(\w+)\(\s*(\w+)\s*\)\s*\)\s*==\s*\3\b", I),
                False),
    PERFORMANCE: (re.compile(r"\b(?:under|within|in less than|less than|below|in at most|in|entro|in meno di|sotto|"
                             r"en moins de|en|en menos de|unter|innerhalb von|em menos de|em)\s+(\d+(?:[.,]\d+)?)\s*"
                             r"(ms|msec|milliseconds?|millisecond[io]|millisecondes?|milisegundos?|millisekunden|µs|"
                             r"us|microseconds?|microsecond[io]|s|sec|secs|seconds?|second[io]|secondes?|segundos?|"
                             r"sekunden)\b", I), False),
    DETERMINISTIC: (re.compile(r"\bdeterminist\w*|\bsame (?:input|inputs|arguments?) (?:always )?(?:gives?|returns?|"
                               r"produces?|yields?) the same\b|\bstess[oi] (?:input|argomenti?)\b.{0,30}\bstess[oi] "
                               r"(?:risultat\w*|output)\b|\bdéterministe\b|\bdeterminista\b|\bdeterministisch\b", I),
                    False),
    PURE: (re.compile(r"\b(?:does not|doesn'?t|must not|mustn'?t|should not|shouldn'?t|never|without) "
                      r"(?:modify|modifying|mutate|mutating|change|changing|alter|altering) (?:the |its |any )?"
                      r"(?:input|inputs|argument|arguments|list|lists|parameter|parameters|caller'?s? data)\b|"
                      r"\bnon (?:deve |dovrebbe |può )?(?:mai )?(?:modific\w*|alter\w*|cambi\w*) (?:l'|gli |il |la |le |i )?"
                      r"(?:input|argoment\w*|list\w*|parametr\w*|dati in ingresso)\b|\bsenza modificar\w* (?:l'|gli |"
                      r"il |la |le |i )?(?:input|argoment\w*|list\w*|parametr\w*)\b|\bne modifie pas (?:l'|les |la |"
                      r"le )?(?:entrée|arguments?|liste)\b|\bno modifica (?:la |el |los )?(?:entrada|argumentos?|"
                      r"lista)\b|\bverändert (?:die |das |den )?(?:Eingabe|Argument\w*|Liste) nicht\b", I), False),
    NOT_NONE: (re.compile(r"\bnever returns? None\b|\b(?:must|should|does|will) not return None\b|"
                          r"\b(?:doesn'?t|won'?t) return None\b|\bnon (?:deve |dovrebbe |può )?(?:mai )?restituir\w* (?:mai )?None\b|"
                          r"\bnon restituisc\w* (?:mai )?None\b|\bmai None\b|\bnever (?:returns? )?null\b|"
                          r"\bne renvoie jamais None\b|\bnunca devuelve None\b|\bnie None\b", I), False),
    RETURNS_TYPE: (re.compile(r"\b(?:returns?|return|always returns?|restitui\w*|restituisc\w*|ritorn\w*|renvo\w*|"
                              r"retourn\w*|devuelv\w*|devolver|retorn\w*|gibt|liefert|zurückgeben)\s+(?:sempre\s+|always\s+|toujours\s+|siempre\s+|immer\s+)?"
                              r"(?:an?|un[oa']?|une|una|ein(?:e|en)?)\s*(list|lista|liste|Liste|string|stringa|"
                              r"chaîne|cadena|Zeichenkette|integer|int|intero|entier|entero|Ganzzahl|float|dict|"
                              r"dictionary|dizionario|dictionnaire|diccionario|Wörterbuch|boolean|bool|booleano|"
                              r"booléen|tuple|tupla|set|insieme)\b", I), False),
    FORMAT: (re.compile("|".join(f"(?:{cue.pattern})" for cue in FORMAT_CUES.values()), I), True),
}

# A format word that speaks of the INPUT the code tolerates, not of what it returns
FORMAT_IGNORED = re.compile(r"\bignor\w*|\bcase[- ]insensitive\b|\bregardless of\b|\bindipendentemente\b|"
                            r"\bsenza distinzione\b|\binsensible\b|\bunabhängig\b|\baccept\w*|\baccett\w*", I)

# ------------------------------------------------------------------------------------------------------------------ #
# Parameters
# ------------------------------------------------------------------------------------------------------------------ #

BETWEEN = re.compile(rf"\b(?:between|tra|fra|entre|zwischen)\s+{NUM}\s+(?:and|e|et|y|und)\s+{NUM}", I)
AT_MOST = re.compile(rf"\b(?:at most|no more than|not more than|never (?:more|greater|larger|higher) than|never "
                     rf"exceeds?|does not exceed|cannot exceed|up to|maximum(?: of)?|al massimo|non più di|non "
                     rf"superiore a|mai più di|mai superiore a|non supera|massimo|au plus|pas plus de|como máximo|"
                     rf"no más de|höchstens|maximal|no máximo)\s+{NUM}|(?:<=|≤)\s*{NUM}", I)
AT_LEAST = re.compile(rf"\b(?:at least|no less than|not less than|never (?:less|smaller|lower) than|minimum(?: of)?|"
                      rf"almeno|non meno di|mai meno di|non inferiore a|minimo|au moins|como mínimo|al menos|"
                      rf"mindestens|no mínimo)\s+{NUM}|(?:>=|≥)\s*{NUM}", I)
NON_NEGATIVE = re.compile(r"\bnon[- ]?negative\b|\bnever negative\b|\bnon negativ\w*|\bmai negativ\w*|"
                          r"\bpositif ou nul\b|\bno negativ\w*|\bnicht negativ\b|\bnão negativ\w*", I)
POSITIVE = re.compile(r"\b(?:strictly )?positive\b|\bpositiv[io]\b|\bpositiv[ae]\b", I)
PERCENTAGE = re.compile(r"\bpercentages?\b|\bpercent\b|\bper ?cento\b|\bpercentual\w*|\bpourcentage\b|"
                        r"\bporcentaje\b|\bProzent\w*", I)
# A percentage of change can be negative or over 100: no 0-100 bound then
PERCENT_CHANGE = re.compile(r"\b(?:change|increase|decrease|growth|difference|delta|variazion\w*|aument\w*|"
                            r"diminuzion\w*|crescita|differenz\w*|variation|cambio|crecimiento|Änderung|Wachstum)\b", I)
PROBABILITY = re.compile(r"\bprobabilit\w*|\bprobabilidad\b|\bWahrscheinlichkeit\b", I)
# A bound followed by one of these counts items or characters: the LENGTH of what is returned
COUNT_NOUN = re.compile(r"^\s*(?:items?|elements?|entries|results?|characters?|chars?|letters?|words?|rows?|lines?|"
                        r"records?|values?|elementi|elemento|voci|voce|risultat[oi]|caratter[ei]|lettere|parole|"
                        r"righe|linee|record|valori|éléments?|caractères?|mots|lignes|elementos?|caracteres?|"
                        r"palabras|filas|Elemente|Zeichen|Wörter|Zeilen|itens|linhas)\b", I)
SORT_DESCENDING = re.compile(r"descending|decreasing|reverse|newest first|most recent first|largest first|"
                             r"decrescente|inverso|più recent\w* prima|dal più recente|dal più grande|décroissant|"
                             r"descendente|absteigend|neueste zuerst", I)
SORT_KEY = re.compile(r"\b(?:sorted|ordered|ordinat[aeio]|tri[ée]e?s?|ordenad[ao]s?|sortiert)\s+(?:\w+\s+){0,2}?"
                      r"(?:by|per|par|por|nach)\s+(?:the\s+|il\s+|la\s+|lo\s+|le\s+|el\s+|dem\s+|der\s+)?"
                      r"`?([A-Za-z_][\w]*)`?|\b(?:by|per|par|por|nach)\s+`?([A-Za-z_]\w*)`?\s*(?:,\s*)?"
                      r"(?:in\s+)?(?:ascending|descending|crescente|decrescente)", I)
# Key words across languages (an Italian "per data" on items keyed "date")
KEY_SYNONYMS = {"data": "date", "nome": "name", "prezzo": "price", "età": "age", "punteggio": "score",
                "titolo": "title", "ora": "time", "orario": "time", "anno": "year", "valore": "value",
                "fecha": "date", "nombre": "name", "precio": "price", "edad": "age", "nom": "name", "prix": "price",
                "âge": "age", "Datum": "date", "Preis": "price", "Alter": "age", "preço": "price", "idade": "age"}
JSON_KEYS = re.compile(r"\b(?:with|containing|having|con|contenente|avec|mit|com)\s+(?:the\s+|le\s+|i\s+|gli\s+|"
                       r"los\s+|die\s+|os\s+)?(?:keys?|fields?|chiavi|campi|clés|champs|claves|campos|Schlüssel|"
                       r"Felder|chaves)\s+((?:`?[\w-]+`?(?:\s*,\s*|\s+(?:and|e|et|y|und)\s+)?){1,12})", I)
JSON_KEY_NAME = re.compile(r"`?([A-Za-z_][\w-]*)`?")
PERF_SIZE = re.compile(r"\b(?:for|with|on|of|per|con|su|di|pour|avec|para|für|mit|bei|com)\s+(?:an?\s+|un[oa]?\s+|"
                       r"une\s+|einer?\s+)?(?:input\s+|list\s+|lista\s+|array\s+|liste\s+)?(?:of\s+|di\s+|de\s+|von\s+)?"
                       r"(\d[\d,._' ]*\d|\d)\s*(k|thousand|mila|mille|mil|tausend|m|million|milioni|millions|"
                       r"millones|millionen|milhões)?\s*(?:items?|elements?|elementi|entries|voci|rows?|righe|records?|"
                       r"values?|valori|numbers?|numeri|characters?|caratteri|chars?|strings?|stringhe|éléments|"
                       r"elementos|Elemente|Einträge|Zeichen|events?|eventi|words?|parole|lines?|linee|itens)\b", I)
SIZE_MULTIPLIERS = {"k": 1_000, "thousand": 1_000, "mila": 1_000, "mille": 1_000, "mil": 1_000, "tausend": 1_000,
                    "m": 1_000_000, "million": 1_000_000, "milioni": 1_000_000, "millions": 1_000_000,
                    "millones": 1_000_000, "millionen": 1_000_000, "milhões": 1_000_000}
UNIT_SECONDS = (("µs", 1e-6), ("us", 1e-6), ("micro", 1e-6), ("ms", 1e-3), ("msec", 1e-3), ("milli", 1e-3),
                ("mili", 1e-3), ("s", 1.0), ("sec", 1.0), ("second", 1.0), ("secondes", 1.0), ("segundo", 1.0),
                ("sekunden", 1.0))
RETURN_TYPES = {"list": "list", "lista": "list", "liste": "list", "string": "str", "stringa": "str", "chaîne": "str",
                "cadena": "str", "zeichenkette": "str", "integer": "int", "int": "int", "intero": "int",
                "entier": "int", "entero": "int", "ganzzahl": "int", "float": "float", "dict": "dict",
                "dictionary": "dict", "dizionario": "dict", "dictionnaire": "dict", "diccionario": "dict",
                "wörterbuch": "dict", "boolean": "bool", "bool": "bool", "booleano": "bool", "booléen": "bool",
                "tuple": "tuple", "tupla": "tuple", "set": "set", "insieme": "set"}

# Input classes of "never crashes on X" / "raises E for X": name -> cue (checked in this order; none = any input)
INPUT_CLASSES = (
    ("empty", re.compile(r"\bempty\b|\bvuot\w*|\bvide\b|\bvac[ií]\w*|\bleer\w*|\bblank\b|\bvazi\w*", I)),
    ("none", re.compile(r"\bNone\b|\bnull\b|\bnil\b|\bnessun valore\b|\bmissing value", I)),
    ("negative", re.compile(r"\bnegativ\w*|\bnégati\w*", I)),
    ("zero", re.compile(r"\bzero\b|\bcero\b|\bnull(?:e)?\s*\(0\)", I)),
    ("unicode", re.compile(r"\bunicode\b|\baccent\w*|\bnon[- ]ASCII\b|\bemoji\w*|\bcaratteri speciali\b|"
                           r"\bspecial characters\b|\bcaractères spéciaux\b|\bcaracteres especiales\b|"
                           r"\bSonderzeichen\b", I)),
    ("whitespace", re.compile(r"\bwhite ?space\w*|\bspazi\b|\bsolo spazi\b|\bespaces\b|\bespacios\b|"
                              r"\bLeerzeichen\b", I)),
    ("large", re.compile(r"\bvery (?:long|large|big)\b|\bhuge\b|\benorm\w*|\bmolto (?:lung|grand)\w*|"
                         r"\btrès (?:long|grand)\w*|\bmuy (?:larg|grand)\w*|\bsehr (?:lang|groß)\w*", I)),
    ("invalid", re.compile(r"\binvalid\b|\bmalformed\b|\bbad\b|\bwrong\b|\bgarbage\b|\bnon valid\w*|\bmalformat\w*|"
                           r"\berrat\w*|\bsbagliat\w*|\binvalide\b|\binválid\w*|\bungültig\w*|\bfehlerhaft\w*", I)),
)
# What kind of malformed text an "invalid X" speaks of (the probe has examples of each)
INVALID_FAMILIES = (
    ("date", re.compile(r"\bdates?\b|\bdate(?:time)?s?\b|\bdat[ae]\b|\bdate\b|\bfechas?\b|\bDatum\b|\btimestamp\w*",
                        I)),
    ("json", re.compile(r"\bJSON\b", I)),
    ("number", re.compile(r"\bnumbers?\b|\bnumer\w*|\bnombres?\b|\bnúmeros?\b|\bZahl\w*|\bnumeric\w*", I)),
    ("email", re.compile(r"\be-?mails?\b|\bindirizz\w* email\b|\bcorreo\b", I)),
    ("url", re.compile(r"\bURLs?\b|\blinks?\b|\bindirizz\w* web\b", I)),
)

# Inverse pairs for a round trip: (forward, backward) name parts, a regex with a group mirrored in the other name
INVERSE_PAIRS = (("encode", "decode"), ("serialize", "deserialize"), ("serialise", "deserialise"), ("dumps", "loads"),
                 ("dump", "load"), ("pack", "unpack"), ("encrypt", "decrypt"), ("compress", "decompress"),
                 ("format", "parse"), ("escape", "unescape"), ("quote", "unquote"), ("marshal", "unmarshal"),
                 ("to_", "from_"), ("codifica", "decodifica"), ("cifra", "decifra"), ("comprimi", "decomprimi"),
                 ("render", "parse"), ("stringify", "parse"), ("write", "read"), ("save", "load"))

# Unannotated parameters: the name says the type (the probe generates values of it)
NAME_HINTS = (
    (r"(?:^|_)(?:date|dates|time|when|moment|timestamp|ts|dt|datetime|instant|data|ora)$", "datetime"),
    (r"(?:^|_)(?:items|values|numbers|nums|xs|ys|list|lst|arr|array|elements|seq|sequence|scores|prices|ints|"
     r"amounts|elementi|valori|numeri)$", "list"),
    (r"(?:^|_)(?:words|names|tags|lines|strings|labels|keys|titles|parole|nomi|righe)$", "list_str"),
    (r"(?:^|_)(?:s|text|txt|string|str|name|title|word|slug|label|line|query|path|url|email|key|code|message|msg|"
     r"testo|nome|titolo|parola|riga|chiave|stringa|raw|source|token|value_str|iso)$", "str"),
    (r"(?:^|_)(?:n|i|j|k|count|size|num|number|limit|index|idx|length|len|amount|qty|quantity|year|month|day|hours?|"
     r"minutes?|seconds?|width|height|depth|level|step|offset|page|numero|anno|mese|giorno)$", "int"),
    (r"(?:^|_)(?:x|y|z|ratio|rate|score|weight|temperature|price|factor|alpha|beta|prob|probability|percent|"
     r"percentage|celsius|fahrenheit|prezzo|peso)$", "float"),
    (r"(?:^|_)(?:mapping|dict|config|options|params|record|row|payload|obj|data_dict|settings|attrs|meta|"
     r"metadata)$", "dict"),
    (r"(?:^|_)(?:flag|enabled|strict|verbose|force|dry_run)$|^(?:is|has|use)_", "bool"),
)

# A file the turn reads that may hold the requirements (a spec, an issue, a task)
SPEC_FILE = re.compile(r"(?:^|[/\\])(?:spec|specs|specification|specifica|specifiche|requirements?|requisiti|"
                       r"issue|issues|ticket|story|stories|acceptance|task|tasks|problem|feature|features|"
                       r"design|brief|consegna|compito)[^/\\]*\.(?:md|txt|rst|adoc|markdown)$", I)
SPEC_TOOLS = ("read_file", "forge_issue")

# Sentence split (bullets, numbered lists, sentence ends)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+(?=[A-ZÀ-ÖØ-Þ`\"'(])|\n\s*(?:[-*•]|\d+[.)])?\s*|\n")
# Explicit function names: `name`, `name()`, name(...)
CALLED_NAME = re.compile(r"`([A-Za-z_][\w.]*)(?:\([^`]*\))?`|\b([A-Za-z_]\w*)\(")

# kind -> lowercase stems: the kind's regex runs only on a sentence holding one of them (str `in`, ~13 us for a
# 300-character request that holds none). Every alternative of a cue must contain one of its stems (the sweep test
# checks the examples of every kind)
_DIGIT_UNITS = tuple(f"{digit}{unit}" for digit in "0123456789" for unit in ("s", "ms", "µs", "us"))
KIND_STEMS: dict[str, tuple[str, ...]] = {
    UTC: ("utc", "gmt", "zulu", "+00:00"),
    AWARE: ("aware", "naive", "fuso orario", "fuseau", "zona horaria", "zeitzone"),
    ISO_DATE: ("iso",),
    JSON: ("json",),
    RANGE: ("between", "tra ", "fra ", "entre ", "zwischen", "at most", "more than", "greater than", "larger than",
            "higher than", "exceed", "up to", "maxim", "massim", "più di", "superiore", "supera", "au plus", "plus de",
            "máximo", "más de", "höchstens", "at least", "less than", "smaller than", "lower than", "minim",
            "almeno", "meno di", "inferiore", "au moins", "mínimo", "al menos", "mindestens", "<=", ">=", "≤", "≥",
            "negativ", "positi", "négati", "percent", "per cento", "pourcentage", "porcentaje", "prozent",
            "probabil", "wahrscheinlich"),
    NON_EMPTY: ("empty", "vuot", "vide", "vacío", "vacio", "vacía", "vacia", "leer", "vazi"),
    IDEMPOTENT: ("idempot", "twice", "due volte", "deux fois", "dos veces", "zweimal", "=="),
    SORTED: ("sort", "order", "ascend", "descend", "ordin", "crescente", "trié", "triee", "ordre", "ordenad",
             "orden ", "aufsteigend", "absteigend"),
    UNIQUE: ("duplica", "unique", "distinct", "distint", "dedup", "doublon", "duplikat", "unic"),
    NO_EXCEPTION: ("rais", "throw", "crash", "fail", "solleva", "lancia", "genera", "eccezion", "error", "errori",
                   "planter", "échouer", "lever", "lanza", "falla", "fallar", "excepcion", "abstürz", "werfen",
                   "absturz", "fehler", "ausnahme", "falhar", "lançar", "bloccarsi"),
    RAISES: ("rais", "throw", "solleva", "lancia", "genera", "lève", "lever", "lanza", "wirft", "werfen", "lança"),
    ROUNDTRIP: ("round", "invers", "andata e ritorno", "reversib", "lossless", "perdit", "aller", "ida y vuelta",
                "verlustfrei", "perda", "=="),
    PERFORMANCE: (" ms", "msec", "milli", "mili", "µs", "micro", "sec", "second", "segund", "sekund", " s ",
                  " s.", " s,") + _DIGIT_UNITS,
    DETERMINISTIC: ("determinist", "déterministe", "same input", "same argument", "stesso input", "stessi input",
                    "stesso argomento", "stessi argomenti"),
    PURE: ("modif", "mutat", "alter", "chang", "cambi", "veränder"),
    NOT_NONE: ("none", "null"),
    RETURNS_TYPE: ("return", "restitui", "ritorn", "renvo", "retourn", "devuelv", "devolver", "retorn", "gibt",
                   "liefert", "zurückgeben"),
    FORMAT: ("lower", "upper", "minuscol", "maiuscol", "minuscul", "majuscul", "minúscul", "mayúscul",
             "kleinbuchstaben", "großbuchstaben", "kleingeschrieben", "leading", "trailing", "trimmed", "stripped",
             "spazi", "espace", "espacio", "slug", "url", "uuid", "snake", "ascii", "hex", "esadecimal"),
}
# The one pre-filter over the whole text (the detector's zero-cost path on a turn that states no checkable requirement)
ALL_STEMS: tuple[str, ...] = tuple(dict.fromkeys(stem for stems in KIND_STEMS.values() for stem in stems))
