"""
Assembly of the Intent Contract: deterministic detectors + the optional lines of the model's requirements answer
(GOAL / UNKNOWN / ASSUME / DONE WHEN, same single side question as the requirements: no extra model call) +
continuity with the previous turn's contract (a short follow-up inherits goal and constraints).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.agents.intent import detectors as D
from engine.agents.intent.contract import MAX_ASSUMPTIONS, MAX_CRITERIA, MAX_UNKNOWNS, IntentContract
from engine.agents.modes.requirements import prose_of

logger = logging.getLogger(__name__)

MAX_INHERITED_CONSTRAINTS = 8
FIELD_CHARS = 220
_WORD = re.compile(r"[\w'-]{4,}", re.UNICODE)
# Words that say nothing about WHICH fact is unknown (question words, fillers), in the languages of the detectors
_STOP = set("what which when where should would could does that this with from into have will there their about "
            "exactly need needs used using user users like then than also only some more most other cosa quale quali "
            "quando dove deve devono essere viene usare usato utente questo questa quello quella sono come anche "
            "quel quelle quels avec pour dans sont welche wann wird werden sollen qual quais quando onde deve".split())


def _content_words(text: str) -> set[str]:
    """Content words cut to 5 characters (a cheap stem: "touched" / "touch", "migrations" / "migration")."""
    return {w.lower()[:5] for w in _WORD.findall(text or "") if w.lower() not in _STOP}


def answered_by(unknown: str, request: str, threshold: float = 0.75) -> bool:
    """An "unknown" whose content words are mostly in the request is answered by the request itself."""
    words = _content_words(unknown)
    if not words:
        return True                                   # nothing concrete: not a material unknown
    present = _content_words(request)
    return len(words & present) / len(words) >= threshold


def _clean_list(values: Any, limit: int) -> list[str]:
    result: list[str] = []
    for value in values or []:
        text = " ".join(str(value or "").split())[:FIELD_CHARS]
        if text and text not in result:
            result.append(text)
    return result[:limit]


def build_contract(request: str, *, requirements: Any = None, model_fields: dict | None = None,
                   previous: IntentContract | None = None, coding: bool = False,
                   autonomous: bool = False) -> IntentContract:
    """
    The contract of one request. requirements: the RequirementSet of the turn (composed). model_fields: what the
    requirements side question returned beyond the list ({"goal", "unknowns", "assumptions", "success_criteria"}).
    previous: the contract of the previous turn (inherited only by a short follow-up).
    """
    from engine.coding.assist.recap import goal_of

    from engine.memory.correction_learner import clean_user_text

    # the person's own words: a channel's note would become the goal and a constraint of every Telegram request
    text = clean_user_text(request or "")
    read_only = D.read_only_of(text)
    commands, expected = D.commands_of(text)
    contract = IntentContract(
        goal=goal_of(text), action=D.action_of(text, read_only, coding), constraints=D.constraints_of(text),
        commands=commands, expected_outputs=expected, examples=D.examples_of(text),
        answer_format=D.answer_format_of(text), answer_language=D.answer_language_of(text),
        vague_terms=D.vague_terms_of(text) if coding else [], read_only=read_only, autonomous=autonomous,
        requirements=requirements, urls=D.urls_of(text), verify_links=D.wants_verified_links(text, coding=coding))
    fields = model_fields or {}
    if fields.get("reading"):                         # agent.readings: the side question's one READING line
        from engine.agents.intent.readings import parse
        contract.reading = parse(fields["reading"][0] if isinstance(fields["reading"], list) else fields["reading"])
    if any(fields.get(key) for key in ("goal", "unknowns", "assumptions", "success_criteria")):
        contract.source = "model"
        goal = " ".join(str(fields.get("goal") or "").split())[:FIELD_CHARS]
        if goal:
            contract.goal = goal
        prose = prose_of(text)
        contract.unknowns = [u for u in _clean_list(fields.get("unknowns"), MAX_UNKNOWNS * 2)
                             if not answered_by(u, prose)][:MAX_UNKNOWNS]
        contract.assumptions = _clean_list(fields.get("assumptions"), MAX_ASSUMPTIONS)
        contract.success_criteria = _clean_list(fields.get("success_criteria"), MAX_CRITERIA)
    if previous is not None and (D.is_follow_up(text) or previous.clarify == "ask"):
        inherit(contract, previous)                   # a follow-up, or the answer to the question of the previous turn
    return contract


def inherit(contract: IntentContract, previous: IntentContract) -> None:
    """Follow-up turn: the previous task's goal and constraints carry over; the new request adds to them."""
    contract.follows_up = previous.follows_up or previous.goal
    # At most one clarifying question per task: the answer turn and later follow-ups never ask again
    contract.clarify_asked = previous.clarify_asked or previous.clarify == "ask"
    merged = list(contract.constraints)
    for item in previous.constraints:
        if item not in merged:
            merged.append(item)
    contract.constraints = merged[:MAX_INHERITED_CONSTRAINTS]
    # "Do it for Y too" after a change keeps its action; never after explain / plan ("now do it" approves a proposal)
    # nor act_outside (each outside action is its own decision)
    if contract.action == D.ANSWER and previous.action in (D.MODIFY, D.CREATE, D.RESEARCH):
        contract.action = previous.action
    # Format and language requests usually hold for the whole task ("only the command" ... "now for Y too")
    contract.answer_format = contract.answer_format or previous.answer_format
    contract.answer_language = contract.answer_language or previous.answer_language


def previous_contract(store: Any, conversation_id: str, current_run_id: str | None = None) -> IntentContract | None:
    """The contract saved with the previous turn of the chat (task_store part "intent"), None when it has none."""
    if store is None or not conversation_id:
        return None
    try:
        for run in reversed(store.runs(conversation_id)):
            if run.get("id") == current_run_id:
                continue
            state = store.state(run["id"]).get("intent")
            return IntentContract.from_state(state) if state else None
    except Exception as exc:                           # a help: a fresh contract is always fine
        logger.warning("Previous intent contract not read: %s", exc)
    return None
