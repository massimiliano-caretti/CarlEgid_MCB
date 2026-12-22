"""
Deterministic detectors of the Intent Contract: no model call, microseconds per request.

  action_of        answer | explain | research | plan | create | modify | act_outside
  read_only_of     the user asked to explain / analyse / propose WITHOUT changing anything (precision first: a wrong
                   True would later block legitimate edits, so an unclear request stays False)
  answer_format_of command_only | one_line | max_sentences:N | table | full_file | no_explanations
  answer_language_of  "answer in Italian" -> "Italian"
  vague_terms_of   vague comparatives without a metric ("faster", "cleaner", "più veloce")
  commands_of      commands quoted in the request (backticks / shell blocks) with the expected output when stated
  examples_of      input -> output examples ("parse('1h30m') = 5400", "with input X returns Y")
  constraints_of   constraint sentences of the request (negative / limiting ones, and the requirement kinds)
  is_follow_up     a short follow-up of the previous task ("do it for Y too", "anche per Y", "same for")
  urls_of          the links written in the request (http/https and bare www.*), at most MAX_URLS
  wants_verified_links  the user asks for links / streams / downloads that WORK ("make sure", "che funzioni")

The patterns are multilingual user-facing data (what users write: IT/EN, plus fr/es/de/pt where cheap), matched on
lower-cased text like engine/agents/modes/requirements.py.
"""

from __future__ import annotations

import re

from engine.agents.modes.requirements import GENERIC, classify, prose_of, split_sentences
from engine.llm.catalogue.model_router import FOLLOW_UP_PATTERN

ANSWER, EXPLAIN, RESEARCH, PLAN, CREATE, MODIFY, ACT_OUTSIDE = (
    "answer", "explain", "research", "plan", "create", "modify", "act_outside")
ACTIONS = (ANSWER, EXPLAIN, RESEARCH, PLAN, CREATE, MODIFY, ACT_OUTSIDE)

MAX_COMMANDS = 4
MAX_EXAMPLES = 4
MAX_CONSTRAINTS = 6
MAX_VAGUE = 3
FOLLOW_UP_MAX_WORDS = 20

# --------------------------------------------------------------------------- #
# Action class
# --------------------------------------------------------------------------- #

# Where an imperative verb starts: beginning of the text / of a sentence or clause, after a conjunction or a polite form
_IMPERATIVE_AT = (r"(?:^|[.!?;:\n]\s*|,\s*|\b(?:and|then|also|now|please|so|e|poi|anche|ora|adesso|quindi|infine|"
                  r"per favore|puoi|potresti|can you|could you|would you|i want you to|i need you to|vorrei che|devi|"
                  r"et|puis|y|luego|und|dann|e depois)\s+)(?:please\s+|per favore\s+|pls\s+)?")
_VERBS = {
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
_IMPERATIVE = {kind: re.compile(_IMPERATIVE_AT + r"(?:" + verbs + r")\b(?!-)", re.IGNORECASE | re.MULTILINE)
               for kind, verbs in _VERBS.items()}
_ANYWHERE = {kind: re.compile(r"\b(?:" + verbs + r")\b", re.IGNORECASE) for kind, verbs in _VERBS.items()}
# "how to send an email", "come si fa a pubblicare": a question about the action, not the action
_HOW_TO = re.compile(r"\b(how (?:do i|do you|to|can i|should i|would i)|come (?:si fa a|faccio a|posso|si può|fare a)|"
                     r"comment (?:faire|puis-je)|cómo (?:puedo|se)|wie kann ich|como (?:posso|faço))\b", re.IGNORECASE)
_EXPLAIN_QUESTION = re.compile(
    r"^\s*(?:what does|what do|how does|how do(?:es)? (?:this|the|it)|why does|why is|why do|what is the purpose|"
    r"cosa fa|che cosa fa|come funziona|perch[eé] (?:questo|il|la|lo|non)|a cosa serve|"
    r"que fait|comment fonctionne|qué hace|cómo funciona|was macht|wie funktioniert|o que faz|como funciona)\b",
    re.IGNORECASE)
_QUESTION_OPENER = re.compile(
    r"^\s*(?:what|which|who|when|where|why|how|is|are|can|does|do|cosa|che|chi|quando|dove|perch[eé]|come|quale|quanto|"
    r"qu'|quel|quoi|qué|quién|cuándo|dónde|was|wer|wann|wo|warum|wie|o que|quem|quando|onde|por que)\b",
    re.IGNORECASE)

_DOING = (ACT_OUTSIDE, MODIFY, CREATE)


def action_of(text: str, read_only: bool | None = None) -> str:
    """Action class of the request (deterministic; the first imperative verb decides, act_outside first)."""
    prose = prose_of(text).strip()
    if not prose:
        return ANSWER
    if read_only is None:
        read_only = read_only_of(text)
    if read_only:
        return PLAN if _IMPERATIVE[PLAN].search(prose) and not _IMPERATIVE[EXPLAIN].search(prose) else EXPLAIN
    how_to = bool(_HOW_TO.search(prose))
    if not how_to and _IMPERATIVE[ACT_OUTSIDE].search(prose):
        return ACT_OUTSIDE
    # Doing verbs (modify / create) win over plan / research / explain ("find the bug and fix it" -> modify);
    # within each group the first imperative decides
    for group in ((MODIFY, CREATE), (PLAN, RESEARCH, EXPLAIN)):
        if how_to and group[0] == MODIFY:
            continue                                 # "how do I add a column?" is a question
        first: tuple[int, str] | None = None
        for kind in group:
            match = _IMPERATIVE[kind].search(prose)
            if match and (first is None or match.start() < first[0]):
                first = (match.start(), kind)
        if first is not None:
            return first[1]
    if _EXPLAIN_QUESTION.match(prose):
        return EXPLAIN
    if _QUESTION_OPENER.match(prose) or prose.rstrip().endswith("?"):
        return ANSWER
    for kind in (MODIFY, CREATE):                    # a verb in the middle ("the parser needs a fix"): weaker signal
        if _ANYWHERE[kind].search(prose) and not how_to:
            return kind
    return ANSWER


# --------------------------------------------------------------------------- #
# Read-only request
# --------------------------------------------------------------------------- #

# The forbidden change must end the clause: "don't change anything" is read-only, "don't change anything else" (scope)
# and "don't change anything in utils.py" (protected file) are not
_END = (r"(?=\s*(?:[.,;:!?)]|$|\b(?:yet|for now|please|until|before|just|only|and|but|ancora|per ora|per favore|"
        r"finché|prima|solo|e|ma|pour l'instant|todavía|por ahora|noch|ainda)\b))")
READ_ONLY_EXPLICIT = re.compile(
    # English
    r"\b(?:don'?t|do not|never)\s+(?:change|modify|edit|touch|write|alter)\s+(?:anything|any (?:code|files?)|the code|"
    r"any of the (?:code|files))" + _END +
    r"|\bwithout (?:changing|modifying|editing|touching) (?:anything|any (?:code|files?)|the code)" + _END +
    r"|\b(?:don'?t|do not)\s+make (?:any )?(?:code )?changes" + _END +
    r"|\b(?:just|only) (?:tell|explain|show|describe) me\b|\bjust explain\b|\bexplain only\b|\bonly explain\b"
    r"|\b(?:propose|suggest) (?:it |them |a (?:fix|solution|plan|change) |the (?:fix|solution|plan|changes?) )?first\b"
    r"|\bfirst (?:propose|suggest)\b"
    r"|\b(?:don'?t|do not) (?:implement|apply) (?:it|anything|them|the (?:fix|change)s?)?\s*(?:yet|for now)\b"
    r"|\bbefore (?:changing|making (?:any )?changes|editing|touching) anything\b"
    # Italian
    r"|\bnon (?:modificare|cambiare|toccare|scrivere|alterare) (?:niente|nulla|il codice|alcun file|nessun file|i file)"
    + _END +
    r"|\bsenza (?:modificare|cambiare|toccare) (?:niente|nulla|il codice|alcun file|i file)" + _END +
    r"|\bnon fare (?:nessuna |alcuna )?modific\w+" + _END +
    r"|\b(?:dimmi|spiegami|mostrami|descrivimi) solo\b|\bsolo (?:spiegazione|spiegarmi|spiegare)\b"
    r"|\b(?:proponi|proponimi|suggerisci|suggeriscimi) (?:\w+ )?prima\b|\bprima (?:proponi|proponimi|suggerisci)\b"
    r"|\bnon (?:applicare|implementare) (?:ancora|niente|nulla|per ora)\b"
    # French, Spanish, German, Portuguese
    r"|\bne (?:modifie|change|touche) rien" + _END + r"|\bexplique[- ]moi seulement\b"
    r"|\bpropose d'abord\b|\bsans rien modifier\b"
    r"|\bno (?:modifiques|cambies|toques) nada" + _END + r"|\bsolo expl[ií]ca(?:me)?\b"
    r"|\bprop[oó]n(?:me)? primero\b|\bsin modificar nada\b"
    r"|\bändere nichts" + _END + r"|\bnur erklären\b|\bschlag\w* zuerst vor\b|\bohne etwas zu ändern\b"
    r"|\bnão (?:altere|mude|modifique|toque) (?:em )?nada" + _END + r"|\bapenas expli(?:que|ca)\b"
    r"|\bproponha primeiro\b|\bsem (?:alterar|modificar) nada\b",
    re.IGNORECASE)
# Explain-only openers ("spiegami cosa fa", "explain how X works"): read-only unless an action verb appears anywhere
EXPLAIN_OPENER = re.compile(
    r"^\s*(?:(?:please|per favore|can you|could you|puoi|potresti)\s+)?"
    r"(?:explain|describe|walk me through|spiegami|spiega|descrivi|illustrami|explique|explica|erkläre|explique)\b"
    r"|" + _EXPLAIN_QUESTION.pattern, re.IGNORECASE)
_ACTION_ANYWHERE = re.compile(r"\b(?:" + "|".join(_VERBS[kind] for kind in _DOING) + r"|do it|fallo|then do|e poi)\b",
                              re.IGNORECASE)


def read_only_of(text: str) -> bool:
    """True only when the user clearly asked not to change anything (explicit) or only asked for an explanation."""
    prose = prose_of(text)
    if READ_ONLY_EXPLICIT.search(prose):
        return True
    if EXPLAIN_OPENER.match(prose):
        rest = prose[EXPLAIN_OPENER.match(prose).end():]
        return not _ACTION_ANYWHERE.search(rest)
    return False


# --------------------------------------------------------------------------- #
# Answer format and language
# --------------------------------------------------------------------------- #

_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "una": 1, "un": 1, "due": 2, "tre": 3, "quattro": 4,
            "cinque": 5, "deux": 2, "trois": 3, "dos": 2, "tres": 3, "zwei": 2, "drei": 3, "duas": 2, "três": 3}
COMMAND_ONLY = re.compile(
    r"\b(?:only|just) (?:the|a) (?:command|one-liner)\b|\bthe command only\b|\bcommand only\b"
    r"|\bsolo (?:il|un) comando\b|\bsoltanto (?:il|un) comando\b|\bil comando e basta\b|\bsolo la riga di comando\b"
    r"|\bseulement la commande\b|\bsolo el comando\b|\bnur (?:den|der) befehl\b|\bapenas o comando\b",
    re.IGNORECASE)
MAX_SENTENCES = re.compile(
    r"\b(?:in|with|at most|max(?:imum)?|no more than|al massimo|massimo|in non più di|en|em|in höchstens)\s+"
    r"(\d|one|two|three|four|five|una|un|due|tre|quattro|cinque|deux|trois|dos|tres|zwei|drei|duas|três)\s+"
    r"(?:sentences?|frasi|frase|phrases?|oraciones|frases|sätzen|satz)\b"
    r"|\b(one|a single|una sola|un'?unica) (?:sentence|frase)\b",          # never a bare "una frase" (di Dante)
    re.IGNORECASE)
ONE_LINE = re.compile(r"\b(?:in )?(?:one|a single) line\b|\bone-liner\b|\bin (?:una|una sola|un'?unica) riga\b"
                      r"|\ben une (?:seule )?ligne\b|\ben una (?:sola )?línea\b|\bin einer zeile\b|\bem uma (?:só )?linha\b",
                      re.IGNORECASE)
TABLE = re.compile(
    r"\b(?:answer|reply|show|list|give|present|format|put|summari[sz]e|compare|rispondi|mostra\w*|elenca\w*|dammi|"
    r"presenta\w*|metti|riassumi|confronta|organizza|réponds|montre|présente|responde|muestra|presenta|zeige|antworte|mostre|"
    r"apresente)\b[^.\n]{0,40}\b(?:as a|in a|in|as|come|sotto forma di|in una|en|em|en una|em uma|als)\s+"
    r"(?:markdown\s+)?(?:table|tabella|tableau|tabla|tabelle|tabela)\b"
    r"|\b(?:table|tabella|tableau|tabla|tabelle|tabela) (?:format|form)\b|\bformato tabella\b|\btabular form\b",
    re.IGNORECASE)
FULL_FILE = re.compile(
    r"\b(?:show|give|print|return|send|output|write out|paste|answer with|mostra|mostrami|dammi|stampa|restituisci|"
    r"incolla|montre|donne|muestra|dame|zeig\w*|gib|mostre|me dê)\b[^.\n]{0,15}\b(?:the |me the |il |l'|tutto il |"
    r"le |el |die |das |o )?(?:whole|full|entire|complete|intero|completo|ganze|completo|entier|inteiro)?\s*"
    r"(?:file|fichier|archivo|datei|arquivo)\s*(?:intero|completo|complet|entero|komplett)?\b(?=[^.\n]{0,25}"
    r"(?:whole|full|entire|complete|intero|completo|complet|entier|entero|komplett|ganze|inteiro))"
    r"|\b(?:the )?(?:whole|full|entire|complete) (?:updated |modified |new )?file\b(?=[^.\n]{0,40}\b(?:answer|reply|"
    r"output|show|print|paste|back)\b)|\b(?:il file (?:intero|completo)|tutto il file|l'intero file)\b(?=[^.\n]{0,40}"
    r"\b(?:rispondi|mostra|stampa|incolla|restituisci)\b)"
    r"|\b(?:reply|answer|respond|rispondi) with the (?:whole|full|entire|complete) file\b"
    r"|\b(?:dammi|mostrami|stampami|restituiscimi) (?:il file (?:intero|completo)|tutto il file|l'intero file)\b"
    r"|\b(?:give|show|print|send) me the (?:whole|full|entire|complete) (?:updated |modified |new )?file\b",
    re.IGNORECASE)
NO_EXPLANATIONS = re.compile(
    r"\bno explanations?\b|\bwithout (?:any )?explanations?\b|\bno commentary\b|\bjust the code\b|\bonly the code\b"
    r"|\bdon'?t explain\b|\bsenza (?:nessuna )?spiegazion[ei]\b|\bniente spiegazioni\b|\bsolo il codice\b"
    r"|\bnon spiegare\b|\bsans explications?\b|\bseulement le code\b|\bsin explicaci(?:ón|ones)\b|\bsolo el código\b"
    r"|\bohne erklärungen?\b|\bnur den code\b|\bsem explicaç(?:ão|ões)\b|\bapenas o código\b",
    re.IGNORECASE)
LANGUAGES = {
    "English": r"english|inglese|anglais|inglés|englisch|inglês",
    "Italian": r"italian|italiano|italien|italienisch",
    "French": r"french|francese|français|francés|französisch|francês",
    "Spanish": r"spanish|spagnolo|espagnol|español|spanisch|espanhol",
    "German": r"german|tedesco|allemand|alemán|deutsch|alemão",
    "Portuguese": r"portuguese|portoghese|portugais|portugués|portugiesisch|português",
}
ANSWER_LANGUAGE = re.compile(
    r"\b(?:answer|reply|respond|write|explain|tell me|rispondi|rispondimi|scrivi|scrivimi|spiega|spiegami|dimmi|réponds|écris|"
    r"responde|respóndeme|escribe|antworte|schreib\w*|responda|escreva)\b[^.\n]{0,25}\b(?:in|en|auf|em)\s+"
    r"(" + "|".join(LANGUAGES.values()) + r")\b", re.IGNORECASE)


def answer_format_of(text: str) -> str | None:
    prose = prose_of(text)
    if COMMAND_ONLY.search(prose):
        return "command_only"
    match = MAX_SENTENCES.search(prose)
    if match:
        word = (match.group(1) or match.group(2) or "").lower()
        count = int(word) if word.isdigit() else _NUMBERS.get(word, 1)
        if count >= 1:
            return f"max_sentences:{count}"
    if ONE_LINE.search(prose):
        return "one_line"
    if TABLE.search(prose):
        return "table"
    if FULL_FILE.search(prose):
        return "full_file"
    if NO_EXPLANATIONS.search(prose):
        return "no_explanations"
    return None


def answer_language_of(text: str) -> str | None:
    match = ANSWER_LANGUAGE.search(prose_of(text))
    if not match:
        return None
    word = match.group(1).lower()
    return next((name for name, words in LANGUAGES.items() if re.fullmatch(words, word, re.IGNORECASE)), None)


# --------------------------------------------------------------------------- #
# Vague comparatives (coding)
# --------------------------------------------------------------------------- #

PERFORMANCE_TERMS = re.compile(
    r"\b(faster|quicker|speed (?:it )?up|more efficient|more performant|optimi[sz]e|optimi[sz]ation|"
    r"più veloce|più rapido|velocizza\w*|più efficiente|ottimizza\w*|"
    r"plus rapide|optimise[rz]?|más rápido|optimiza\w*|schneller|optimier\w*|mais rápido|otimiz\w*)\b",
    re.IGNORECASE)
QUALITY_TERMS = re.compile(
    r"\b(better|cleaner|nicer|more readable|more elegant|simpler|improve|"
    r"migliore|migliora\w*|più pulito|più leggibile|più elegante|più semplice|"
    r"meilleur|plus propre|améliore\w*|mejor|más limpio|mejora\w*|besser|sauberer|verbesser\w*|melhor|mais limpo|"
    r"melhor\w*)\b",
    re.IGNORECASE)
# A measurable target next to the comparative: no need to measure the goal itself
METRIC = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:ms|s|sec|seconds?|secondi|min|minutes?|minuti|%|x|times|volte|mb|gb|kb|rps|qps|req/s|ops|fps|"
    r"requests?|richieste)\b|\b(?:below|under|less than|at most|sotto|meno di|al massimo|moins de|menos de|unter)\s+\d"
    r"|\b(?:benchmark|profil\w*|latency|latenza|throughput|p9[59]|big-?o|o\(n)",
    re.IGNORECASE)


def vague_terms_of(text: str) -> list[str]:
    """Vague comparatives of the request when it gives no metric (performance terms first)."""
    prose = prose_of(text)
    if METRIC.search(prose):
        return []
    found: list[str] = []
    for pattern in (PERFORMANCE_TERMS, QUALITY_TERMS):
        for match in pattern.finditer(prose):
            term = match.group(1).lower()
            if term not in found:
                found.append(term)
    return found[:MAX_VAGUE]


def is_performance_term(term: str) -> bool:
    return bool(PERFORMANCE_TERMS.fullmatch(term or ""))


# --------------------------------------------------------------------------- #
# Quoted commands and their expected output
# --------------------------------------------------------------------------- #

_EXECUTABLES = (r"python3?|py|pytest|pip|uv|poetry|tox|nox|ruff|mypy|flake8|black|npm|npx|yarn|pnpm|node|deno|bun|"
                r"jest|vitest|tsc|make|cmake|ctest|cargo|rustc|go|gradle|gradlew|\./gradlew|mvn|java|javac|dotnet|"
                r"ruby|rake|bundle|rspec|php|composer|phpunit|swift|bash|sh|zsh|docker|curl|\./[\w./-]+|"
                r"manage\.py|django-admin|flask|uvicorn|gunicorn|streamlit|julia|Rscript|lua|perl|dart|flutter|mix|"
                r"elixir|ghc|stack|cabal|zig|gcc|g\+\+|clang|bazel|sbt")
COMMAND_TEXT = re.compile(r"^\s*\$?\s*((?:" + _EXECUTABLES + r")(?:\s+\S.*)?)$")
INLINE_CODE = re.compile(r"`([^`\n]{2,200})`")
SHELL_BLOCK = re.compile(r"```(?:bash|sh|shell|console|zsh|terminal|cmd|powershell|ps1)?\s*\n(.*?)```", re.DOTALL)
_EXPECT = (r"\s*,?\s*(?:and\s+)?(?:it\s+|that\s+it\s+)?(?:should|must|has to|will|deve|dovrebbe|doit|debe|muss|deve|"
           r"needs to)?\s*(?:prints?|outputs?|returns?|shows?|gives?|displays?|exits? with|stampa(?:re)?|"
           r"restituisc[ea]|restituire|dà|dare|mostra(?:re)?|ritorna(?:re)?|esce con|affiche[rz]?|imprim(?:e|ir)|"
           r"devuelve|muestra|ausgeben|gibt|imprimir|retorn(?:a|ar)|mostrar)\s*:?\s*"
           r"(`[^`\n]+`|\"[^\"\n]+\"|'[^'\n]+'|[^\s,.;]+(?:\.\d+)?)")
EXPECTED_AFTER = re.compile(_EXPECT, re.IGNORECASE)
# An unquoted expected output is a value only when it looks like one: a number, an ALL-CAPS word (OK, PASSED), a
# literal, or a token with symbols (key=value, [], 3/4). A plain word is prose: "prints the right totals" is not
# "prints `the`" (night trial 2026-12-20, v2/02: the final gate failed a correct fix on that and started a review
# round, about 80 s and two strategy resets after the tests were green)
UNQUOTED_VALUE = re.compile(r".*\d.*|[A-Z][A-Z_]+|(?i:true|false|none|null|nil|ok|yes|no)|.*[^\w\s].*")


def _strip_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "`\"'":
        return text[1:-1].strip()
    return text


def commands_of(text: str) -> tuple[list[str], dict[str, str]]:
    """
    Commands quoted in the request (inline code that starts with a known executable, lines of a shell block) and the
    expected output stated right after one ("`python -m x data.csv` prints 42", "deve stampare OK").
    """
    commands: list[str] = []
    expected: dict[str, str] = {}
    source = text or ""
    for block in SHELL_BLOCK.finditer(source):
        for line in block.group(1).splitlines():
            match = COMMAND_TEXT.match(line)
            if match and match.group(1).strip() not in commands:
                commands.append(match.group(1).strip())
    prose = CODE_FENCE_ANY.sub(" ", source)
    for match in INLINE_CODE.finditer(prose):
        found = COMMAND_TEXT.match(match.group(1))
        if not found:
            continue
        command = found.group(1).strip()
        if command not in commands:
            commands.append(command)
        after = EXPECTED_AFTER.match(prose[match.end():match.end() + 120])
        if after and command not in expected:
            raw = after.group(1)
            value = _strip_quotes(raw).rstrip(".")
            if value and (raw[:1] in "`\"'" or UNQUOTED_VALUE.fullmatch(value)):
                expected[command] = value[:120]
    commands = commands[:MAX_COMMANDS]
    return commands, {command: value for command, value in expected.items() if command in commands}


CODE_FENCE_ANY = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)


# --------------------------------------------------------------------------- #
# Input -> output examples
# --------------------------------------------------------------------------- #

_VALUE = r"(\"[^\"\n]{0,80}\"|'[^'\n]{0,80}'|\[[^\]\n]{0,80}\]|\{[^}\n]{0,80}\}|\([^)\n]{0,80}\)|[^\s,;]+)"
CALL_EXAMPLE = re.compile(
    r"([A-Za-z_][\w.]*\((?:[^()\n]|\([^()\n]*\)){0,80}\))\s*"
    r"(?:->|=>|→|==|=|returns?|should (?:return|give|be)|must (?:return|be)|gives?|"
    r"restituisce|ritorna|deve (?:restituire|dare|ritornare|essere)|renvoie|retourne|devuelve|retorna|liefert|gibt)\s*"
    + _VALUE)
INPUT_EXAMPLE = re.compile(
    r"\b(?:with|for|given|on) (?:the )?input\s+" + _VALUE + r"\s*,?\s*(?:it )?(?:should |must )?"
    r"(?:returns?|outputs?|gives?|produces?|prints?|return|output|give|produce|print)\s+" + _VALUE +
    r"|\bcon (?:l'|un )?input\s+" + _VALUE + r"\s*,?\s*(?:deve |dovrebbe )?"
    r"(?:restituisce|restituire|ritorna|ritornare|dà|dare|stampa|stampare|produce|produrre)\s+" + _VALUE +
    r"|\b(?:avec l'entrée|con la entrada|mit (?:der )?eingabe|com (?:a )?entrada)\s+" + _VALUE + r"\s*,?\s*"
    r"(?:\w+\s+)?(?:renvoie|retourne|devuelve|retorna|liefert|gibt|imprime|affiche)\s+" + _VALUE,
    re.IGNORECASE)


def examples_of(text: str) -> list[dict]:
    """[{input, output}] stated in the request: calls with their result, "with input X returns Y"."""
    prose = CODE_FENCE_ANY.sub(" ", text or "").replace("`", "")
    found: list[dict] = []
    for match in CALL_EXAMPLE.finditer(prose):
        if re.search(r"\b(?:def|function|func|fn)\s+$", prose[max(0, match.start() - 10):match.start()]):
            continue                                 # a signature ("def f(x) -> int"), not an example
        output = match.group(2).rstrip(".")
        if output and output.lower() not in ("a", "an", "the", "un", "una", "il", "la"):
            found.append({"input": match.group(1), "output": output})
    for match in INPUT_EXAMPLE.finditer(prose):
        groups = [g for g in match.groups() if g]
        if len(groups) >= 2:
            found.append({"input": groups[0], "output": groups[1].rstrip(".")})
    unique: list[dict] = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return unique[:MAX_EXAMPLES]


# --------------------------------------------------------------------------- #
# Constraints
# --------------------------------------------------------------------------- #

CONSTRAINT_MARKERS = re.compile(
    r"\b(?:don'?t|do not|never|must not|mustn'?t|should not|without|avoid|only|keep|preserve|no more than|at most|"
    r"non|senza|mai|evita|solo|soltanto|mantieni|conserva|al massimo|"
    r"ne|sans|jamais|seulement|garde|sin|nunca|solo|mantén|nicht|ohne|nie|nur|behalte|não|sem|nunca|apenas|mantenha)\b",
    re.IGNORECASE)
CONSTRAINT_CHARS = 160


def constraints_of(text: str) -> list[str]:
    """Constraint sentences: a requirement kind (scope, protected files, API, tests) or a limiting word."""
    result = []
    for sentence in split_sentences(text):
        if classify(sentence) != GENERIC or CONSTRAINT_MARKERS.search(sentence):
            short = sentence if len(sentence) <= CONSTRAINT_CHARS else sentence[:CONSTRAINT_CHARS - 3].rstrip() + "..."
            if short not in result:
                result.append(short)
    return result[:MAX_CONSTRAINTS]


# --------------------------------------------------------------------------- #
# Follow-up of the previous task
# --------------------------------------------------------------------------- #

FOLLOW_UP = re.compile(
    r"^\s*(?:ok[,.!]?\s*|okay[,.!]?\s*|bene[,.!]?\s*|perfetto[,.!]?\s*|great[,.!]?\s*|thanks[,.!]?\s*|grazie[,.!]?\s*)?"
    r"(?:(?:now|and|also|then|ora|adesso|e|poi|anche|maintenant|et|ahora|y|jetzt|und|agora)\s+)*"
    r"(?:do (?:it|the same|that|this) (?:also |too )?(?:for|on|with|in)\b|do the same\b|same (?:thing )?(?:for|with|on)\b"
    r"|the same for\b|and for\b|also for\b|(?:for|on) \S+ too\b|now do\b|now (?:apply|run|add|make)\b|go ahead\b"
    r"|fallo anche\b|fai lo stesso\b|lo stesso (?:per|con|su)\b|stessa cosa (?:per|con|su)\b|idem (?:per|con)\b"
    r"|anche (?:per|con|su|a|in|nel|nella|nei|alla|al)\b|e (?:per|con) \S+\b|pure per\b|ora fa(?:i|llo)\b|adesso fa(?:i|llo)\b"
    r"|procedi\b|vai avanti\b|continua\b|ora applica\b"
    r"|fais (?:pareil|de même|la même chose)\b|pareil pour\b|aussi pour\b|haz lo mismo\b|lo mismo (?:para|con)\b"
    r"|también (?:para|con)\b|mach das (?:auch|gleiche)\b|dasselbe für\b|auch für\b|faça o mesmo\b|o mesmo para\b"
    r"|também (?:para|com)\b)",
    re.IGNORECASE)


def is_follow_up(text: str) -> bool:
    """A short follow-up of the task in progress (inherits its goal and constraints); a new request starts fresh."""
    prose = prose_of(text).strip()
    words = len(prose.split())
    if not prose or words > FOLLOW_UP_MAX_WORDS:
        return False
    if FOLLOW_UP.match(prose):
        return True
    return words <= 6 and bool(FOLLOW_UP_PATTERN.match(prose))


# --------------------------------------------------------------------------- #
# Links of the request, and links that must be verified
# --------------------------------------------------------------------------- #

MAX_URLS = 3
URL = re.compile(r"(?:\bhttps?://|(?<![\w./@-])www\.)[^\s<>\"'`]+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?'\"»]}>*_"


def _trim_url(url: str) -> str:
    """Trailing punctuation of the sentence is not part of the link; a ")" only when it closes nothing in it."""
    while url:
        if url[-1] in _URL_TRAILING:
            url = url[:-1]
        elif url[-1] == ")" and url.count(")") > url.count("("):
            url = url[:-1]
        else:
            break
    return url


def urls_of(text: str) -> list[str]:
    """
    The links written in the request, in order, without duplicates, at most MAX_URLS. A bare "www.example.com" gets
    "https://" (the URL the reading tools accept); the URL is kept whole (long query strings are cut only for display).
    """
    found: list[str] = []
    for match in URL.finditer(text or ""):
        url = _trim_url(match.group(0))
        if url.lower().startswith("www."):
            url = "https://" + url
        if len(url) <= len("https://") + 3 or "." not in url.split("://", 1)[1]:
            continue
        if url not in found:
            found.append(url)
        if len(found) >= MAX_URLS:
            break
    return found


# What must work: a link, a stream, a site (multilingual user-facing data, matched lower-cased). Coding turns need an
# explicit link / URL / stream ("make sure the website builds", "the download function works" are coding requests)
_STRICT_OBJECT = r"\b(?:links?|url|urls|stream|streams|streaming|lien|liens|enlace|enlaces)\b"
_LINK_OBJECT = (r"\b(?:links?|url|urls|stream|streams|streaming|diretta|dirette|live|sito|siti|sites?|website|websites|"
                r"web ?site|web ?page|pagina web|pagine web|canale|channel|lien|liens|enlace|enlaces|"
                r"downloads?|scaricar\w*|scaricamento|téléchargement|descarga)\b")
_VERIFY = (r"\b(?:assicurat\w*|assicura\w*|accertat\w*|accerta\w*|verifica\w*|controlla(?:\w*)? (?:che|se)|"
           r"(?:che|chi) funzion\w*|funzionant\w*|funzionino|funzioni davvero|sia(?:no)? (?:attiv\w*|raggiungibil\w*)|"
           r"make sure|ensure|verify|verified|check (?:that|whether|if)|(?:that|which) (?:actually |really |still )?works?|"
           r"working (?:links?|urls?|streams?|downloads?|sites?)|(?:that|which) (?:are|is) (?:up|online|reachable|live)|"
           r"assure-toi|vérifie|qui (?:marche|fonctionne)|asegúrate|que funcione|stell sicher|funktioniert)\b")
STRICT_OBJECT = re.compile(_STRICT_OBJECT, re.IGNORECASE)
LINK_OBJECT = re.compile(_LINK_OBJECT, re.IGNORECASE)
VERIFY_DEMAND = re.compile(_VERIFY, re.IGNORECASE)


def wants_verified_links(text: str, coding: bool = False) -> bool:
    """The user asks for links / streams / downloads that work and wants them checked ("e te ne devi assicurare")."""
    prose = prose_of(text or "")
    if not VERIFY_DEMAND.search(prose):
        return False
    return bool((STRICT_OBJECT if coding else LINK_OBJECT).search(prose))
