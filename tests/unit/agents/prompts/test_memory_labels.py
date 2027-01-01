"""
The memories section of the prompt (engine/agents/prompts/prompts.py, memory.labelled_types; the fix of 2026-10-15):
"[user]" read as "said by the user"; with the setting on the type is given in words. Off = the section as before.
"""

from __future__ import annotations

from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt, memories_section

MEMORY = {"name": "home-city", "type": "user", "content": "The user lives in Turin.", "confirmed": 0,
          "updated_at": "2026-10-12T10:00:00"}


def test_the_labels_are_words_only_when_asked():
    plain = memories_section([MEMORY])
    assert "### home-city [user] [memory, saved 2026-10-12, unconfirmed]" in plain
    labelled = memories_section([MEMORY, {**MEMORY, "name": "short", "type": "feedback"}], labelled=True)
    assert "### home-city [about the user] [memory" in labelled and "[user]" not in labelled
    assert "### short [how the user wants you to work]" in labelled


def test_the_rendered_prompt_follows_the_setting_and_is_unchanged_by_default():
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=None, computer_access=True,
                relevant_memories=[MEMORY])
    before = build_orchestrator_prompt(PromptContext(**base))
    assert "[user]" in before.dynamic and "[about the user]" not in before.dynamic
    after = build_orchestrator_prompt(PromptContext(**base, labelled_memory_types=True))
    assert "[about the user]" in after.dynamic and "[user]" not in after.dynamic
    assert after.stable == before.stable
