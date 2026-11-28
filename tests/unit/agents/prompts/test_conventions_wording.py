"""
The code-quality rule of the stable prompts (engine/agents/prompts/prompts.py): "match the project's conventions;
comments only where the code is not self-explanatory; new modules only where the project splits that way", in the
answer rules of every turn with tools and in the specialist prompt, in place of the generic "separate modules, well
commented" wording that pulled against "the style of the existing code". A one-time stable-prompt change: the rule
is the same bytes in every turn of a kind afterwards.
"""

from __future__ import annotations

from engine.agents.prompts import prompts as P

CONVENTIONS_RULE = "conventions (naming, structure, comments); comments only where the code is not"
MODULES_RULE = "new modules only where the project splits that way"
OLD = ("Maintainable code: separate modules", "well commented", "modular, commented")


def test_answer_rules_and_working_method_carry_the_conventions_rule():
    assert CONVENTIONS_RULE in P.ANSWER_RULES and MODULES_RULE in P.ANSWER_RULES
    assert P.ANSWER_RULES.count(MODULES_RULE) == 1
    assert P.WORKING_METHOD.endswith(P.ANSWER_RULES)
    assert not any(old in P.ANSWER_RULES or old in P.WORKING_METHOD for old in OLD)


def test_specialist_prompt_carries_the_conventions_rule(tmp_path):
    for kwargs in ({}, {"installs": False}, {"domain": True}):
        prompt = P.build_specialist_prompt("Role.", tmp_path, **kwargs)
        assert prompt.endswith(MODULES_RULE + ".") and "matches the project's conventions" in prompt
        assert not any(old in prompt for old in OLD)


def test_the_rule_is_in_the_stable_part_of_coding_and_conversation_prompts(tmp_path):
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path, computer_access=False)
    for extra in ({}, {"coding_task": True}, {"coding_task": True, "lean": True}):
        parts = P.build_orchestrator_prompt(P.PromptContext(**base, **extra))
        assert parts.stable.count(MODULES_RULE) == 1 and MODULES_RULE not in parts.dynamic, extra
        assert not any(old in parts.stable for old in OLD)
    # A model without tools gets no working method, hence no rule (as before)
    assert MODULES_RULE not in P.build_orchestrator_prompt(P.PromptContext(**dict(base, model_has_tools=False))).stable
