"""
What a request says word by word, for its deterministic checks (request_checks.py): the names it renames, the files it
deletes, the tests it names as failing. A wrong reading sends the model after a change nobody asked for, so an
unclear sentence says nothing (audit 2026-12-25: "Remove app.py's global state" was read as "delete app.py", the example
"first_name diventa firstName" as a rename, "test_slug.py fails" as a test called test_slug that never runs).

  rename_pairs(text)    (old, new) of the renames and moves asked for: "rename X to Y"; "X -> Y" and "X diventa Y" only
                        with a rename verb before them, or when they are the whole request
  deleted_paths(text)   the files to delete: only when the path (or a list of paths) is the whole object of the verb
  named_tests(text)     the tests named as failing: ids, test functions, test files ("test_slug.py", satisfied by a run
                        of that file); never the test file a request asks to write

A verb counts when it is asked: at the start of a sentence or clause, after a conjunction or a polite form; not when it
is quoted, negated or what a function to write does ("add a button to delete cache.db").
Multilingual user-input data (English and Italian first): keep the languages when editing.
"""

from __future__ import annotations

import re

from engine.coding.turn.request_text import prose

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

_FILLER = (r"(?:(?:the|a|an|la|il|lo|le|gli|i|class|classe|function|funzione|method|metodo|module|modulo|file|"
           r"variable|variabile|field|campo|folder|cartella|directory|package|pacchetto|attribute|attributo|type|"
           r"tipo|name|nome)\s+|l')")
_NAME = r"`?([A-Za-z_][\w./-]*\w)`?"
RENAME_PATTERN = re.compile(rf"\b(?:rename|renaming|rinomina(?:re)?|move|moving|sposta(?:re)?)\s+{_FILLER}{{0,3}}"
                            rf"{_NAME}\s+(?:to|into|as|in|a|->|→)\s+{_FILLER}{{0,3}}{_NAME}", re.I)
BECOMES = re.compile(rf"(?<![\w./-]){_NAME}\s+(?:diventa|becomes|->|→)\s+{_NAME}")
RENAME_WORD = re.compile(r"\b(?:renam\w*|rinomin\w*|mov(?:e|ing)|spost\w*|new names?|nuov[oi] nom[ei]|"
                         r"(?:change|cambia\w*) (?:the |il |i )?(?:names?|nom[ei])|renomm\w*|renombr\w*|umbenenn\w*)\b", re.I)
# The pair shows what the code does with a value, not a name of the project
EXAMPLE_WORD = re.compile(r"\b(?:examples?|e\.g|for instance|such as|esempi\w*|es\.|converts?|conver\w*|transforms?|"
                          r"trasform\w*|returns?|restitui\w*|ritorna|inputs?|outputs?|strings?|stringh?[ae]|keys?|chiav[ei]|"
                          r"add|write|create|implement|aggiung\w*|scriv\w*|crea\w*|implementa\w*)\b", re.I)
PLAIN_WORDS = frozenset("""the a an la il lo le gli i l class classe function funzione method metodo module modulo file
    variable variabile field campo type tipo name nome package pacchetto and e ed also anche too everywhere ovunque in
    all tutto tutta whole project progetto codebase code codice nel nella across throughout tests test docs readme
    please per favore""".split())
WORDS = re.compile(r"[^\W\d_]+")
LISTED = re.compile(r"\s*(?:[-*•]|\d{1,3}[.)])\s")
SENTENCE_END = re.compile(r"(?<=[.?!])(?=\s)")

_PATH = r"`?((?:[\w.-]+/)*[\w-]+\.\w{1,5})`?(?![\w/`])"
DELETE_PATTERN = re.compile(
    r"\b(?:delete|deleting|remove|removing|drop|elimina(?:re)?|cancella(?:re)?|rimuovi|rimuovere|supprime[rz]?|"
    r"borra(?:r)?|lösche?n?)\s+(?:(?:the|old|unused|obsolete|il|lo|la|vecchio|file|module|modulo|script|fichier|archivo|"
    rf"datei)\s+){{0,3}}{_PATH}", re.I)
NEXT_PATH = re.compile(rf"\s*(?:,|,?\s(?:and|e|ed|et|y|und)\s)\s*(?:(?:the|il|lo|file)\s+){{0,2}}{_PATH}", re.I)
# What may follow the path when it is the whole object: the end of the clause, a conjunction, an adverb, a reason, or
# "from the project"; never a noun ("utils.py imports"), a possessive or a place in the code ("from the list")
OBJECT_END = re.compile(
    r"(?:\s+(?:file|module|modulo|script))?(?:\s*(?:$|\n|[.!?;](?=\s|$|\))|[,()]|[-–—]\s)|"
    r"\s+(?:and|then|but|so|since|because|which|before|once|now|too|also|as well|instead|entirely|completely|altogether|"
    r"permanently|e|ed|poi|quindi|ma|perch[eé]|poich[eé]|siccome|che|prima|una volta|ora|adesso|anche|pure|invece|"
    r"completamente|definitivamente|del tutto|et|puis|y|luego|und|dann|after(?!\s+(?:each|every|\d))|dopo(?!\s+(?:ogni|\d))|"
    r"from (?:the |this |our )?(?:repo|repository|project|codebase|source tree|disk)|"
    r"da(?:l|lla) (?:repo|repository|progetto|disco))\b)", re.I)
NEW_SUBJECT = re.compile(r"\s+(?:must|should|has|have|is|are|will|can|needs?|deve|devono|ha|hanno|è|sono|va|vanno)\b", re.I)

# The verb is asked: what stands right before it
ASKED = re.compile(
    r"(?:^|[.!?;:,(\n]\s*|(?:^|\n)\s*(?:[-*•]|\d{1,3}[.)])\s+|\b(?:and|then|also|now|please|so|finally|just|simply|"
    r"by|e|ed|poi|quindi|infine|anche|ora|adesso|per favore|can you|could you|would you|will you|you can|you should|"
    r"you must|we should|we must|let'?s|(?:want|need|like|have|remember|sure|try|is|are)(?: you)? to|puoi|potresti|"
    r"devi|dovresti|bisogna|occorre|si pu[oò]|vorrei|voglio|et|puis|y|luego|und|dann)\s+)$", re.I)
# ... or a place first: "Nel pacchetto crm rinomina ...", "In crm/ delete ..."
PLACE_FIRST = re.compile(r"(?:^|[.!?;:,\n]\s*)(?:in|inside|under|within|nel|nella|nello|nei|nelle|dentro|sotto)\s+"
                         r"(?![^,;:!?\n]*\b(?:how|why|to|that|come|perch[eé]|che|per|a|and|e)\s)[^,;:!?\n]{1,50}\s$", re.I)
NEGATED_BEFORE = re.compile(r"\b(?:not|never|don'?t|without|non|mai|senza|ne|pas|nicht|ohne|no)\s+(?:\w+\s+){0,2}$",
                            re.I)
BEFORE_CHARS = 80
SPOKEN = re.compile(r"\"[^\"\n]{1,300}\"|“[^”\n]{1,300}”|«[^»\n]{1,300}»")

# A request saying a test fails (the named test must pass at the end)
FAILING_WORDS = re.compile(r"\b(?:fail\w*|broken|red|errors?|fallisc\w*|fallit\w*|non passa|rott[oa]|rosso|"
                           r"échoue\w*|falla\w*|schlägt\b[^.]{0,20}\bfehl)\b", re.I)
FAILS = re.compile(r"\b(?:fail(?:s|ing|ed|ures?)?|broken|breaks|is red|are red|fallisc\w*|fallit[oaie]|fallendo|non passa\w*|"
                   r"(?:è|sono) (?:ross[oi]|rott[oi])|doesn'?t pass|don'?t pass|not pass(?:ing)?)\b", re.I)
_TEST_FILE = r"(?:[\w.-]+/)*(?:test_[\w-]+\.py|[\w-]+_test\.py|[\w-]+\.(?:test|spec)\.(?:[cm]?[jt]sx?))"
TEST_ID = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|js|ts|mjs|cjs|jsx|tsx)::[\w.\[\]-]+(?:::[\w.\[\]-]+)*)")
TEST_FILE = re.compile(rf"(?<![\w/.-])({_TEST_FILE})(?![\w:/-])")
TEST_NAME = re.compile(r"(?<![\w/.:-])(test_\w+)\b(?!\.\w|/)")
# The test is to be written: "add a test in test_parser.py", "aggiungi test_empty"
TO_WRITE = re.compile(r"\b(?:add\w*|writ\w+|creat\w+|put\w*|extend\w*|aggiung\w*|scriv\w*|crea\w*|mett\w*|estend\w*)\s+"
                      r"(?:(?:a|an|the|some|new|more|its|un|uno|il|i|dei|nuovo|nuovi|unit|regression|tests?|cases?|casi|"
                      r"di|for|per|it|in|into|to|inside|under|called|named|chiamato|nel|al|file|and|e)\s+){0,7}`?$", re.I)
STOP_WORDS = frozenset({"the", "this", "that", "it", "on", "and", "file", "files", "code", "questo", "quello"})


# --------------------------------------------------------------------------- #
# Is the verb asked?
# --------------------------------------------------------------------------- #

def _asked(text: str, start: int, spoken: list[tuple[int, int]]) -> bool:
    """The verb at `start` is a request: in the place of an order, not negated, not inside a quotation."""
    if any(first < start < end for first, end in spoken):
        return False
    before = text[max(0, start - BEFORE_CHARS):start]
    if NEGATED_BEFORE.search(before):
        return False
    return not before.strip(" `*_") or bool(ASKED.search(before) or PLACE_FIRST.search(before))


def _spoken(text: str) -> list[tuple[int, int]]:
    return [match.span() for match in SPOKEN.finditer(text)]


def _asked_matches(pattern: re.Pattern, text: str) -> list[re.Match]:
    matches = list(pattern.finditer(text))
    spoken = _spoken(text) if matches else []
    return [match for match in matches if _asked(text, match.start(), spoken)]


# --------------------------------------------------------------------------- #
# Renames and moves
# --------------------------------------------------------------------------- #

def name_like(name: str) -> bool:
    return len(name) >= 3 and name.lower() not in STOP_WORDS and \
        (any(c.isupper() for c in name) or any(c in name for c in "_./"))


def is_path(name: str) -> bool:
    return "/" in name or bool(re.search(r"\.\w{1,5}$", name))


def rename_pairs(text: str) -> list[tuple[str, str]]:
    """(old, new) of the renames and moves the request asks for: identifiers or paths, never plain words."""
    source = prose(text)
    pairs = []
    for match in _asked_matches(RENAME_PATTERN, source) + _renaming_pairs(source):
        old, new = match.group(1).rstrip("./"), match.group(2).rstrip("./")
        if old != new and name_like(old) and name_like(new):
            pairs.append((old, new))
    return list(dict.fromkeys(pairs))


def _renaming_pairs(source: str) -> list[re.Match]:
    """The "X -> Y" / "X diventa Y" that rename: after a rename verb of the same sentence or list, or alone in a request
    that only renames ("`get_user` diventa `fetch_user`")."""
    if not BECOMES.search(source):
        return []
    found: list[re.Match] = []
    only_renames = not EXAMPLE_WORD.search(BECOMES.sub(" ", source))      # no function to write, no value converted
    header, start = "", 0
    for line in source.splitlines(keepends=True):
        listed = LISTED.match(line) is not None
        sentence_start = start
        for sentence in SENTENCE_END.split(line):         # the ends are kept: the positions stay those of the source
            found += _pairs_of(source, sentence_start, sentence_start + len(sentence), header if listed else "",
                               only_renames)
            sentence_start += len(sentence)
        if not listed and line.strip():
            header = SENTENCE_END.split(line.rstrip())[-1] if line.rstrip().endswith(":") else ""
        start += len(line)
    return found


def _pairs_of(source: str, start: int, end: int, header: str, only_renames: bool) -> list[re.Match]:
    """The renaming pairs of one sentence (read once, whatever the number of its pairs)."""
    pairs = list(BECOMES.finditer(source, start, end))
    if not pairs:
        return []
    asked = RENAME_WORD.search(header)
    verb = start if asked and not EXAMPLE_WORD.search(header, asked.end()) else None
    if verb is None and (word := RENAME_WORD.search(source, start, end)):
        verb = word.end()
    if verb is not None:
        example = EXAMPLE_WORD.search(source, verb, end)
        limit = example.start() if example else end
        return [match for match in pairs if verb <= match.start() < limit]
    if not only_renames:
        return []
    return [match for clause in _clauses(source, start, end) if _nothing_else(source[slice(*clause)])
            for match in BECOMES.finditer(source, *clause)]


def _clauses(source: str, start: int, end: int) -> list[tuple[int, int]]:
    ends = [match.start() for match in re.compile(r";\s").finditer(source, start, end)]
    return list(zip([start, *ends], [*ends, end]))


def _nothing_else(clause: str) -> bool:
    """The clause says its pairs and nothing more than articles, kinds of names and "everywhere"."""
    return all(word.lower() in PLAIN_WORDS for word in WORDS.findall(BECOMES.sub(" ", clause)))


# --------------------------------------------------------------------------- #
# Deletes
# --------------------------------------------------------------------------- #

def deleted_paths(text: str) -> list[str]:
    """The project files the request asks to delete ("delete utils.py"; "do not delete x.py", "remove utils.py imports"
    and "remove config.json from the list" are none)."""
    source, found = prose(text), []
    for match in _asked_matches(DELETE_PATTERN, source):
        paths, ends = [match.group(1)], [match.end()]
        while following := NEXT_PATH.match(source, ends[-1]):
            paths.append(following.group(1))
            ends.append(following.end())
        if len(paths) > 1 and NEW_SUBJECT.match(source, ends[-1]):
            paths, ends = paths[:-1], ends[:-1]          # "delete a.py and b.py must import c": b.py is a new subject
        if OBJECT_END.match(source, ends[-1]):
            found += [path.removeprefix("./") for path in paths]
    return list(dict.fromkeys(found))


# --------------------------------------------------------------------------- #
# Failing tests
# --------------------------------------------------------------------------- #

def is_test_file(name: str) -> bool:
    return "::" not in name and re.fullmatch(_TEST_FILE, name) is not None


def named_tests(text: str) -> list[str]:
    """The tests a request names as failing ("tests/test_x.py::test_y fails", "il test test_y fallisce", "test_x.py is
    red"): ids and names anywhere in a request that speaks of a failure, a file in the sentence that says it fails."""
    if not text or not FAILING_WORDS.search(text):
        return []
    source = prose(text)
    ids = [match.group(1).removeprefix("./") for match in TEST_ID.finditer(source)]
    covered = {test.rsplit("::", 1)[-1] for test in ids}
    rest = TEST_ID.sub(" ", source)
    names = [match.group(1) for match in TEST_NAME.finditer(rest)
             if match.group(1) not in covered and not _to_write(rest, match.start())]
    return list(dict.fromkeys(ids + names + _failing_files(rest)))


def _failing_files(source: str) -> list[str]:
    from engine.agents.modes.requirements import SENTENCE_SPLIT
    found = []
    for sentence in SENTENCE_SPLIT.split(source):
        if FAILS.search(sentence):
            found += [match.group(1).removeprefix("./") for match in TEST_FILE.finditer(sentence)
                      if not _to_write(sentence, match.start())]
    return found


def _to_write(text: str, start: int) -> bool:
    return TO_WRITE.search(text[max(0, start - BEFORE_CHARS):start]) is not None


__all__ = ["deleted_paths", "is_path", "is_test_file", "name_like", "named_tests", "rename_pairs"]
