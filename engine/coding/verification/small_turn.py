"""
What a small model's coding turn leaves out around its steps (docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md, the coding-turn
overhead bench of 2026-12-13, scripts/bench/coding_turn_overhead.py): the side questions and the extra rounds whose
work the deterministic final gate (final_gate.py) or the turn's own evidence already does, and the checks a 9B pays
for in seconds without a gain. Every correctness guard stays: the final gate, the claim check, the no-change gate,
protected paths, the sandbox, the deletion guard, the write-time syntax refusal, the baseline / impact / final test
runs and the red/green proof.

  direct_start          agent.coding_direct_start (auto = size class small): the localization before step 1 is the
                        deterministic one (no model picks, no spec inference side question)
  model_judges          False while the final gate is active for the turn: the requirements check is deterministic
                        (the request's checks, the evidence; the rest stays "unchecked" on the card) and the ripple
                        report asks no judge about ambiguous documentation mentions
  ripple_round          the ripple items that send the model back for a fix round: all of them, or with the final gate
                        active only the required ones (a missing dependency declaration / i18n key); the others stay
                        on the verification card (bench 07: a non-required note made the 9B undo a correct edit)
  mutation_sample       agent.mutation_small_models for the mutation sample on new tests at "standard": auto = for
                        the size class small only when the request asks about the tests' quality
Never raises: a doubt keeps the behaviour as before.
"""

from __future__ import annotations

import re
from typing import Any

# The request asks how good the tests are (mutants, "do the tests catch", test quality / strength / coverage)
TEST_QUALITY = re.compile(
    r"\bmutat\w*|\bmutant\w*|test(?:s|i)?\s+(?:quality|strength|coverage|qualit[àa]|copertura)|"
    r"quality\s+of\s+the\s+tests|qualit[àa]\s+dei\s+test|copertura\s+dei\s+test|"
    r"\btests?\s+(?:would\s+|really\s+|actually\s+)?(?:catch|detect|notice)\b|"
    r"(?:i|the)\s+test\s+(?:rilevano|catturano|accorgono)|weak\s+tests?|test\s+deboli", re.IGNORECASE)


def _agent(loop: Any) -> Any:
    return getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)


def direct_start(loop: Any) -> bool:
    """agent.coding_direct_start for this loop's coding turn (the same switch as the requirements / analysis calls)."""
    try:
        config = loop._config
        if not getattr(config, "coding", False):
            return False
        from engine.llm.catalogue.model_profile import on_for_size
        return on_for_size(_agent(loop), "coding_direct_start", getattr(config, "model", None))
    except Exception:
        return False


def model_judges(loop: Any) -> bool:
    """False when the deterministic final gate stands in for the model's end-of-turn judgements (final_gate.active)."""
    try:
        from engine.coding.verification import final_gate
        return not final_gate.active(loop)
    except Exception:
        return True


def ripple_round(loop: Any, ripple: Any) -> Any:
    """
    The ripple report to send back for a fix round (None = no round for it): every item as before, or with the final
    gate active a copy with the required items only (the whole report still goes to the card).
    """
    if ripple is None or model_judges(loop):
        return ripple
    try:
        import dataclasses
        required = list(ripple.blocking)
        return dataclasses.replace(ripple, items=required) if required else None
    except Exception:
        return ripple


def asks_test_quality(text: str) -> bool:
    return bool(TEST_QUALITY.search(str(text or "")))


def mutation_sample(settings: Any, model: Any, request_text: str) -> bool:
    """
    agent.mutation_small_models (off | auto | on): whether the mutation sample on new tests (mutation_on_new_tests, at
    "standard") runs for this turn's model. Models above the size class small: as before. Thorough always runs it.
    """
    try:
        from engine.llm.catalogue.model_profile import AUTO, OFF, ON, SMALL, mode_setting, profile_of
        mode = mode_setting(settings, "mutation_small_models", AUTO)
        if mode == ON or model is None or profile_of(model, settings).size_class != SMALL:
            return True
    except Exception:
        return True
    return mode != OFF and asks_test_quality(request_text)


__all__ = ["asks_test_quality", "direct_start", "model_judges", "mutation_sample", "ripple_round"]
