"""What a coding turn no longer carries (agent.coding_no_personal_context, agent.coding_short_method)."""

from pathlib import Path

from engine.agents.loop import context_budget
from engine.agents.prompts.prompt_snapshot import PromptSnapshots
from engine.agents.prompts.prompts import (CODING_MODE, LEAN_CODING_MODE, PromptContext, build_orchestrator_prompt)


def _context(**fields):
    return PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace=Path("/w"),
                         computer_access=True, memory_index="- [user] guitar - videos", location_summary="Trieste",
                         available_models=["other"], coding_task=True, **fields)


def test_personal_context_leaves_the_coding_prompt():
    full = build_orchestrator_prompt(_context())
    assert "guitar" in full.stable and "Trieste" in full.dynamic
    clean = build_orchestrator_prompt(_context(no_personal_context=True))
    assert "guitar" not in clean.stable and "Trieste" not in clean.full and "## Time orientation\n- Now:" in clean.dynamic


def test_a_chat_turn_keeps_them_whatever_the_switch():
    parts = build_orchestrator_prompt(PromptContext(
        model_name="m", model_has_vision=False, model_has_tools=True, workspace=Path("/w"), computer_access=True,
        memory_index="- [user] guitar - videos", location_summary="Trieste", no_personal_context=True,
        short_coding_method=True))
    assert "guitar" in parts.stable and "Trieste" in parts.dynamic and "personal assistant" in parts.stable


def test_short_method_replaces_the_long_one_and_keeps_fragment_and_examples():
    stable = build_orchestrator_prompt(_context(short_coding_method=True, few_shot="EXAMPLES", coding_fragment="FRAG")).stable
    assert LEAN_CODING_MODE in stable and CODING_MODE not in stable and "EXAMPLES" in stable and "FRAG" in stable
    assert "personal assistant" not in stable and "ask_model" not in stable and "SECURITY" in stable
    assert "## Memory" not in stable and "find_tools enables it" in stable


def test_lean_profile_is_untouched_by_the_short_method():
    plain = build_orchestrator_prompt(_context(lean=True)).stable
    assert build_orchestrator_prompt(_context(lean=True, short_coding_method=True)).stable == plain


def test_snapshot_adds_no_delta_of_the_hidden_index():
    snapshots = PromptSnapshots()
    first = _context(no_personal_context=True)
    snapshots.resolve(("c", "m"), first, build_orchestrator_prompt)
    later = _context(no_personal_context=True)
    later.memory_index = "- [user] piano - lessons"
    resolution = snapshots.resolve(("c", "m"), later, build_orchestrator_prompt)
    assert not resolution.updates and not resolution.refreshed


def test_memory_floor_keeps_only_similar_memories():
    candidates = [context_budget.Candidate("memory:0", context_budget.MEMORY, "a", 0.8, tag="project"),
                  context_budget.Candidate("memory:1", context_budget.MEMORY, "b", 0.6, tag="project"),
                  context_budget.Candidate("memory:2", context_budget.MEMORY, "d", 0.5, tag="feedback"),
                  context_budget.Candidate("skill:0", context_budget.SKILL, "c", 0.6)]
    plan = context_budget.plan_context(candidates, 8192, context_budget.CODING, memory_floor=context_budget.HIGH_SIMILARITY)
    assert sorted(plan.kept) == ["memory:0", "memory:2", "skill:0"]
    assert len(context_budget.plan_context(candidates, 8192, context_budget.CODING).kept) == 4


def test_one_plan_rewrites_both_plan_lines():
    from engine.agents.prompts.prompts import without_plan_step
    assert "update_working_memory" not in without_plan_step(build_orchestrator_prompt(_context()).stable).split("## Memory")[0]


def test_a_coding_turn_gets_the_to_do_list_only_when_asked(monkeypatch):
    """Night trial 2026-12-20: the first prompt of a refactor task carried ~3,000 characters of the owner's to-do items
    (engine/agents/chat/turn_phases/context.py passes unsolicited=False under agent.coding_no_personal_context)."""
    from types import SimpleNamespace

    import engine.memory.user_actions as user_actions
    from engine.agents.chat.request import ChatTurnRequest
    from engine.agents.chat.turn_context import TurnContextMixin

    seen = []
    monkeypatch.setattr(user_actions, "turn_note",
                        lambda services, user_id, text, first_turn, restricted=False: seen.append(first_turn) or "")
    runner, request = SimpleNamespace(_services=None), ChatTurnRequest(conversation_id="c")
    TurnContextMixin._user_actions_note(runner, request, {}, "fix the parser", None)
    TurnContextMixin._user_actions_note(runner, request, {}, "fix the parser", None, unsolicited=False)
    assert seen == [True, False]           # a chat's first turn: the reminder; a coding turn: only "what's left?"
