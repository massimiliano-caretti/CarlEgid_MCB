"""Stages and constants of the debugging protocol, detection of a bug task, instrumentation leftovers and hypotheses."""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass

from engine.agents.modes.debug_mode.feature_words import without_feature_words
from engine.agents.modes.debug_mode.wrong_value import reports_wrong_value
from engine.agents.modes.edits import FILE_CHANGING_TOOLS
from engine.coding.turn.malfunction import reports_malfunction
from engine.coding.turn.task_detection import TRACEBACK


logger = logging.getLogger("engine.agents.modes.debug_mode")

REPRODUCE, HYPOTHESIZE, INSTRUMENT, FIX, VERIFY, CLEANUP, DONE = (
    "reproduce", "hypothesize", "instrument", "fix", "verify", "cleanup", "done")
STAGES = (REPRODUCE, HYPOTHESIZE, INSTRUMENT, FIX, VERIFY, CLEANUP)
STAGE_TITLES = {
    REPRODUCE: "Reproduce the failure (reproduction test)",
    HYPOTHESIZE: "List 2-3 hypotheses and how to test each",
    INSTRUMENT: "Instrument (DEBUG probes, optional bisect)",
    FIX: "Fix the root cause",
    VERIFY: "Verify: the reproduction passes",
    CLEANUP: "Remove the instrumentation",
}
ACTIVITY_PHASE = "debugging"
TODO_PREFIX = "debug-"
REGISTRY_ATTRIBUTE = "_debug_sessions"
MAX_TRACKED_CHATS = 256                 # debug sessions kept for the most recent chats only

RUN_TOOLS = {"run_tests", "run_python", "run_shell", "shell_session", "python_session"}
EDITING_TOOLS = FILE_CHANGING_TOOLS                      # one shared definition (engine/agents/modes/edits.py)
MAX_GATE_ROUNDS = 2
TEST_FILE = re.compile(r"(^|[/\\])(tests?|spec|__tests__)[/\\]|(^|[/\\])test_[^/\\]*$|_test\.\w+$|\.(test|spec)\.\w+$")
RUN_FAILURE = re.compile(r"Traceback \(most recent call last\)|\bFAILED\b|AssertionError|Exit code: [1-9]")
INSPECTION = re.compile(r"(run_shell|shell_session): (cd \S+ && )?(grep|rg|ag|git (diff|status|log|show|blame)|ls|cat|head|"
                        r"tail|find|wc|echo|pwd|which|sed -n)\b")   # look-only: no reproduction/verification (review 2026-10-29)
FAILURE_EXCERPT_CHARS = 600
MAX_TRACES = 5                                           # trace_execution runs kept in the protocol state

# --------------------------------------------------------------------------- #
# Detection of a bug task (multilingual user-input data: Italian and English, keep both when editing)
# --------------------------------------------------------------------------- #

BUG_WORDS = re.compile(
    r"\b(bug|bugs|buggy|crash\w*|traceback|stack ?trace|regression|regressione|segfault|"
    r"broken|doesn'?t work|does not work|not working|stopped working|no longer works|"
    r"fail(s|ed|ing)? (test|tests)|(test|tests) (fail|fails|failing|failed|are failing|is failing|broke)|failing|"
    r"raises? (an? )?\w*(error|exception)|throws? (an? )?\w*(error|exception)|"
    r"(fix|debug|investigate) (the |this |a )?(bug|error|crash|failure|exception|failing|issue|problem)|"
    r"non funziona|non va|si blocca|si pianta|crasha|va in crash|errore|eccezione|"
    r"(test|i test) fallisc\w*|fallisc\w* (il|i) test|correggi (il |questo |l')?(bug|errore)|sistema (il |questo |l')?(bug|errore))\b",
    re.IGNORECASE)
FAILING_TEST = re.compile(r"\b(py)?tests?\b.{0,40}\bfail\w*|\bfail\w*\b.{0,40}\b(py)?tests?\b|\btest\w*\b.{0,30}\b(red|rotto|rotti)\b|"
                          r"\btest\w*\b.{0,40}\bfallisc\w*|\bfallisc\w*\b.{0,40}\btest", re.IGNORECASE)
ERROR_NAME = re.compile(r"\b[A-Z]\w*(Error|Exception)\b|\bassert(ion)?\w* fail", re.IGNORECASE)
# A request to ADD error handling is a feature, not a bug report
FEATURE_PHRASES = re.compile(r"\b(add|aggiungi|implement\w*)\b.{0,30}\b(error handling|gestione (degli )?errori|"
                             r"exception handling)\b|\b(add|write|aggiungi|scrivi)\b.{0,20}\btests?\b.{0,10}\b(that|which|che)\b.{0,30}",
                             re.IGNORECASE)
# An error named as the NEW behaviour a change asks for is part of the specification, not a symptom (night trial
# 2026-12-20: "anything else raises ValueError", "altre valute -> RangeError" and "tutti i messaggi di errore" turned
# on the debugging protocol and the reproduction-test-first note for a feature change and a test-writing request; the
# model wrote a failing "reproduction" for a feature, then ran out of time). Removed before the bug words are read
# (multilingual user-input data: English and Italian, keep both when editing)
_ERROR_WORD = r"`?[\w.]*(?:Error|Exception)\b`?"
SPEC_ERRORS = re.compile(
    rf"(?:->|=>|→)\s*(?:an?\s+|un[ao']?\s*)?{_ERROR_WORD}|"
    rf"\b(?:must|should|shall|has to|have to|needs? to|deve|devono|dovrebbe|dovrebbero|dovr[àa]|dovranno)\s+"
    rf"(?:also\s+|anche\s+|still\s+|ancora\s+)?(?:raise|throw|reject|sollevare|lanciare|generare|rifiutare)\w*\s+"
    rf"(?:an?\s+|un[ao']?\s*|the\s+|l[ao']\s*)?{_ERROR_WORD}|"
    rf"\b(?:anything|everything|any other|other|others|otherwise|else|altrimenti|altr[aeio]|qualsiasi altr\w*|"
    rf"ogni altr\w*|invalid\w*|non valid\w*)\b[^.;\n]{{0,40}}?\b(?:raises?|throws?|solleva|lancia|d[àa])\s+"
    rf"(?:an?\s+|un[ao']?\s*)?{_ERROR_WORD}|"
    r"\b(?:(?:all|every|each|the)\s+(?:the\s+)?(?:error|exception)\s+(?:messages?|cases?)|error messages?|"
    r"(?:tutti\s+)?(?:i\s+)?messaggi\s+(?:di\s+)?error\w*|(?:tutti\s+)?(?:i\s+)?casi\s+di\s+error\w*|"
    r"ogni\s+(?:caso\s+di\s+)?error\w*|every\s+error\s+case)\b",
    re.IGNORECASE)


def is_bug_task(text: str) -> bool:
    """True for bug fixes, failing tests and tracebacks (the structured protocol is worth its notes)."""
    if not text:
        return False
    if TRACEBACK.search(text) and ("Traceback" in text or ERROR_NAME.search(text)):
        return True
    cleaned = SPEC_ERRORS.sub(" ", FEATURE_PHRASES.sub("", without_feature_words(text)))
    return bool(BUG_WORDS.search(cleaned) or FAILING_TEST.search(cleaned) or (ERROR_NAME.search(cleaned) and re.search(
        r"\b(fix|why|perch[eé]|correggi|sistema|debug)\b", cleaned, re.IGNORECASE))
        or reports_wrong_value(cleaned)             # "returns 190, it should be 180" (wrong_value.py)
        or reports_malfunction(text))               # "Users see duplicated rows" (coding/turn/malfunction.py)


# --------------------------------------------------------------------------- #
# Instrumentation and leftovers
# --------------------------------------------------------------------------- #

# Always debug code, wherever it appears
STRONG_DEBUG = re.compile(
    r"(#|//|--|/\*)\s*(DEBUG|DBG|XXX|TEMP(ORARY)? DEBUG)\b|\bDEBUG\s*[:\]]|\[debug\]|"
    r"\bbreakpoint\(\)|\bpdb\.set_trace\(|^\s*import i?pdb\b|\bipdb\.|^\s*debugger;?\s*$|\bdbg!\(|"
    r"\bprint\(\s*f?[\"'][^\"']*\{[\w.\[\]'\"()]+=\}|\bprint\(\s*f?[\"'](DEBUG|DBG|>>>|HERE|here)\b",
    re.IGNORECASE)
# Output/logging statements: instrumentation only when added during the instrument stage (or recorded as such)
LENIENT_DEBUG = re.compile(
    r"^\s*(print\(|console\.(log|debug|error|warn)\(|logging\.debug\(|logger\.debug\(|log\.debug\(|"
    r"System\.(out|err)\.println\(|fmt\.Print(ln|f)?\(|eprintln!\(|println!\(|puts\s|p\s|var_dump\(|"
    r"error_log\(|sys\.stderr\.write\()")


def is_debug_line(line: str, lenient: bool = False) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    return bool(STRONG_DEBUG.search(stripped) or (lenient and LENIENT_DEBUG.search(stripped)))


@dataclass(frozen=True)
class Leftover:
    path: str
    line: int                 # line number in the new version (0 = unknown)
    text: str

    def describe(self) -> str:
        return f"{self.path}:{self.line}: {self.text}" if self.line else f"{self.path}: {self.text}"


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def find_leftover_instrumentation(diff_text: str, recorded: set[str] | None = None) -> list[Leftover]:
    """
    Added lines of a unified diff that are debug instrumentation: always the strong patterns (DEBUG markers,
    breakpoints, pdb, debugger, f"{x=}" prints), and plain prints/logs only when they are among the `recorded`
    instrumentation lines (stripped text) added during the instrument stage.
    """
    recorded = recorded or set()
    found: list[Leftover] = []
    path, new_line = "", 0
    for raw in (diff_text or "").splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            path = target[2:] if target.startswith(("b/", "a/")) else target
            continue
        if raw.startswith("--- "):
            continue
        hunk = HUNK.match(raw)
        if hunk:
            new_line = int(hunk.group(1))
            continue
        if raw.startswith("+"):
            text = raw[1:]
            if is_debug_line(text) or (text.strip() and text.strip() in recorded):
                found.append(Leftover(path, new_line, text.strip()[:200]))
            new_line += 1
        elif raw.startswith(" "):
            new_line += 1
    return found


def unified_diff(path: str, original: str | None, current: str | None) -> str:
    before = (original or "").splitlines(keepends=True)
    after = (current or "").splitlines(keepends=True)
    return "".join(difflib.unified_diff(before, after, f"a/{path}", f"b/{path}", n=0))


def added_lines(old_text: str, new_text: str) -> list[str]:
    """Lines of new_text that were not in old_text (stripped, non-blank)."""
    old = {line.strip() for line in (old_text or "").splitlines()}
    return [line.strip() for line in (new_text or "").splitlines() if line.strip() and line.strip() not in old]


def edit_added_lines(name: str, arguments: dict, result=None) -> list[str]:
    if name == "edit_file":
        return added_lines(str(arguments.get("old_text") or ""), str(arguments.get("new_text") or ""))
    if name == "multi_edit":
        lines: list[str] = []
        for edit in arguments.get("edits") or []:
            if isinstance(edit, dict):
                lines += added_lines(str(edit.get("old_text") or ""), str(edit.get("new_text") or ""))
        return lines
    edit = getattr(result, "edit_texts", None)            # replace_symbol, write_file and other edit tools: whole-file texts
    if isinstance(edit, (tuple, list)) and len(edit) >= 3:   # first: an overwrite's old print lines are no probes (review 2026-10-29)
        return added_lines(str(edit[1] or ""), str(edit[2] or ""))
    if name == "write_file":
        return [line.strip() for line in str(arguments.get("content") or "").splitlines() if line.strip()]
    return []


# --------------------------------------------------------------------------- #
# Hypotheses written in the assistant text
# --------------------------------------------------------------------------- #

HYPOTHESIS_CONTEXT = re.compile(r"hypothes|ipotes|possible cause|cause|causa|might|could|maybe|perhaps|probabl|forse",
                                re.IGNORECASE)
LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)]|H\d+[:.)]?|\(\w\))\s+(.{12,})$")


def extract_hypotheses(text: str) -> list[str]:
    """2-3 list items of a text that talks about hypotheses/causes; [] when it does not look like that."""
    if not text or not HYPOTHESIS_CONTEXT.search(text):
        return []
    items = [match.group(1).strip() for match in map(LIST_ITEM.match, text.splitlines()) if match]
    return items[:3] if len(items) >= 2 else []
