"""
Router escalation from outcomes: the "auto" model learns nothing and explores nothing, but three
outcomes of the fast model send the NEXT turn to the agent model:

  regenerate     the user asks again for an answer the fast model wrote ("Regenerate")
  correction     the user's new message corrects or rejects the fast model's answer ("no, you didn't open the
                 webcam", "hai allucinato", "try again"): a deterministic match of short complaint phrases at the
                 start of the message (or of a short message), see is_correction
  failed turn    the fast model's previous turn ended with invalid tool calls it never recovered from (no usable
                 call followed them; tool-call telemetry), with tool
                 errors (the last tool call failed, or at least half of them did) or stuck (no progress / step limit)

Every routed turn keeps a "routing" part in its run (task store): auto or chosen, model, router reason, fast and agent
model, the signals that followed the previous turn, and at the end the outcome of the turn. Signals:

  regenerate     this turn regenerates the previous answer
  manual_switch  the user chose a model by hand after an "auto" turn that used another one
  correction     this turn corrects the answer of an "auto" turn of the fast model
  escalation     this turn was sent to the agent model because of the previous outcome

A signal after an "auto" turn counts as a misroute of that turn's router reason: scripts/bench/profile_runs.py --routing
prints the misroute rate per reason, so the router's rules are tuned with data. router.outcome_escalation = false
turns the escalation off (the routing part is still recorded: it changes no prompt).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.i18n import mark

logger = logging.getLogger(__name__)

PART = "routing"
REGENERATE, MANUAL_SWITCH, ESCALATION, CORRECTION = "regenerate", "manual_switch", "escalation", "correction"
SIGNALS = (REGENERATE, MANUAL_SWITCH, CORRECTION, ESCALATION)
STUCK_STATUSES = ("stuck", "step_limit", "strategy_stop")
TOOL_ERROR_SHARE = 0.5            # failed tool calls / tool calls of the turn that count as "ended with tool errors"

REASON_REGENERATE = mark("regenerated answer of the fast model")
REASON_FAILED = mark("the fast model's previous turn failed")
REASON_CORRECTION = mark("the user corrected the fast model's answer")
CAUSE_INVALID, CAUSE_TOOL_ERRORS, CAUSE_STUCK = "invalid_tool_calls", "tool_errors", "stuck"


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "router", None), "outcome_escalation", True))


# --------------------------------------------------------------------------- #
# The previous turn
# --------------------------------------------------------------------------- #

def previous_route(task_store: Any, conversation_id: str) -> dict:
    """
    The routing part of the conversation's previous run (+ its "status" and "model"), {} when there is none. The run
    of the current turn (still running) is skipped.
    """
    try:
        rows = task_store.runs(conversation_id)
        if rows and rows[-1].get("status") == "running":
            rows = rows[:-1]
        if not rows:
            return {}
        last = rows[-1]
        part = dict(task_store.state(last["id"]).get(PART) or {})
        return {**part, "status": last.get("status") or "", "model": part.get("model") or last.get("model") or ""}
    except Exception as exc:
        logger.debug("Previous routing not read: %s", exc)
        return {}


def failure_cause(previous: dict) -> str | None:
    """Why the previous turn counts as failed (invalid calls, tool errors, stuck), None when it did not fail."""
    outcome = previous.get("outcome") or {}
    # Only the invalid calls the turn never recovered from: a call repaired, asked again or followed by usable calls
    # is not a failure (an older record without the count: not counted)
    if int(outcome.get("unrecovered_calls") or 0) > 0:
        return CAUSE_INVALID
    calls, errors = int(outcome.get("tool_calls") or 0), int(outcome.get("tool_errors") or 0)
    if errors and (outcome.get("last_tool_failed") or errors >= TOOL_ERROR_SHARE * calls):
        return CAUSE_TOOL_ERRORS
    if (previous.get("status") or outcome.get("stop") or "") in STUCK_STATUSES:
        return CAUSE_STUCK
    return None


def escalation(previous: dict, regenerate: bool, fast_model: str,
               correction: bool = False) -> tuple[str, str] | None:
    """(reason, cause) when this "auto" turn goes to the agent model because of the previous outcome, else None."""
    if not previous or previous.get("model") != fast_model:
        return None
    if regenerate:
        return REASON_REGENERATE, REGENERATE
    if correction:
        return REASON_CORRECTION, CORRECTION
    cause = failure_cause(previous)
    return (REASON_FAILED, cause) if cause else None


def signals(previous: dict, regenerate: bool, auto: bool, model: str, escalated: str | None,
            correction: bool = False) -> list[str]:
    """The outcome signals this turn gives about the previous one (see the module docstring)."""
    if not previous:
        return []
    found = []
    if regenerate:
        found.append(REGENERATE)
    if not auto and previous.get("auto") and model and model != previous.get("model"):
        found.append(MANUAL_SWITCH)
    if correction and not regenerate:
        found.append(CORRECTION)
    if escalated:
        found.append(ESCALATION)
    return found


def route_part(*, auto: bool, model: str, reason: str, fast_model: str = "", agent_model: str = "",
               previous: dict | None = None, regenerate: bool = False, escalated: str | None = None,
               correction: bool = False) -> dict:
    """The routing part of this turn's run (the outcome is added at the end of the turn)."""
    previous = previous or {}
    return {"auto": bool(auto), "model": model, "reason": reason, "fast_model": fast_model, "agent_model": agent_model,
            "escalated": escalated or "",
            "signals": signals(previous, regenerate, auto, model, escalated, correction),
            "previous_reason": previous.get("reason") or "", "previous_auto": bool(previous.get("auto")),
            "previous_model": previous.get("model") or ""}


# --------------------------------------------------------------------------- #
# Corrections of the previous answer
# --------------------------------------------------------------------------- #
# Multilingual user-input data (Italian and English): what users type when the previous answer was wrong. Only
# the START of the message counts (after an optional "ma" / "but" / "uff"), plus a few explicit second-person
# accusations anywhere in a short message: an ordinary request that merely starts with "no" ("no problem, ...",
# "no grazie", "no, non serve") is not a correction.

CORRECTION_MAX_WORDS = 40          # a longer message is a new request, whatever its first words
SHORT_CORRECTION_WORDS = 12        # the accusations found anywhere count only in a message this short
_LEAD = re.compile(r"^(?:(?:ma|but|uff[a]?|ehm|eh|mah|hmm+|oh)\b[\s,.!;:]*)+")
_NO = re.compile(r"^(?:no+|nope|nah)\b[\s,.!;:-]*")
# Something that follows a retry word: the end, punctuation or a few fillers ("riprova, apri...", "try again please")
_RETRY_END = r"(?=$|[\s]*[,.!;:?]|\s+(?:a\b|ad\b|di nuovo|ancora|per favore|pls|please|and\b|with\b|e\b|con\b|now\b|ora\b))"
# A complaint that only counts as the whole clause: "non funziona!" is a correction, "non funziona la stampante, come
# la sistemo?" is a new problem
_CLAUSE_END = r"(?=$|\s*[,.!;:?]|\s+(?:ancora|più|piu|di nuovo|neanche|nemmeno|still|again|either|at all)\b)"
_EXPLICIT = re.compile(
    # Italian
    r"(?:non (?:l'|lo |la |li |le |ci |mi |me l')?hai\b(?!\s+(?:mai\b|per caso|un\b|una\b|uno\b|idea|qualche))|"
    r"non (?:è|e'|era) (?:quello|questo|vero|giusto|corretto|così|cosi|esatto|la risposta)|"
    r"non (?:ha|hanno) funzionato|non funziona" + _CLAUSE_END + r"|non va\b|non ho chiesto|non è successo|non e' successo|"
    r"non si (?:è|e') (?:aperto|aperta|acceso|accesa|avviato|avviata)|non hai capito|"
    r"(?:hai|ha) sbagliato|sbagliat[oaie]\b|sbagli\b|è sbagliat|e' sbagliat|errat[oa]" + _CLAUSE_END + r"|fals[oa]" + _CLAUSE_END + r"|"
    r"(?:hai|stai) allucinan?\w*|hai inventato|ti sei inventat\w*|te lo sei inventat\w*|"
    r"riprova(?:ci)?" + _RETRY_END + r"|rifallo\b|rifai\b|di nuovo(?=$|[\s]*[,.!;:?])|ancora non (?:hai|funziona|va|ha|si)\b|"
    r"ancora (?:niente|nulla)(?=$|[\s]*[,.!;:?])|ancora sbagliat\w*|"
    # English
    r"(?:that|this|it)(?:'s| is| was) (?:wrong|incorrect|false|not (?:what|true|right|correct|it))|wrong\b|incorrect\b|"
    r"you (?:didn't|did not|haven't|have not|forgot)\b|you(?:'re| are) hallucinating|you hallucinated|"
    r"you made (?:it|that|this) up|not what i (?:asked|wanted|meant)|"
    r"(?:it |that )?(?:didn't|doesn't|did not|does not) work" + _CLAUSE_END + r"|"
    r"try (?:it )?again" + _RETRY_END + r"|do it again\b|again(?=$|[\s]*[,.!;:?])|"
    r"still (?:not working|nothing|wrong|doesn't|didn't|does not|did not)\b)",
    re.IGNORECASE,
)
# After "no": a negation counts too ("no non è così", "no not that"), except the polite ones ("no non serve")
_NO_NEGATION = re.compile(
    r"(?:non|not)\b(?!\s+(?:importa|fa niente|fa nulla|serve|c'è problema|ce problema|ti preoccupare|preoccuparti|"
    r"ora|adesso|ancora|now|yet|needed|necessary|really|sure|important|a problem|today|oggi)\b)",
    re.IGNORECASE,
)
_ANYWHERE = re.compile(
    r"\b(?:hai allucinato|stai allucinando|hai sbagliato|hai inventato|ti sei inventat\w*|you hallucinated|"
    r"you(?:'re| are) hallucinating|you made (?:it|that|this) up|(?:that|this)(?:'s| is) wrong|"
    r"non (?:l'|lo |la )?hai (?:aperto|aperta|fatto|eseguito|letto|usato|chiamato|risposto|acceso|accesa|cambiato))",
    re.IGNORECASE,
)


def is_correction(text: str, previous_answer: str = "") -> bool:
    """
    The message corrects or rejects the previous answer. A bare "no" ("no", "no, non...") counts only when the
    previous answer did not end with a question: "no" to "Shall I open it?" is an answer, not a complaint.
    """
    clean = re.sub(r"\s+", " ", (text or "").replace("\u2019", "'").strip().lower())
    words = clean.split()
    if not words or len(words) > CORRECTION_MAX_WORDS:
        return False
    rest = _LEAD.sub("", clean)
    after_no = _NO.sub("", rest, count=1)
    said_no = after_no != rest
    if _EXPLICIT.match(after_no):
        return True
    asked = (previous_answer or "").rstrip().endswith("?")
    if said_no and not asked and (not after_no.strip(" .!") or _NO_NEGATION.match(after_no)):
        return True
    return len(words) <= SHORT_CORRECTION_WORDS and bool(_ANYWHERE.search(clean))


def after_fast_auto(previous: dict, fast_model: str) -> bool:
    """The previous turn was an "auto" turn answered by the fast model (the only one a correction is counted on)."""
    return bool(previous and previous.get("auto") and previous.get("model") == fast_model)


def turn_outcome(loop: Any, status: str) -> dict:
    """What the turn's run keeps for the next routing decision."""
    log = list(getattr(loop, "tool_log", None) or [])
    return {"tool_calls": len(log), "tool_errors": sum(1 for _, ok in log if not ok),
            "last_tool_failed": bool(log) and not log[-1][1],
            "invalid_calls": int(getattr(loop, "invalid_tool_calls", 0) or 0),
            "unrecovered_calls": int(getattr(loop, "unrecovered_tool_calls", 0) or 0),
            "stop": getattr(loop, "stop_reason", "") or status or ""}


def record_outcome(recorder: Any, loop: Any, status: str) -> None:
    """End of the turn: the outcome joins the routing part of the run (never raises)."""
    try:
        part = recorder.part(PART) if recorder is not None else None
        if part is None or loop is None:
            return
        part = {**part, "outcome": turn_outcome(loop, status)}
        recorder.set_part(PART, part)
    except Exception as exc:
        logger.debug("Routing outcome not recorded: %s", exc)


# --------------------------------------------------------------------------- #
# Misroute rate per router reason (scripts/bench/profile_runs.py --routing)
# --------------------------------------------------------------------------- #

def misroute_rates(parts: list[dict]) -> dict[str, dict]:
    """
    parts: the routing parts of many runs (any order). Per router reason of the "auto" turns: routed turns, turns
    followed by a signal (each run counts once, blamed on the previous turn's reason) and the rate, plus the count
    of each signal.
    """
    table: dict[str, dict] = {}
    for part in parts:
        if part.get("auto"):
            row = table.setdefault(part.get("reason") or "?", {"routed": 0, "misrouted": 0, **{s: 0 for s in SIGNALS}})
            row["routed"] += 1
    for part in parts:
        found = [s for s in part.get("signals") or [] if s in SIGNALS]
        if found and part.get("previous_auto"):
            row = table.setdefault(part.get("previous_reason") or "?", {"routed": 0, "misrouted": 0, **{s: 0 for s in SIGNALS}})
            row["misrouted"] += 1
            for signal in found:
                row[signal] += 1
    for row in table.values():
        row["rate"] = round(row["misrouted"] / row["routed"], 3) if row["routed"] else None
    return dict(sorted(table.items(), key=lambda item: (-item[1]["routed"], item[0])))
