"""
The coding method of the stable prompt (engine/agents/prompts/prompts.py CODING_MODE): project tests go in the
project's tests folder, never in outputs/ or the chat working folder (the generic working method's "save elsewhere in
outputs/" rule stays for non-coding turns); the text is fixed, so two coding turns of a chat send the same bytes.
"""

from __future__ import annotations

from engine.agents.prompts import prompts as P


def test_coding_mode_sends_project_tests_to_the_tests_folder(tmp_path):
    step = next(line for line in P.CODING_MODE.splitlines() if line.startswith("4. BUG:"))
    assert "Tests you write for the project go in" in P.CODING_MODE and step.startswith("4. BUG: reproduce")
    assert "never in outputs/ or the chat working folder" in P.CODING_MODE
    assert "create the file in outputs/" in P.WORKING_METHOD and "create the file in outputs/" not in P.CODING_MODE
    assert "outputs/" not in P.LEAN_CODING_MODE                       # lean has no outputs/ rule at all: nothing to counter

    def context(coding_task=True):
        return P.PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path,
                               computer_access=True, coding_task=coding_task)

    first, second = P.build_orchestrator_prompt(context()), P.build_orchestrator_prompt(context())
    assert first.stable == second.stable and "never in outputs/ or the chat working folder" in first.stable
    assert "never in outputs/ or the chat working folder" not in P.build_orchestrator_prompt(context(coding_task=False)).stable
