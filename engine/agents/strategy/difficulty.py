"""
Automatic effort ("auto"): a cheap estimate of how hard a request is, made before the turn starts.

No model call: only features of the request and of the chat, so the estimate costs microseconds and never
delays the answer:
  - length, code blocks, tracebacks, files and code symbols mentioned, numbered steps / "then ... then"
  - words of large changes (refactor, migrate, architecture, across, rewrite... in Italian and English)
  - the router's quick rules (engine/llm/catalogue/model_router.py: simple / complex patterns, follow-ups)
  - the size of the open project (number of source files, as the repo map counts them)
  - the history of the chat: verification cards with problems, "it still does not work" messages, and the
    automatic decision of the previous turn (a short "go on" keeps the effort of the task in progress)

The decision maps to an effort (fast | normal | deep; "heavy" is never chosen automatically: it is costly),
a minimum verification level for coding turns and a suggestion (never forced) to use "Plan first" for large
multi-file changes. It is conservative: trivial questions get fast, anything touching code gets at least normal.
Explicit efforts (fast / normal / deep / heavy) are never changed (resolve_effort).

The decision is shown in the status line ("Auto: deep effort — multi-file refactor") and stored with the
turn statistics of the answer (message stats "turn" -> "effort"), so the next turn can read it.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from engine.coding.turn.task_detection import SOURCE_FILE, TRACEBACK
from engine.coding.turn.work_talk import coding_request
from engine.core.i18n import Localizable, mark, msg
from engine.llm.catalogue.model_router import COMPLEX_PATTERNS, FOLLOW_UP_PATTERN, SIMPLE_PATTERNS

AUTO_EFFORT = "auto"
FAST, NORMAL, DEEP, HEAVY = "fast", "normal", "deep", "heavy"
EXPLICIT_EFFORTS = (FAST, NORMAL, DEEP, HEAVY)
EFFORT_RANK = {FAST: 0, NORMAL: 1, DEEP: 2, HEAVY: 3}
VERIFICATION_RANK = {"off": 0, "light": 1, "standard": 2, "thorough": 3}

# Thresholds (features -> score). Score >= DEEP_SCORE: deep effort.
DEEP_SCORE = 3
SHORT_QUESTION_WORDS = 25
GREETING_WORDS = 8
FOLLOW_UP_WORDS = 12
LONG_REQUEST_WORDS = 80
VERY_LONG_REQUEST_WORDS = 200
LARGE_PROJECT_FILES = 300
MANY_FILES = 3
PLAN_FILES = 5
HISTORY_WINDOW = 6                     # recent messages read for failures and continuity
PROJECT_SIZE_CACHE_S = 120

# Multilingual user-input data (Italian and English): keep both when editing
LARGE_CHANGE = re.compile(
    r"\b(refactor\w*|rifattorizz\w*|ristruttur\w*|migrat\w*|migra(re|zione|zioni)?|port(ing)? (it |the \w+ )?to|"
    r"architecture|architettur\w*|redesign\w*|riprogett\w*|rewrite|rewriting|riscriv\w*|overhaul\w*|"
    r"split (\w+ )?into (\w+ )?modules|dividi\w* (\w+ )?in (\w+ )?moduli)\b",
    re.IGNORECASE)
WIDE_SCOPE = re.compile(
    r"\b(across (the|all|every|multiple|several)|in tutt[ie] (i|gli|le) (file|moduli|cartelle)|"
    r"whole (codebase|project|repo\w*)|entire (codebase|project|repo\w*|app\w*)|"
    r"tutto il (progetto|codice|repository)|intero (progetto|codice|repository)|"
    r"all (the )?(files|modules|endpoints|call ?sites|callers)|every (file|module|endpoint|caller)|"
    r"tutti i (file|moduli|chiamanti)|ogni (file|modulo))\b",
    re.IGNORECASE)
# A whole new program to build (several modules, often a GUI): as wide as a refactor of the whole project.
# Live 2026-11-06: "implementa un programma modulare ... interfaccia grafica separata dal motore" scored 0 (normal
# effort, no plan, no verification) and a small model wrote the project in the wrong folder without checking anything.
NEW_PROJECT = re.compile(
    r"\b((implement\w*|build\w*|creat\w*|develop\w*|write|scaffold\w*|implementa\w*|crea\w*|svilupp\w*|"
    r"realizz\w*|scriv\w*) (a |an |the |un |una |uno |l'|il |la )?(new |nuov[oa] )?(complete |completo |complet[ao] |"
    r"whole |intero |intera )?(program\w*|application|applicazione|app|project|progetto|software|system|sistema)|"
    r"from scratch|da zero|modular\w*|scalab\w*|best practic\w*)\b",
    re.IGNORECASE)
FILE_MENTION = re.compile(r"(?<![\w@])[\w./-]*\w\.(md|rst|txt|json|html?|css|scss|xml|csv|ini|cfg|po|lock)\b", re.IGNORECASE)
DEEP_RESEARCH = re.compile(
    r"\b(in[- ]depth|deep dive|thorough(ly)?|exhaustive|comprehensive|approfondit\w*|dettagliat\w*|esaustiv\w*|"
    r"literature review|state of the art|stato dell'arte|systematic(ally)?|sistematic\w*)\b", re.IGNORECASE)
# The person asks for the most reasoning or a thorough search in so many words (live 2026-11-17: "usa il massimo
# resoning per ragionare ... fallo cercar bene in rete" got normal effort, and the researcher was stopped by the
# 300 s of a normal chat turn): typos of "reasoning" included, the person types fast
ASKED_DEEP = re.compile(
    r"\b(?:(?:massim[oa]|maximum|max|most)\s+(?:(?:del|di|il|lo|la|the)\s+)?(?:sforzo|impegno|ragionament\w*|"
    r"re[ao]?s+[oa]?n\w*|effort|thinking)|ragiona(?:re|ci)?\s+(?:a\s+fondo|bene|attentamente)|"
    r"think\s+(?:hard|carefully|deeply)|cerca(?:r|re|lo|la)?\s+bene|search\s+(?:thoroughly|carefully|well))\b",
    re.IGNORECASE)
FAILURE_WORDS = re.compile(
    r"\b(still (doesn'?t|does not|not|fails?|failing|broken|crash\w*)|doesn'?t work|does not work|not working|"
    r"same error|again (the|it|an?) (error|crash|fail\w*)|keeps? (failing|crashing)|"
    r"non (funziona|va)|ancora (non|errore|rotto|sbagliat\w*)|stesso errore|di nuovo (l'|un |lo stesso )?errore|"
    r"continua a (fallire|dare errore|crashare|non))\b", re.IGNORECASE)
STEP_LINE = re.compile(r"^\s*(\d+[.)]|[-*•])\s+\S", re.MULTILINE)
STEP_WORDS = re.compile(r"\b(then|after that|afterwards|finally|next|poi|dopo|quindi|infine|successivamente)\b",
                        re.IGNORECASE)
QUESTION_START = re.compile(
    r"^\s*(what|who|when|where|why|how|which|is|are|can|could|does|do|should|"
    r"cosa|che|chi|quando|dove|perch[eé]|come|quale|quali|qual|quanto|quanti|[eè]|sono|puoi|posso|si pu[oò])\b",
    re.IGNORECASE)
INLINE_CODE = re.compile(r"`([^`\n]{1,80})`")
SYMBOL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\(\)|\b([a-z]+_[a-z0-9_]+|[a-z]+[A-Z]\w+|"
                    r"[A-Z][a-z]+[A-Z]\w+)\b")
NON_IMAGE_FILE_KINDS = {"file", "text", "audio", "video"}

# Reason code -> (effort, status template). One full template per reason: the whole line is translatable.
REASONS: dict[str, tuple[str, str]] = {
    "greeting": (FAST, mark("Auto: fast effort — greeting or short reply")),
    "simple_question": (FAST, mark("Auto: fast effort — simple question")),
    "short_request": (FAST, mark("Auto: fast effort — short request")),
    "conversation": (NORMAL, mark("Auto: normal effort — open question")),
    "code_change": (NORMAL, mark("Auto: normal effort — code task")),
    "code_question": (NORMAL, mark("Auto: normal effort — question about code")),
    "bug_fix": (NORMAL, mark("Auto: normal effort — error to fix")),
    "multi_step": (NORMAL, mark("Auto: normal effort — multi-step request")),
    "detailed": (NORMAL, mark("Auto: normal effort — detailed request")),
    # a long message with no task words and no steps: a person telling their day, not a task to plan (live
    # 2026-11-06: 64 words about a birthday lunch got the complex-task mode, a plan and a verification)
    "long_message": (NORMAL, mark("Auto: normal effort — open question")),
    "files": (NORMAL, mark("Auto: normal effort — attached files to process")),
    "follow_up_fast": (FAST, mark("Auto: fast effort — follow-up of the previous answer")),
    "follow_up_normal": (NORMAL, mark("Auto: normal effort — follow-up of the task in progress")),
    "follow_up_deep": (DEEP, mark("Auto: deep effort — follow-up of the task in progress")),
    "multi_file_refactor": (DEEP, mark("Auto: deep effort — multi-file refactor")),
    "large_change": (DEEP, mark("Auto: deep effort — large change across the project")),
    "repeated_failures": (DEEP, mark("Auto: deep effort — repeated failures in this chat")),
    "complex_code": (DEEP, mark("Auto: deep effort — complex code task")),
    "research": (DEEP, mark("Auto: deep effort — in-depth research")),
    "complex_task": (DEEP, mark("Auto: deep effort — complex multi-step task")),
}
PLAN_SUGGESTION = mark("This looks like a large multi-file change: consider turning on \"Plan first\" to review a plan before any edit")


@dataclass
class DifficultyDecision:
    effort: str                              # fast | normal | deep
    reason: str                              # code of REASONS
    score: int = 0
    coding: bool = False
    verification: str | None = None          # minimum verification level for coding turns (None = the configured one)
    suggest_plan: bool = False               # large multi-file change: "Plan first" is suggested (never forced)
    features: dict = field(default_factory=dict)

    @property
    def status(self) -> Localizable:
        return msg(REASONS[self.reason][1])

    def as_stats(self) -> dict:
        """What is stored with the turn statistics of the answer (and read back by the next turn)."""
        text = self.status
        return {"requested": AUTO_EFFORT, "effort": self.effort, "reason": self.reason, "text": str(text),
                "key": text.key, "score": self.score, "coding": self.coding, "verification": self.verification,
                "plan_suggested": self.suggest_plan}

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Features
# --------------------------------------------------------------------------- #

def _files_mentioned(text: str) -> set[str]:
    return {match.group(0).lower() for pattern in (SOURCE_FILE, FILE_MENTION) for match in pattern.finditer(text)}


def _symbols_mentioned(text: str) -> set[str]:
    found = {m.group(1) or m.group(2) for m in SYMBOL.finditer(text)}
    found |= {m.group(1).strip() for m in INLINE_CODE.finditer(text) if re.fullmatch(r"[\w.]+(\(\))?", m.group(1).strip())}
    return {s for s in found if s and len(s) > 2}


def _steps(text: str) -> int:
    return len(STEP_LINE.findall(text)) + len(STEP_WORDS.findall(text))


def request_features(text: str, attachments: Iterable[dict] = (), person_chat: bool = False) -> dict:
    """Features of the request alone (pure function of the text and of the attachment kinds). person_chat: a person
    answers (engine/coding/turn/work_talk.py: telling one's own work there is talk, not a code task)."""
    text = text or ""
    prose = re.sub(r"```.*?(```|$)", " ", text, flags=re.DOTALL)
    words = len(prose.split())
    return {
        "words": words,
        "code_blocks": text.count("```") // 2 + (text.count("```") % 2),
        "traceback": bool(TRACEBACK.search(text)),
        "files": len(_files_mentioned(text)),
        "symbols": len(_symbols_mentioned(prose)),
        "steps": _steps(prose),
        "large_change": bool(LARGE_CHANGE.search(prose)),
        "wide_scope": bool(WIDE_SCOPE.search(prose)),
        "new_project": len({m.group(0).lower() for m in NEW_PROJECT.finditer(prose)}) >= 2,
        "research": bool(DEEP_RESEARCH.search(prose) or ASKED_DEEP.search(prose)),
        "complex_words": bool(COMPLEX_PATTERNS.search(prose)),
        "simple": bool(SIMPLE_PATTERNS.match(prose)),
        "follow_up": bool(FOLLOW_UP_PATTERN.match(prose)) and words <= FOLLOW_UP_WORDS,
        "question": "?" in prose or bool(QUESTION_START.match(prose)),
        "failure_words": bool(FAILURE_WORDS.search(prose)),
        "file_attachments": sum(1 for a in attachments or () if (a or {}).get("kind") in NON_IMAGE_FILE_KINDS),
        "coding_words": coding_request(text, project_open=False, person=person_chat),
    }


def history_features(history: Iterable[dict], person_chat: bool = False) -> dict:
    """Failures and the previous automatic decision, from the recent messages of the chat (oldest first)."""
    recent = list(history or [])[-HISTORY_WINDOW:]
    failures, previous, coding_before = 0, None, False
    for message in recent:
        role = message.get("role")
        if role == "user" and FAILURE_WORDS.search(str(message.get("content") or "")):
            failures += 1
        if role == "user":                  # re-read, not the saved flag: a misread turn must not stick (2026-10-24)
            coding_before = coding_before or coding_request(str(message.get("content") or ""), person=person_chat)
        if role != "assistant":
            continue
        for attachment in message.get("attachments") or []:
            if isinstance(attachment, dict) and attachment.get("kind") == "verification":
                coding_before = True
                if attachment.get("status") == "issues":
                    failures += 1
        stats = message.get("stats") or {}
        decision = ((stats.get("turn") or {}) if isinstance(stats, dict) else {}).get("effort")
        if isinstance(decision, dict) and decision.get("effort") in EXPLICIT_EFFORTS:
            previous = decision
        if str(message.get("content") or "").startswith("I stopped"):
            failures += 1                                   # the loop gave up (engine/agents/strategy/attempts.py)
    return {"failures": failures, "previous": previous, "coding_before": coding_before,
            "has_history": any(m.get("role") == "assistant" for m in recent)}


_size_cache: dict[str, tuple[float, int]] = {}


def project_size(root: Path | None) -> int:
    """Source files of the open project (as the repo map counts them, capped), cached for a while."""
    if root is None:
        return 0
    key = str(root)
    cached = _size_cache.get(key)
    now = time.monotonic()
    if cached and now - cached[0] < PROJECT_SIZE_CACHE_S:
        return cached[1]
    try:
        from engine.coding.analysis.code_map import source_files
        count = len(source_files(Path(root)))
    except Exception:
        count = 0
    _size_cache[key] = (now, count)
    return count


# --------------------------------------------------------------------------- #
# Decision
# --------------------------------------------------------------------------- #

def estimate_difficulty(text: str, *, attachments: Iterable[dict] = (), history: Iterable[dict] = (),
                        project_root: Path | None = None, project_files: int | None = None,
                        plan_mode: bool = False, person_chat: bool = False) -> DifficultyDecision:
    """The automatic effort of a request (no model call; see the module docstring). person_chat: a person answers."""
    f = request_features(text, attachments, person_chat)
    h = history_features(history, person_chat)
    project_open = project_root is not None or bool(project_files)
    files_in_project = project_files if project_files is not None else project_size(project_root)
    f.update(failures=h["failures"], project_open=project_open, project_files=files_in_project)

    trivial = (f["simple"] and f["words"] <= GREETING_WORDS and not f["code_blocks"] and not f["traceback"]
               and not f["files"])
    # Anything touching code or files gets at least normal effort
    coding = bool(f["coding_words"] or f["code_blocks"] or f["traceback"] or f["files"]
                  or ((project_open or h["coding_before"]) and not trivial))      # an open project / a code chat

    # Continuity: a short "go on" keeps the effort of the task in progress (never below normal after code)
    previous = h["previous"]
    if f["follow_up"] and not f["code_blocks"] and previous and not f["large_change"]:
        effort = previous["effort"] if previous["effort"] != HEAVY else DEEP
        if (coding or previous.get("coding")) and effort == FAST:
            effort = NORMAL
        decision = _decision(effort, f"follow_up_{effort}", 0, coding or bool(previous.get("coding")), f)
        decision.verification = previous.get("verification") if decision.effort == DEEP else None
        return decision

    if trivial:
        return _decision(FAST, "greeting", 0, False, f)

    score = 0
    if f["large_change"]:
        score += 2
    if f["wide_scope"]:
        score += 1
    if f.get("new_project"):
        score += DEEP_SCORE                                   # a new multi-module program: plan, deep, verified
    if f["files"] >= 2:
        score += 1
    if f["files"] >= MANY_FILES:
        score += 1
    if f["files"] >= MANY_FILES + 1:
        score += 1
    if f["symbols"] >= 4:
        score += 1
    if f["steps"] >= 3:
        score += 1
    if f["steps"] >= 5:
        score += 1
    if f["words"] >= LONG_REQUEST_WORDS:
        score += 1
    if f["words"] >= VERY_LONG_REQUEST_WORDS:
        score += 1
    failures = h["failures"] + (1 if f["failure_words"] and (h["coding_before"] or coding) else 0)
    if failures >= 2:
        score += DEEP_SCORE                                   # repeated failures alone are worth a deeper attempt
    if files_in_project >= LARGE_PROJECT_FILES and score >= 2:
        score += 1                                            # a big project amplifies a change that is already wide

    if coding:
        suggest_plan = (not plan_mode and (
            (f["large_change"] and (f["files"] >= MANY_FILES or f["wide_scope"] or files_in_project >= LARGE_PROJECT_FILES
                                    or f["steps"] >= 3))
            or f["files"] >= PLAN_FILES or f.get("new_project")))
        if score >= DEEP_SCORE:
            if failures >= 2:
                reason = "repeated_failures"
            elif f.get("new_project"):
                reason = "complex_code"                     # labels need translations: no new reason
            elif f["large_change"] and f["files"] >= 2:
                reason = "multi_file_refactor"
            elif f["large_change"] or f["wide_scope"]:
                reason = "large_change"
            else:
                reason = "complex_code"
            decision = _decision(DEEP, reason, score, True, f)
            decision.verification = "thorough"
        else:
            if f["traceback"] or f["failure_words"]:
                reason = "bug_fix"
            elif f["question"] and not f["complex_words"] and f["words"] <= SHORT_QUESTION_WORDS:
                reason = "code_question"
            else:
                reason = "code_change"
            decision = _decision(NORMAL, reason, score, True, f)
        decision.suggest_plan = suggest_plan
        return decision

    # Not code
    if f["research"] and (f["complex_words"] or f["words"] >= 12):
        return _decision(DEEP, "research", score, False, f)
    if score >= DEEP_SCORE + 1 and f["complex_words"]:
        return _decision(DEEP, "complex_task", score, False, f)
    if f["file_attachments"]:
        return _decision(NORMAL, "files", score, False, f)
    if f["complex_words"]:
        return _decision(NORMAL, "multi_step" if f["steps"] >= 2 else "detailed", score, False, f)
    if f["steps"] >= 3:
        return _decision(NORMAL, "multi_step", score, False, f)
    if f["words"] >= LONG_REQUEST_WORDS // 2:            # long, but no task words and fewer than 3 steps
        return _decision(NORMAL, "long_message", score, False, f)
    if f["question"] and f["words"] <= SHORT_QUESTION_WORDS:
        return _decision(FAST, "simple_question", score, False, f)
    if f["words"] <= SHORT_QUESTION_WORDS // 2:
        return _decision(FAST, "short_request", score, False, f)
    return _decision(NORMAL, "conversation", score, False, f)


def _decision(effort: str, reason: str, score: int, coding: bool, features: dict) -> DifficultyDecision:
    if reason not in REASONS:
        reason = {FAST: "short_request", NORMAL: "conversation", DEEP: "complex_task"}[effort]
    return DifficultyDecision(effort=effort, reason=reason, score=score, coding=coding, features=dict(features))


def resolve_effort(requested: str | None, text: str, **context: Any) -> tuple[str, DifficultyDecision | None]:
    """
    Effort of the turn: an explicit effort is returned unchanged (no decision); "auto" (or nothing) is estimated.
    Unknown values fall back to normal, as before.
    """
    from engine.agents.strategy.effort_names import normalize_effort

    value = normalize_effort(requested)             # Claude's names (low / medium / high / xhigh / max) too
    if value in EXPLICIT_EFFORTS:
        return value, None
    if value and value != AUTO_EFFORT:
        return NORMAL, None
    decision = estimate_difficulty(text, **context)
    return decision.effort, decision


def auto_verification_level(decision: DifficultyDecision | None, configured: str | None) -> str | None:
    """
    The verification level the automatic effort asks for: only ever RAISES the configured level (never lowers
    it) and never turns verification on when it is configured off. None = keep the normal resolution.
    """
    from engine.agents.review.levels import normalize_level

    if decision is None or not decision.coding or not decision.verification:
        return None
    current = normalize_level(configured) or "standard"         # an unquoted YAML `off` arrives as False: it is off
    if current == "off":
        return None
    if VERIFICATION_RANK.get(decision.verification, 0) > VERIFICATION_RANK.get(current, 2):
        return decision.verification
    return None


def plan_suggestion() -> Localizable:
    return msg(PLAN_SUGGESTION)
