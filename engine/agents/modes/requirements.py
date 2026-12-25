"""
Requirements checklist of a coding turn.

At the start of a non-trivial coding turn (same threshold as the initial analysis: agent_loop.analysis_worthwhile)
the user's request (and the approved plan, when the turn carries one out) becomes a numbered list of concrete,
checkable requirements: every sentence or constraint of the request ("don't touch anything else", "keep the API",
"comments in English"...).
  - short single-line requests: a deterministic split into sentences and list items (no model call); a wrapped line
    (no sentence end, the next line starting in lower case) continues the line above, and a list item is ONE
    requirement, never split further;
  - longer ones, and (agent.requirements_model_extraction) every multi-line or bulleted request: one cheap side
    question to the resident model (same prompt prefix as the steps of the turn, so the backend reuses its cache, no
    model swap), merged with the deterministic constraints and the list items the model dropped. The deterministic
    split is the fallback when the side question fails or lists nothing.
    With agent.intent_contract the same question may also answer GOAL / UNKNOWN / ASSUME / DONE WHEN lines, the
    model part of the Intent Contract (engine/agents/intent): still one call.
The list goes into the note of the turn (the model works against it), into the live "Requirements" panel and
into the verification card.

Kinds (classify): scope, protected, keep_api, keep_type ("the amounts must stay Decimal": the type is the detail),
only_when ("only when the divisor is zero": a conditional behaviour), tests_pass, add_tests, generic. At the end of the
turn every requirement is checked against evidence (requirements_check.py, re-exported here: deterministic checks
for scope / protected / keep_api / keep_type / tests_pass / add_tests, one batched model judgement for the rest).
Unmet requirements go back to the agent inside the shared fix-round budget (engine/agents/review/coordinator.py);
the ones still unmet are reported in the verification card and in the correction block under the answer.

The patterns below are multilingual user-facing data (what users write): add the equivalents of other languages
to the same pattern. Matching is done on lower-cased text.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.agents.prompts.prompt_overrides import prompt_text
from engine.core.i18n import localization_fields, msg

logger = logging.getLogger(__name__)

PENDING, MET, UNMET, UNCHECKED = "pending", "met", "unmet", "unchecked"
SCOPE, PROTECTED, KEEP_API, TESTS_PASS, ADD_TESTS, GENERIC = (
    "scope", "protected", "keep_api", "tests_pass", "add_tests", "generic")
KEEP_TYPE, ONLY_WHEN = "keep_type", "only_when"

MAX_REQUIREMENTS = 12
MAX_TEXT_CHARS = 400
# Single-line requests up to this many words (without code blocks) are split deterministically, longer ones by the
# model; with agent.requirements_model_extraction a multi-line or bulleted request goes to the model whatever its length
SHORT_REQUEST_WORDS = 60
EXTRACTION_ANSWER_TOKENS = 400
BULLET_COVERED_SHARE = 0.5          # a request bullet whose words the model's list covers less than this is added back

NOTE_TITLE = ("## Requirements of this request (meet every one, constraints included: your work is checked against "
              "each one before the final answer)")

EXTRACTION_REQUEST = (
    "[Requirements] Before starting, list the concrete, checkable requirements of the user's request{plan}: one per "
    "line, numbered (1., 2., ...), in the user's own words. Include EVERY constraint, also the negative ones (what "
    "must not change, files not to touch, API to keep, language, style, tests). At most {max} lines. "
    "Only the list: no tools, no comments.\n\nRequest:\n{request}"
)
CONTRACT_TAIL = "Only these lines: no tools, no comments."
# agent.intent_contract: the same single side question also asks for the optional contract lines (engine/agents/intent)
EXTRACTION_REQUEST_CONTRACT = (
    "[Requirements] Before starting, list the concrete, checkable requirements of the user's request{plan}: one per "
    "line, numbered (1., 2., ...), in the user's own words. Include EVERY constraint, also the negative ones (what "
    "must not change, files not to touch, API to keep, language, style, tests). At most {max} lines. "
    "After the list you MAY add these lines (omit any that has nothing to say):\n"
    "GOAL: <the goal in one sentence>\n"
    "UNKNOWN: <a fact that is neither in the request nor in the project and would change the result> (at most 3)\n"
    "ASSUME: <an assumption you will make instead of asking> (at most 4)\n"
    "DONE WHEN: <a checkable success criterion> (at most 5)\n"
    + CONTRACT_TAIL + "\n\nRequest:\n{request}"
)
CODE_FENCE = re.compile(r"```.*?(```|\Z)", re.DOTALL)
LIST_MARKER = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
# Not after a lone "." ("cmake -S . -B build") nor after an abbreviation ("e.g. "line 2: ..."")
SENTENCE_SPLIT = re.compile(r"(?<=\S[.!?;])(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bes\.)(?<!\bvs\.)\s+(?=\S)|\n+", re.IGNORECASE)
# One unit for the split: code, a quotation, a parenthesis ("The cat. the CAT", `a; b`, ("km" or "m"; else an error))
UNIT = re.compile(r"`[^`]{1,300}`|\"[^\"]{1,300}\"|“[^”]{1,300}”|«[^»]{1,300}»|\((?:[^()]|\([^()]*\)){1,400}\)")
# A wrapped line is the same sentence as the next one (see _wrapped): split there, "exports dates as" and "DD/MM/YYYY"
# became two fragments and the second, one word, was dropped: the fact that decides the task (bench 2026-12-25)
LINE_END = re.compile(r"(?:[.!?;:]|[.!?]['\"”»)\]*_`]+)$")
ABBREVIATION_END = re.compile(r"\b(?:e\.g|i\.e|es|vs)\.$", re.IGNORECASE)
WRAP_COLUMNS = 60                    # a line this long, with no sentence end, was wrapped by an editor or a mail
# "do X, and don't touch anything else": the constraint becomes a requirement of its own
CLAUSE_SPLIT = re.compile(r",?\s+(?:and|but|e|ma|et|mais|y|pero|und|aber)\s+(?=(?:don'?t|do not|never|keep|leave|without|"
                          r"non|senza|lascia|mantieni|ne|no|nicht)\b)", re.IGNORECASE)
# Optional contract lines after the numbered list ("GOAL: ...", "- **UNKNOWN:** ...")
CONTRACT_LINE = re.compile(r"^\s*(?:[-*•]\s*)?\**\s*(GOAL|UNKNOWNS?|ASSUME|ASSUMPTIONS?|DONE WHEN|SUCCESS|READING)\s*\**\s*:\s*\**\s*(.*?)\s*$",
                           re.IGNORECASE)
CONTRACT_KEYS = {"goal": "goal", "unknown": "unknowns", "unknowns": "unknowns", "assume": "assumptions",
                 "assumption": "assumptions", "assumptions": "assumptions", "done when": "success_criteria",
                 "success": "success_criteria", "reading": "reading"}
EMPTY_VALUE = re.compile(r"^(none|n/?a|nothing|nessun[oa]?|-+|\.+)\.?$", re.IGNORECASE)
NUMBERED_LINE = re.compile(r"^\s*(?:\d+\s*[.):-]|[-*•])\s*(.+?)\s*$")
FILE_MENTION = re.compile(
    r"(?<![\w/.-])((?:[\w.-]+/)*[\w-]+\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|json|ya?ml|toml|ini|cfg|md|rst|txt|html|css|scss|"
    r"go|rs|java|kt|c|h|cc|cpp|hpp|cs|rb|php|sh|sql|vue|svelte|swift|m|r|lua|dart|scala|ex|exs|erl))\b")
FOLDER_MENTION = re.compile(r"(?<![\w/.:-])((?:[\w.-]+/)+)(?![\w/-]|\.\w)")
# After these words a prohibition names what it ALLOWS ("nothing outside src/", "no file except a.py")
EXCEPTION = re.compile(r"\b(outside|except|excluding|other than|besides|apart from|beyond|fuori|al di fuori|tranne|"
                       r"eccetto|salvo|oltre|esclus\w+|en dehors|hors|sauf|excepto|fuera|außerhalb|außer)\b", re.IGNORECASE)
# "any other file in tests/": the folder holds something the request does allow
OTHERS = re.compile(r"\b(others?|else|altr[oaie]|autres?|otr[oa]s?|ander\w+)\b", re.IGNORECASE)
# Sentences that carry no requirement (greetings, thanks)
FILLER = re.compile(r"^(hi|hello|hey|thanks?( you)?|thank you|please|ciao|grazie( mille)?|salve|buongiorno|ok(ay)?|"
                    r"merci|gracias|danke)[\s!.,]*$", re.IGNORECASE)

SCOPE_PATTERN = re.compile(
    r"\b(don'?t|do not|never)\s+(touch|change|modify|edit)\s+(anything|any other|other)\b"
    r"|\bnothing else\b|\bleave (everything|the rest|all the rest)( else)?\b"
    r"|\b(keep|leave)\b[^.]{0,20}\b(everything|anything|all) else\b"
    r"|\b(the rest|everything else)\b[^.]{0,20}\b(unchanged|untouched|as it is|as is|alone)\b"
    r"|\bonly (change|modify|touch|edit)\b|\b(change|modify|touch|edit) only\b"
    r"|\bnon (toccare|modificare|cambiare) (nient'?altro|nulla d'?altro|altro|nessun altro|gli altri|il resto)\b"
    r"|\b(modifica|tocca|cambia) solo\b|\bsolo (il file|questo file|quel file)\b|\blascia (stare )?(il resto|tutto il resto)\b"
    r"|\bne (touche|modifie) (rien d'autre|pas le reste)\b|\bno (toques|modifiques|cambies) nada m[aá]s\b"
    r"|\bnichts anderes (ändern|anfassen)\b",
    re.IGNORECASE)
PROTECTED_VERB = re.compile(
    r"\b(don'?t|do not|never|without)\s+(touch|touching|change|changing|modify|modifying|edit|editing)\b"
    r"|\b(leave|keep)\b[^.]{0,40}\b(untouched|unchanged|as it is|as is)\b"
    r"|\bnon (toccare|modificare|cambiare)\b|\bsenza (toccare|modificare|cambiare)\b|\blascia\b[^.]{0,40}\b(com'?è|invariat\w)"
    r"|\bne (touche|modifie) pas\b|\bno (toques|modifiques)\b|\bnicht (ändern|anfassen)\b",
    re.IGNORECASE)
KEEP_API_PATTERN = re.compile(
    r"\bkeep\b[^.]{0,30}\b(api|interface|signatures?)\b"
    r"|\b(don'?t|do not|without|never)\s+(chang|break|alter)\w*\b[^.]{0,30}\b(api|interface|signatures?)\b"
    r"|\bbackwards?[- ]compatib\w*|\b(public|same)\s+(api|interface|signatures?)\b"
    r"|\b(mantieni|mantenere|conserva)\b[^.]{0,30}\b(api|interfaccia|firm[ae])\b"
    r"|\b(non|senza)\s+(cambiare|modificare|rompere)\b[^.]{0,30}\b(api|interfaccia|firm[ae])\b|\bretrocompatib\w*"
    r"|\b(garde|conserve)[rz]?\b[^.]{0,30}\b(api|interface|signature)\b|\b(mant[eé]n|conserva)\b[^.]{0,30}\b(api|interfaz)\b",
    re.IGNORECASE)
TESTS_PASS_PATTERN = re.compile(
    r"\btests?\b[^.]{0,40}\b(pass|passing|green|succeed)\b|\b(make sure|ensure|check)\b[^.]{0,30}\btests?\b"
    r"|\brun (the |all the )?tests?\b|\b(don'?t|do not|without) break(ing)?\b|\bno regressions?\b"
    r"|\bi test\b[^.]{0,30}\b(passino|passano|devono passare|verdi)\b|\b(esegui|lancia|fai girare) (i |tutti i )?test\b"
    r"|\b(non|senza) rompere\b|\bnessuna regressione\b"
    r"|\bles tests\b[^.]{0,30}\bpass\w*|\blas pruebas\b[^.]{0,30}\bpas\w*|\bdie tests\b[^.]{0,30}\bbesteh\w*",
    re.IGNORECASE)
ADD_TESTS_PATTERN = re.compile(
    r"\b(add|write|create|include|cover)\b[^.]{0,30}\b(unit\s+)?tests?\b|\bwith tests\b"
    r"|\b(aggiungi|scrivi|crea|aggiungere|scrivere|creare)\b[^.]{0,30}\btest\b|\bcon (i |dei )?test\b"
    r"|\b(ajoute|écris)\b[^.]{0,30}\btests?\b|\b(añade|escribe)\b[^.]{0,30}\bpruebas\b|\bschreib\w*\b[^.]{0,30}\btests\b",
    re.IGNORECASE)
# "the amounts must stay Decimal", "keep using Decimal", "gli importi devono restare Decimal": a type to preserve.
# The type is a well-known exact / numeric / collection type, or a CamelCase class name (case-sensitive: "Python" is not one)
TYPE_NAMES = (r"Decimal|Fraction|BigDecimal|BigInteger|BigInt|int(?:eger)?s?|floats?|doubles?|longs?|str(?:ing)?s?|bytes|"
              r"bool(?:ean)?s?|datetimes?|dates?|timedeltas?|UUIDs?|Paths?|lists?|dicts?|tuples?|sets?|frozensets?|"
              r"Enums?|dataclass(?:es)?|namedtuples?|TypedDicts?|arrays?|DataFrames?|Series|(?-i:[A-Z][a-z]+(?:[A-Z]\w+)+)")
KEEP_TYPE_PATTERN = re.compile(
    r"\b(?:(?:must|should|have to|need to|has to|devono|deve|dovrebbero|dovrebbe)\s+)?"
    r"(?:keep(?:s|ing)?(?: using| as| being)?|stays?|remains?|still (?:be|use)|continue to (?:be|use)|be kept(?: as)?|"
    r"restare|restino|resti|rimanere|rimangano|rimanga|mantenere|mantieni|mantenga|continuare a (?:essere|usare)|"
    r"rest(?:a|ano)|riman(?:e|gono))"
    r"\b[^.,;:]{0,24}?\b(?P<type>" + TYPE_NAMES + r")\b"                 # "keep the result a float": a short gap
    r"|\b(?:keep|preserve|mantieni|mantenere|conserva)\s+the\s+(?P<type2>" + TYPE_NAMES + r")\s+(?:type|tipo)\b"
    r"|\b(?:type|tipo)\s+(?P<type3>" + TYPE_NAMES + r")\s+(?:must|should|deve|devono)\s+(?:stay|remain|be kept|restare|rimanere)\b",
    re.IGNORECASE)
# "only when the divisor is zero", "solo se l'utente è loggato", "unless ...": a conditional behaviour
ONLY_WHEN_PATTERN = re.compile(
    r"\bonly\s+(?:when|if|for|in case|where|while)\b|\bunless\b|\bexcept\s+(?:when|if|for)\b|\bbut not\s+(?:when|if|for)\b"
    r"|\bsol(?:o|tanto)\s+(?:quando|se|per|nel caso|dove|mentre)\b|\ba meno che\b|\btranne\s+(?:quando|se|per)\b"
    r"|\bseulement\s+(?:quand|si|lorsque|pour)\b|\bsauf\s+(?:si|quand)\b|\bs[oó]lo\s+(?:cuando|si|para)\b|\ba menos que\b"
    r"|\bnur\s+(?:wenn|falls|für)\b|\bes sei denn\b",
    re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

@dataclass
class Requirement:
    id: int
    text: str
    kind: str = GENERIC
    files: list[str] = field(default_factory=list)       # files named in the requirement
    status: str = PENDING
    evidence: Any = ""                                   # msg() text (localizable) or a plain string (model judgement)
    method: str = ""                                     # diff | tests | model | "" (not checked)
    detail: str = ""                                     # keep_type: the type to preserve; only_when: the condition

    def to_dict(self) -> dict:
        evidence = {"text": str(self.evidence), **localization_fields(self.evidence)} if self.evidence else None
        return {"id": self.id, "text": self.text, "kind": self.kind, "status": self.status,
                "evidence": evidence, "method": self.method, **({"detail": self.detail} if self.detail else {})}


@dataclass
class RequirementSet:
    items: list[Requirement] = field(default_factory=list)
    source: str = "split"                                # split | model
    request_files: list[str] = field(default_factory=list)   # files named anywhere in the request (scope check)
    checked: bool = False
    # Files changed outside the goal of the Intent Contract (informational only, recomputed at every check)
    scope_notes: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.items)

    def unmet(self) -> list[Requirement]:
        return [item for item in self.items if item.status == UNMET]

    def note(self) -> str:
        """Section of the turn note: the numbered list the model works against."""
        if not self.items:
            return ""
        return NOTE_TITLE + "\n" + "\n".join(f"{item.id}. {item.text}" for item in self.items)

    def numbered(self) -> str:
        return "\n".join(f"{item.id}. {item.text}" for item in self.items)

    def rows(self) -> list[dict]:
        return [item.to_dict() for item in self.items]

    def to_state(self) -> dict:
        """Durable task state (agents/task_store.py): the checklist with its statuses."""
        return {"source": self.source, "request_files": list(self.request_files), "checked": self.checked,
                "items": [{"id": i.id, "text": i.text, "kind": i.kind, "files": list(i.files), "status": i.status,
                           "evidence": str(i.evidence) if i.evidence else "", "method": i.method, "detail": i.detail}
                          for i in self.items]}

    @classmethod
    def from_state(cls, state: dict) -> "RequirementSet":
        fields = set(Requirement.__dataclass_fields__)
        items = [Requirement(**{k: v for k, v in item.items() if k in fields})
                 for item in state.get("items") or [] if isinstance(item, dict) and item.get("text")]
        return cls(items, str(state.get("source") or "split"), list(state.get("request_files") or []),
                   bool(state.get("checked")))

    def card(self, card_id: str) -> dict:
        """Live panel under the turn (attachment of kind "requirements", same shape as the todo list)."""
        card = {"id": card_id, "kind": "requirements", "name": "requirements", "items": self.rows()}
        note = self.scope_note()
        if note:                                             # informational, never a requirement of its own
            card["notes"] = [{"text": str(note), **localization_fields(note)}]
        return card

    def scope_note(self) -> Any:
        """The non-blocking "changed outside the goal" note (msg() text), "" when there is nothing to say."""
        if not self.scope_notes:
            return ""
        return msg("Also changed, apparently unrelated to the goal (for information, not an error): {files}",
                   files=_names(self.scope_notes, 6))

    def note_lines(self) -> list[str]:
        """Informational lines of the final report (English, stored text); [] when there are none."""
        note = self.scope_note()
        return [str(note)] if note else []

    def fix_lines(self) -> list[str]:
        """Unmet requirements as lines of the fix note given back to the agent."""
        lines = []
        for item in self.unmet():
            why = f" ({item.evidence})" if item.evidence else ""
            lines.append(f"Requirement {item.id} not met: {item.text}{why}")
        return lines

    def correction_lines(self) -> list[str]:
        """Still unmet at the end: lines of the correction block under the answer (English, stored text)."""
        lines = []
        for item in self.unmet():
            why = f" - {item.evidence}" if item.evidence else ""
            lines.append(f"Requirement not met: \"{item.text}\"{why}.")
        return lines


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

def files_in(text: str) -> list[str]:
    return list(dict.fromkeys(match.group(1) for match in FILE_MENTION.finditer(text or "")))


def _names(files: list[str], limit: int = 4) -> str:
    shown = ", ".join(files[:limit])
    return shown + (f" (+{len(files) - limit})" if len(files) > limit else "")


def folders_in(text: str) -> list[str]:
    """Folders named with their closing slash ("under tests/", "in src/api/")."""
    return list(dict.fromkeys(match.group(1) for match in FOLDER_MENTION.finditer(text or "")))


def prohibited_part(clause: str) -> str:
    """The clause up to its exception: "no file in src/ except a.py" says nothing against a.py."""
    found = EXCEPTION.search(clause or "")
    return clause[:found.start()] if found else clause or ""


def forbidden_folders(clause: str) -> list[str]:
    """
    Folders nothing may change in: "anything under tests/", not "any other file in tests/", "outside src/" nor
    "src/ except src/a.py" (something in the folder is allowed).
    """
    part = prohibited_part(clause)
    allowed = files_in(clause[len(part):]) + folders_in(clause[len(part):])
    return [] if OTHERS.search(part) else [folder for folder in folders_in(part)
                                           if not any(path.startswith(folder) for path in allowed)]


def _after_prohibition(text: str) -> str:
    match = PROTECTED_VERB.search(text or "")
    return text[match.start():] if match else ""


def protected_files(text: str) -> list[str]:
    """Files and folders named AFTER the negative verb ("fix a.py without changing b.py" protects b.py only)."""
    rest = _after_prohibition(text)
    return files_in(prohibited_part(rest)) + forbidden_folders(rest)


def allows_only(text: str) -> bool:
    """A prohibition with an exception that names files or folders: only those may change."""
    rest = _after_prohibition(text)
    allowed = rest[len(prohibited_part(rest)):]
    return bool(files_in(allowed) or folders_in(allowed)) and not protected_files(text)


def classify(text: str) -> str:
    lowered = text.lower()
    if forbidden_folders(_after_prohibition(text)):  # "anything under tests/" limits that folder, not the whole change
        return PROTECTED
    if SCOPE_PATTERN.search(lowered) or allows_only(text):
        return SCOPE
    if KEEP_API_PATTERN.search(lowered):
        return KEEP_API
    if protected_files(text):
        return PROTECTED
    if ADD_TESTS_PATTERN.search(lowered):
        return ADD_TESTS
    if TESTS_PASS_PATTERN.search(lowered):
        return TESTS_PASS
    if type_to_keep(text):
        return KEEP_TYPE
    if ONLY_WHEN_PATTERN.search(lowered):
        return ONLY_WHEN
    return GENERIC


def type_to_keep(text: str) -> str:
    """The type a requirement says must be preserved ("the amounts must stay Decimal" -> "Decimal"); "" when none."""
    match = KEEP_TYPE_PATTERN.search(text or "")
    if not match:
        return ""
    return next(value for value in (match.group("type"), match.group("type2"), match.group("type3")) if value)


def detail_of(kind: str, text: str) -> str:
    """keep_type: the type; only_when: the conditional clause (from its marker on); otherwise ""."""
    if kind == KEEP_TYPE:
        return type_to_keep(text)
    if kind == ONLY_WHEN:
        match = ONLY_WHEN_PATTERN.search(text)
        return " ".join(text[match.start():].split())[:MAX_TEXT_CHARS] if match else ""
    return ""


def _clean(text: str) -> str:
    text = LIST_MARKER.sub("", text).strip().strip("*_ ").strip()
    return re.sub(r"\s+", " ", text)[:MAX_TEXT_CHARS]


def prose_of(request: str) -> str:
    """The request without code blocks (code is context, not a list of requirements)."""
    return CODE_FENCE.sub(" ", request or "")


def _wrapped(line: str, following: str) -> bool:
    """
    `following` goes on with the sentence of `line`: it starts in lower case, or `line` stops where no sentence can (a
    comma, an open parenthesis) or is as long as a wrapped line. Two short lines, the second with a capital or a digit
    first, are two requests, as typed. A blank line, a list item and a heading always start something new.
    """
    line, following = line.rstrip(), following.strip()
    if not line.strip() or not following or LIST_MARKER.match(following) or following.startswith("#"):
        return False
    if line.lstrip().startswith("#"):
        return False
    if line.count("(") > line.count(")") or ABBREVIATION_END.search(line):
        return True
    if LINE_END.search(line):
        return False
    return following[0].islower() or line.endswith(",") or len(line) >= WRAP_COLUMNS


def unwrapped(text: str) -> list[str]:
    """The lines of the text, every wrapped line joined to the one it goes on from."""
    lines: list[str] = []
    last = ""                                             # the last physical line: its length tells a wrapped one
    for line in text.splitlines():
        if lines and _wrapped(last, line):
            lines[-1] = f"{lines[-1].rstrip()} {line.strip()}"
        else:
            lines.append(line)
        last = line
    return lines


def _sentences(text: str) -> list[str]:
    """The sentences of a block of prose; a unit (UNIT) is never cut."""
    units = [match.span() for match in UNIT.finditer(text)]
    pieces, start = [], 0
    for match in SENTENCE_SPLIT.finditer(text):
        if not any(first < match.start() < end for first, end in units):
            pieces.append(text[start:match.start()])
            start = match.end()
    return [*pieces, text[start:]]


def blocks_of(request: str) -> list[tuple[str, bool]]:
    """
    The prose of the request as (text, is_list_item) blocks: wrapped lines joined (unwrapped), every list item its
    own block, the lines between items gathered into one prose block.
    """
    blocks: list[tuple[str, bool]] = []
    prose: list[str] = []
    for line in unwrapped(prose_of(request)):
        if LIST_MARKER.match(line):
            if prose:
                blocks.append(("\n".join(prose), False))
                prose = []
            blocks.append((line, True))
        elif line.strip():
            prose.append(line)
    if prose:
        blocks.append(("\n".join(prose), False))
    return blocks


def bullets_of(request: str) -> list[str]:
    """The list items of the request, cleaned: each one is a requirement of its own."""
    return [_clean(text) for text, item in blocks_of(request) if item and len(_clean(text).split()) >= 2]


def split_sentences(request: str) -> list[str]:
    """
    Deterministic split: list items (one requirement each, never split) and the sentences / constraint clauses of the
    prose, fillers and fragments dropped.
    """
    result: list[str] = []
    pieces: list[str] = []
    for text, item in blocks_of(request):
        pieces += [text] if item else [clause for sentence in _sentences(text)
                                       for clause in CLAUSE_SPLIT.split(sentence)]
    for piece in pieces:
        text = _clean(piece)
        if len(text.split()) < 2 or FILLER.match(text) or text.endswith(":") and len(text.split()) < 4:
            continue
        if text not in result:
            result.append(text)
    return result


def _build(texts: list[str], source: str, request: str) -> RequirementSet:
    items = []
    for index, text in enumerate(texts[:MAX_REQUIREMENTS], 1):
        kind = classify(text)
        items.append(Requirement(index, text, kind, protected_files(text) if kind == PROTECTED else files_in(text),
                                 detail=detail_of(kind, text)))
    return RequirementSet(items, source, files_in(prose_of(request)))


def deterministic_requirements(request: str) -> RequirementSet:
    return _build(split_sentences(request), "split", request)


def parse_model_list(answer: str) -> list[str]:
    result = []
    for line in (answer or "").splitlines():
        match = NUMBERED_LINE.match(line)
        if match:
            text = _clean(match.group(1))
            if len(text.split()) >= 2 and text not in result:
                result.append(text)
    return result


def split_contract_lines(answer: str) -> tuple[str, dict]:
    """
    The model's answer without the optional contract lines, and those lines as fields
    ({"goal": str, "unknowns": [...], "assumptions": [...], "success_criteria": [...]}). Malformed lines are ignored;
    an answer with only the numbered list gives ({}).
    """
    kept, fields = [], {}
    for line in (answer or "").splitlines():
        match = CONTRACT_LINE.match(line)
        if not match:
            kept.append(line)
            continue
        key, value = CONTRACT_KEYS[" ".join(match.group(1).lower().split())], match.group(2).strip().strip("*").strip()
        if not value or EMPTY_VALUE.match(value):
            continue
        if key == "goal":
            fields.setdefault("goal", value[:MAX_TEXT_CHARS])
        else:
            fields.setdefault(key, []).append(value[:MAX_TEXT_CHARS])
    return "\n".join(kept), fields


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"\w+", text.lower()) if len(word) > 2}


def _covered(bullet: str, model_items: list[str]) -> bool:
    """A request bullet is covered when one model item shares most of its words."""
    words = _words(bullet)
    if not words:
        return True
    return any(len(words & _words(item)) / len(words) >= BULLET_COVERED_SHARE for item in model_items)


def merge_constraints(model_items: list[str], request: str) -> list[str]:
    """
    Models tend to drop negative constraints and to merge list items: the deterministic constraints whose kind the
    model list lacks are added, then every bullet of the request no model item covers (every bullet is a requirement).
    """
    kinds = {classify(text) for text in model_items}
    merged = model_items + [text for text in split_sentences(request)
                            if classify(text) not in (GENERIC,) and classify(text) not in kinds]
    return merged + [bullet for bullet in bullets_of(request) if bullet not in merged and not _covered(bullet, merged)]


def is_short(request: str) -> bool:
    return len(prose_of(request).split()) <= SHORT_REQUEST_WORDS


def is_structured(request: str) -> bool:
    """More than one line of prose, or a list item: the kind of request the line split turns into fragments."""
    blocks = blocks_of(request)
    return any(item for _, item in blocks) or sum(len(text.splitlines()) for text, _ in blocks) > 1


def wants_model_extraction(request: str, model_lines: bool) -> bool:
    """
    Whether the resident model lists the requirements: always for long requests; with model_lines
    (agent.requirements_model_extraction) also for every multi-line or bulleted one.
    """
    return not is_short(request) or (model_lines and is_structured(request))


Ask = Callable[..., Awaitable[str]]


async def extract_requirements(request: str, ask: Ask | None = None, plan: bool = False,
                               contract_fields: dict | None = None, model_lines: bool = False,
                               readings: bool = False, structure: bool = False, rule: bool = False) -> RequirementSet:
    """
    Short single-line request (or no model): deterministic split. Otherwise one side question to the resident model;
    its list is merged with the deterministic constraints and the dropped bullets. Any failure falls back to the
    deterministic split. model_lines: multi-line / bulleted requests go to the model too (agent.requirements_model_extraction).
    contract_fields (agent.intent_contract on): a dict filled with the optional contract lines of the same answer
    (the question then asks for them too); None keeps the question exactly as it always was. readings
    (agent.readings, with contract_fields): the question may also give one READING line (engine/agents/intent/readings.py).
    structure (reasoning.problem_structure on a hard turn, with contract_fields): one STRUCTURE line too, its value in
    contract_fields["structure"] (None when the answer has none; engine/agents/reasoning/representation.py). rule
    (reasoning.rule_induction, with structure, when the request gives examples): one RULE line too, the model's
    candidate programs in contract_fields["rule"] (engine/agents/reasoning/rules.py).
    """
    if ask is None or not wants_model_extraction(request, model_lines):
        return deterministic_requirements(request)
    # prompt_text: the built-in text, except on a staging engine of scripts/evolve/evolve_comprehension.py
    template = (prompt_text("extraction", EXTRACTION_REQUEST) if contract_fields is None
                else prompt_text("extraction_contract", EXTRACTION_REQUEST_CONTRACT))
    if readings and contract_fields is not None:
        from engine.agents.intent.readings import REQUEST_LINE
        template = template.replace(CONTRACT_TAIL, REQUEST_LINE + CONTRACT_TAIL, 1)
    structure = bool(structure and contract_fields is not None)
    if structure:
        from engine.agents.reasoning import representation
        template = template.replace(CONTRACT_TAIL, representation.REQUEST_LINE.replace("{", "{{").replace("}", "}}")
                                    + CONTRACT_TAIL, 1)
    rule = bool(rule and structure)
    if rule:
        from engine.agents.reasoning import rules
        template = template.replace(CONTRACT_TAIL, rules.REQUEST_LINE.replace("{", "{{").replace("}", "}}")
                                    + CONTRACT_TAIL, 1)
    prompt = template.format(plan=" and of the plan being carried out" if plan else "",
                             max=MAX_REQUIREMENTS, request=prose_of(request).strip()[:4000])
    try:
        answer = await ask(prompt, EXTRACTION_ANSWER_TOKENS + (representation.STRUCTURE_ANSWER_TOKENS if structure else 0)
                           + (rules.RULE_ANSWER_TOKENS if rule else 0))
    except Exception as exc:                                # a help, not a requirement of the turn
        logger.warning("Requirements extraction by the model failed: %s", exc)
        answer = ""
    if structure:
        answer, contract_fields["structure"] = representation.split_line(answer)
    if rule:
        answer, contract_fields["rule"] = rules.split_line(answer)
    if contract_fields is not None:
        answer, fields = split_contract_lines(answer)
        contract_fields.update(fields)
    items = parse_model_list(answer)
    if not items:
        return deterministic_requirements(request)
    return _build(merge_constraints(items, request), "model", request)


# The checking half (TurnFacts, check_requirements, changed_files_of...) lives in requirements_check.py and keeps this
# module as its public import path; a lazy attribute lookup avoids importing it (and its import of this module) early
_CHECK_MODULE = "engine.agents.modes.requirements_check"


def __getattr__(name: str):
    if name.startswith("__"):
        raise AttributeError(name)
    import importlib
    try:
        return getattr(importlib.import_module(_CHECK_MODULE), name)
    except AttributeError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None

