"""
The single hint slot of a turn (TODO_LIST 1.0b: "one hint slot shared with RSN-2"): at most ONE short, optional hint
reaches the model, as the last line of the Intent note (engine/agents/intent/contract.py, contract.hint). Never two
hints, never a hint forced (the line says it is optional).

THE PRECEDENCE RULE (RULE, recorded as the exposure's slot_rule): computed and checked first, then reviewed, then
learned, then guessed:

  simulation   RSN-3: a method card's own solver run in the sandbox on the problem's numbers (it names the method)
  method       RSN-2: a reviewed method card whose every applicability condition held
  rule         RSN-4: a rule verified on every input/output example of the request
  plan         RSN-5: the precondition order worked backwards from the goal
  experience   RSN-8: a subtask experience promoted by LAB-2c
  assistant    RSN-10: a small CPU model's schema-checked hint (an experiment arm)

place() puts a candidate in the slot when it is free or held by a lower source (the displaced one is recorded as
suppressed); a candidate that meets a higher or equal holder is recorded as suppressed, never sent. offer() is the
first-come form without a record (no exposure).

THE RANKER (RSN-M4, ranker/choose.py) acts last and only on the sources it ranks (RANKED: method, experience): take()
puts its choice in place of a method or experience holder, withdraw() empties the slot for a confident silence; the
displaced hint is recorded as suppressed. A computed or checked source (simulation, rule, plan) or the assistant is
never touched.
"""

from __future__ import annotations

from typing import Any

SIMULATION, METHOD, INDUCED, PLAN, EXPERIENCE, ASSISTANT = (
    "simulation", "method", "rule", "plan", "experience", "assistant")
PRECEDENCE = (SIMULATION, METHOD, INDUCED, PLAN, EXPERIENCE, ASSISTANT)
SOURCES = PRECEDENCE
RULE = ">".join(PRECEDENCE)
RANKED = (METHOD, EXPERIENCE)                   # the sources the ranker (RSN-M4) may exchange or withdraw
HINT_CHARS = 260                                # the note's line limit (contract.LINE_CHARS)
PREFIX = "Optional method hint (use it only if it fits): "


def _line(text: str) -> str:
    line = PREFIX + text
    return line if len(line) <= HINT_CHARS else line[:HINT_CHARS - 3].rstrip() + "..."


def offer(contract: Any, text: str, source: str) -> bool:
    """Puts the hint in the slot when it is free; False when taken, empty, or no contract."""
    text = " ".join(str(text or "").split())
    if contract is None or not text or source not in SOURCES or getattr(contract, "hint", ""):
        return False
    contract.hint = _line(text)
    return True


def _suppress(exposure: Any, source: str, key: str) -> None:
    exposure.suppressed[source] = key
    if source == EXPERIENCE:
        exposure.experience_suppressed = True


def place(contract: Any, exposure: Any, source: str, key: str, text: str) -> bool:
    """The precedence rule (module docstring): True when the candidate now holds the slot."""
    from engine.llm.context.context_builder import estimate_text_tokens

    text = " ".join(str(text or "").split())
    if contract is None or not text or source not in PRECEDENCE:
        return False
    exposure.slot_rule = RULE
    holder = exposure.hint_source if exposure.hint_sent else ""
    if holder and PRECEDENCE.index(holder) <= PRECEDENCE.index(source):
        _suppress(exposure, source, key)
        return False
    if holder:
        _suppress(exposure, holder, exposure.chosen)
    elif getattr(contract, "hint", ""):                  # taken outside any record (offer): first come
        _suppress(exposure, source, key)
        return False
    contract.hint = _line(text)
    exposure.chosen, exposure.hint_sent, exposure.hint_source = key, True, source
    exposure.hint_tokens = estimate_text_tokens(contract.hint)
    return True


def _ranked_holder(contract: Any, exposure: Any) -> bool:
    """The slot is empty or held, on the record, by a source the ranker may change."""
    if exposure.hint_sent:
        return exposure.hint_source in RANKED
    return not getattr(contract, "hint", "")


def take(contract: Any, exposure: Any, source: str, key: str, text: str) -> bool:
    """The ranker's choice in the slot (module docstring): the displaced method or experience recorded as suppressed."""
    from engine.llm.context.context_builder import estimate_text_tokens

    text = " ".join(str(text or "").split())
    if contract is None or not text or source not in RANKED or not _ranked_holder(contract, exposure):
        return False
    if exposure.hint_sent:
        _suppress(exposure, exposure.hint_source, exposure.chosen)
    contract.hint = _line(text)
    exposure.chosen, exposure.hint_sent, exposure.hint_source = key, True, source
    exposure.hint_tokens = estimate_text_tokens(contract.hint)
    return True


def withdraw(contract: Any, exposure: Any) -> bool:
    """A confident silence (RSN-M4): the method or experience hint leaves the slot, recorded as suppressed."""
    if contract is None or not exposure.hint_sent or exposure.hint_source not in RANKED:
        return False
    _suppress(exposure, exposure.hint_source, exposure.chosen)
    contract.hint = ""
    exposure.chosen, exposure.hint_sent, exposure.hint_source, exposure.hint_tokens = "", False, "", 0
    return True


def delivered(contract: Any, budget_tokens: int) -> bool | None:
    """RSN-M1 "hint actually sent": the hint line survived the Intent note's token budget (it is the last line, the
    first to be cut). None when the slot is empty."""
    hint = getattr(contract, "hint", "") if contract is not None else ""
    if not hint:
        return None
    from engine.agents.intent.contract import LINE_CHARS, _short

    return _short(hint, LINE_CHARS) in contract.section(budget_tokens).splitlines()
