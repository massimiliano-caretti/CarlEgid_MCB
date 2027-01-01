"""Context budget planner (P18), skills progressive disclosure (P19), provenance labels and precedence (P20)."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace

from engine.agents.loop import context_budget as cb
from engine.agents.prompts.prompts import (PRECEDENCE_LINE, PromptContext, build_orchestrator_prompt, labelled, memory_label,
                                   project_rules_label)
from engine.llm.context.context_builder import estimate_text_tokens
from engine.memory.skill_library import INLINE_SKILL_SIMILARITY, skills_prompt_section


def memory(i, score, content="x", kind="user", **extra):
    return {"id": f"m{i}", "name": f"mem{i}", "type": kind, "content": content, "score": score,
            "updated_at": "2026-09-12T10:00:00+00:00", **extra}


def candidate(key, source, text, score=None, min_score=0.0, tag=""):
    return cb.Candidate(key, source, text, score, min_score, tag=tag)


# --------------------------------------------------------------------------- #
# P18: budget math and planning
# --------------------------------------------------------------------------- #

def test_budget_scales_with_the_window_and_has_a_floor():
    assert cb.budget_tokens(32768) == 8192
    assert cb.budget_tokens(16384, 0.25) == 4096
    assert cb.budget_tokens(2048) == cb.MIN_BUDGET_TOKENS            # small windows: never below the floor
    assert cb.budget_tokens(0) == cb.MIN_BUDGET_TOKENS


def test_turn_kind_from_signals_and_action():
    assert cb.turn_kind(coding=True, action="answer") == cb.CODING
    assert cb.turn_kind(coding=False) == cb.CONVERSATION
    assert cb.turn_kind(coding=False, complex_task=True) == cb.RESEARCH
    assert cb.turn_kind(coding=False, deep=True) == cb.RESEARCH
    assert cb.turn_kind(coding=False, complex_task=True, action="answer") == cb.CONVERSATION
    assert cb.turn_kind(coding=False, action="research") == cb.RESEARCH
    assert cb.turn_kind(coding=False, action="Act outside") == cb.CONVERSATION
    assert cb.turn_kind(coding=False, action="unknown-class") == cb.CONVERSATION


def test_everything_fits_nothing_changes():
    items = [candidate("memory:0", cb.MEMORY, "likes tea", 0.6, 0.45),
             candidate("document:0", cb.DOCUMENT, "rent is 850 euros", 0.7, 0.62),
             candidate("repo_map", cb.REPO_MAP, "## Project map\nmain.py")]
    plan = cb.plan_context(items, 16384, cb.CODING, protected_tokens=500)
    assert not plan.dropped and not plan.shortened
    assert plan.kept == {c.key: c.text for c in items}
    assert plan.tokens_before == plan.tokens_after


def test_irrelevant_sources_are_skipped_by_kind():
    items = [candidate("repo_map", cb.REPO_MAP, "## Project map\nmain.py")]
    assert cb.plan_context(items, 16384, cb.CONVERSATION).dropped == {"repo_map": "kind"}
    # Coding turn: personal memories keep the two most relevant (plus the highly similar ones)
    personal = [candidate(f"memory:{i}", cb.MEMORY, "fact", score, 0.45, tag="user")
                for i, score in enumerate((0.5, 0.66, 0.6, 0.75, 0.55))]
    feedback = candidate("memory:9", cb.MEMORY, "use pytest", 0.46, 0.45, tag="feedback")
    plan = cb.plan_context(personal + [feedback], 16384, cb.CODING)
    assert set(plan.kept) == {"memory:1", "memory:3", "memory:9"}      # 0.75 (high) and 0.66 top two; feedback kept
    # The same memories in a conversation: all kept
    assert len(cb.plan_context(personal, 16384, cb.CONVERSATION).kept) == 5


def test_over_budget_drops_lowest_relevance_first_and_keeps_best_of_each_source():
    long = "word " * 700                                                  # ~1000 tokens each
    items = [candidate("memory:0", cb.MEMORY, long, 0.9, 0.45),
             candidate("memory:1", cb.MEMORY, long, 0.5, 0.45),
             candidate("memory:2", cb.MEMORY, long, 0.7, 0.45),
             candidate("document:0", cb.DOCUMENT, long, 0.63, 0.62)]     # barely relevant, but the only document
    plan = cb.plan_context(items, 8192, cb.CONVERSATION)                 # budget 2048
    assert plan.budget == 2048
    assert plan.dropped == {"memory:1": "budget", "memory:2": "budget"}
    assert set(plan.kept) == {"memory:0", "document:0"}
    assert plan.tokens_after <= plan.budget < plan.tokens_before


def test_then_long_items_are_shortened_but_code_blocks_never_cut():
    prose = "A sentence of the document. " * 300                            # ~2400 tokens
    code = "```python\n" + "x = 1\n" * 400 + "```"                          # ~700 tokens
    items = [candidate("document:0", cb.DOCUMENT, prose, 0.9, 0.62),
             candidate("skill_code:0", cb.SKILL_CODE, code, 0.9, 0.55)]
    plan = cb.plan_context(items, 8192, cb.RESEARCH)
    assert plan.text("skill_code:0") == code                               # whole
    assert plan.shortened == ["document:0"]
    assert plan.text("document:0").endswith(cb.SHORTENED_MARK) and plan.tokens_after <= plan.budget
    # Still too big after shortening (a huge code block): the whole item goes
    huge = "```python\n" + "y = 2\n" * 3000 + "```"
    plan = cb.plan_context([candidate("skill_code:0", cb.SKILL_CODE, huge, 0.9, 0.55),
                            candidate("memory:0", cb.MEMORY, "short fact", 0.5, 0.45)], 8192, cb.RESEARCH)
    assert plan.dropped == {"skill_code:0": "budget"} and plan.keeps("memory:0")


def test_protected_sections_only_count_and_the_candidates_keep_a_minimum():
    items = [candidate(f"memory:{i}", cb.MEMORY, "fact " * 100, 0.5 + i / 100, 0.45) for i in range(6)]
    plan = cb.plan_context(items, 8192, cb.CONVERSATION, protected_tokens=5000)   # protected alone exceed the budget
    kept_tokens = sum(estimate_text_tokens(text) for text in plan.kept.values())
    assert plan.kept and kept_tokens <= cb.MIN_CANDIDATE_TOKENS
    assert plan.keeps("memory:5")                                                  # the most relevant stays


def test_the_plan_is_deterministic():
    items = [candidate(f"memory:{i}", cb.MEMORY, "fact " * 200, 0.6, 0.45) for i in range(8)]
    plans = [cb.plan_context(list(items), 8192, cb.CONVERSATION) for _ in range(3)]
    assert plans[0].kept == plans[1].kept == plans[2].kept and plans[0].dropped == plans[2].dropped
    assert plans[0].keeps("memory:0")                                              # equal relevance: earlier ones stay


def test_shorten_cuts_at_a_line_end():
    text = "\n".join(f"line {i} " + "x" * 40 for i in range(100))
    short = cb.shorten(text, 200)
    assert short.endswith(cb.SHORTENED_MARK) and estimate_text_tokens(short) <= 200
    assert short[:-len(cb.SHORTENED_MARK)].split("\n")[-1].startswith("line ")


# --------------------------------------------------------------------------- #
# P19: skills progressive disclosure
# --------------------------------------------------------------------------- #

def skill(name, score, code="print('hi')", language="python"):
    return {"name": name, "description": f"does {name}", "language": language, "code": code,
            "file_path": f"/data/skills/{name}.py", "score": score}


def test_skills_listed_and_only_the_strong_best_match_inlined():
    skills = [skill("resize_images", 0.86, "def resize():\n    pass"), skill("rename_files", 0.8, "def rename(): pass")]
    section = skills_prompt_section(skills)
    assert "[skill library]" in section and "read_file" in section
    assert "- rename_files: does rename_files (file: /data/skills/rename_files.py)" in section
    assert section.count("```python") == 1 and "def resize()" in section and "def rename()" not in section
    weak = [skill("resize_images", INLINE_SKILL_SIMILARITY - 0.05)]
    assert "```" not in skills_prompt_section(weak) and "resize_images" in skills_prompt_section(weak)
    assert "```" not in skills_prompt_section([{**skills[0], "score": None}])     # no score: nothing inlined
    assert "```" not in skills_prompt_section(skills, inline=None)
    assert skills_prompt_section([]) == ""


def test_procedures_stay_short_text():
    steps = "1. Open the report. 2. Export it. " * 30
    section = skills_prompt_section([skill("weekly_report", 0.6, steps, language="procedure")])
    assert "(procedure, file:" in section and "```" not in section and len(section) < 600
    strong = skills_prompt_section([skill("weekly_report", 0.9, steps, language="procedure")])
    assert "### Best match: weekly_report (procedure)" in strong and "```" not in strong


# --------------------------------------------------------------------------- #
# P20: provenance labels and precedence
# --------------------------------------------------------------------------- #

def test_memory_labels():
    today = date(2026, 10, 7)
    assert memory_label(memory(1, 0.5), today) == "[memory, saved 2026-09-12]"
    assert memory_label(memory(1, 0.5, confirmed=0), today) == "[memory, saved 2026-09-12, unconfirmed]"
    assert memory_label(memory(1, 0.5, confirmed=1, review_at="2026-10-01"), today) == \
        "[memory, saved 2026-09-12, review overdue]"
    assert memory_label(memory(1, 0.5, review_at="2027-01-01"), today) == "[memory, saved 2026-09-12]"
    assert memory_label(memory(1, 0.5, review_at="not a date"), today) == "[memory, saved 2026-09-12]"
    assert memory_label({"name": "x"}) == "[memory]"                       # older rows without the new fields


def test_labelled_and_project_rules():
    assert labelled("## Title\nbody", "[x]") == "## Title [x]\nbody"
    assert labelled("plain text", "[x]") == "[x]\nplain text"
    assert labelled("", "[x]") == ""
    notes = "## Open code project: /p\nPython\n\n### Project notes (CarlEgid.md) - follow them\nuse pytest"
    assert project_rules_label(notes) == "[project rules: CarlEgid.md]"
    assert project_rules_label("## Open code project: /p") == "[project profile, detected]"


def prompt(**overrides):
    values = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace="/tmp/w", computer_access=True)
    values.update(overrides)
    return build_orchestrator_prompt(PromptContext(**values))


def test_prompt_carries_labels_and_one_precedence_line_in_the_turn_note():
    bare = prompt()
    assert PRECEDENCE_LINE not in bare.full                                  # nothing that could disagree
    parts = prompt(user_instructions="Always answer briefly.", relevant_memories=[memory(1, 0.6, confirmed=0)],
                   documents_section="## From the user's documents [local documents: a.pdf]\n[1] a.pdf (p. 1) — relevance 0.7\nx",
                   project_notes="## Open code project: /p\n\n### Project notes (CarlEgid.md) - follow them\nrules",
                   project_section="## Project: Alpha\nThis chat is part of the project 'Alpha'.",
                   conversation_summary="We discussed X.")
    assert parts.dynamic.count(PRECEDENCE_LINE) == 1 and PRECEDENCE_LINE not in parts.stable
    assert "## Standing instructions of the user [permanent instructions]" in parts.stable
    assert "## Open code project: /p [project rules: CarlEgid.md]" in parts.stable
    assert "## Project: Alpha [project instructions]" in parts.stable
    assert "[recalled from this chat]" in parts.stable
    assert "### mem1 [user] [memory, saved 2026-09-12, unconfirmed]" in parts.dynamic
    # The coding prompt stays shorter than the general one with the same sources
    coding = prompt(coding_task=True, user_instructions="Always answer briefly.")
    general = prompt(user_instructions="Always answer briefly.")
    assert len(coding.stable) < len(general.stable)


# --------------------------------------------------------------------------- #
# Wiring: the runner's budget helper
# --------------------------------------------------------------------------- #

def fake_runner(share=0.25, window=8192):
    from engine.agents.chat.turn_context import TurnContextMixin

    runner = TurnContextMixin()
    runner._services = SimpleNamespace(
        settings=SimpleNamespace(agent=SimpleNamespace(context_budget_share=share),
                                 memory=SimpleNamespace(min_similarity=0.45)),
        context_builder=SimpleNamespace(context_window=lambda model: window),
        memory_planner=SimpleNamespace(context_decisions=lambda: {}))
    return runner


def test_budget_helper_keeps_everything_when_it_fits_and_trims_when_not():
    from engine.knowledge.knowledge_index import SearchHit

    model = SimpleNamespace(name="m")
    memories = [memory(i, 0.5 + i / 20, "fact " * 20) for i in range(3)]
    skills = [skill("resize_images", 0.9, "def resize():\n    pass")]
    hits = [SearchHit(text="The rent is 850 euros.", path="/docs/lease.pdf", location="p. 2", score=0.7)]
    result = fake_runner()._budget_context(model, cb.CONVERSATION, memories, skills, hits, "", protected=["note"])
    assert result.memories == memories and result.skills == skills and result.inline_skill is skills[0]
    assert result.documents.startswith("## From the user's documents") and "[local documents: lease.pdf]" in result.documents
    assert "[1] /docs/lease.pdf (p. 2) — relevance 0.7" in result.documents     # the grounding check parses it
    big = [memory(i, 0.5 + i / 100, "fact " * 600) for i in range(6)]
    trimmed = fake_runner()._budget_context(model, cb.CONVERSATION, big, skills, hits, "", protected=[])
    assert len(trimmed.memories) < len(big) and trimmed.memories[-1]["name"] == "mem5"
    assert trimmed.documents                                                    # the only document stays
    off = fake_runner(share=0)._budget_context(model, cb.CONVERSATION, big, skills, hits, "", protected=[])
    assert off.memories == big                                                  # planner off: as before


def test_grounding_still_parses_the_labelled_documents_section():
    from engine.agents.chat.turn_context import documents_section
    from engine.knowledge.grounding import parse_excerpts
    from engine.knowledge.knowledge_index import SearchHit

    hits = [SearchHit(text="Rent 850.", path="/d/lease.pdf", location="p. 1", score=0.71)]
    excerpts = parse_excerpts([documents_section(hits)])
    assert len(excerpts) == 1 and excerpts[0].citation.startswith("/d/lease.pdf")


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_two_turns_through_the_chat_runner_with_budgeted_labelled_context(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.knowledge.knowledge_index import SearchHit
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, offline_runner

    runner, fake = offline_runner(services)
    stored = [memory(i, 0.5 + i / 100, ("Fact number %d about the user. " % i) * 60, kind="user") for i in range(6)]
    stored[5]["confirmed"] = 0

    async def search_memories(*args, **kwargs):
        return [dict(m) for m in stored]

    async def document_hits(*args, **kwargs):
        return [SearchHit(text="The lease says the rent is 850 euros per month.", path="/docs/lease.pdf",
                          location="p. 2", score=0.74)]

    services.long_term_memory.search = search_memories
    runner._relevant_document_hits = document_hits
    first = "What does my lease say about the monthly rent amount?"
    second = "And who should I pay it to each month?"

    async def scenario():
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=first, model=MODEL,
                                                                 language="en")))
        conversation_id = events1[0]["conversation"]["id"]
        calls_before = len(fake.calls)
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    for call in (fake.calls[0], fake.calls[calls_before]):
        text = "\n".join(str(m.get("content")) for m in call)
        assert text.count(PRECEDENCE_LINE) >= 1
        assert "[local documents: lease.pdf]" in text and "850 euros" in text
        assert "### mem5 [user] [memory, saved 2026-09-12, unconfirmed]" in text      # the most relevant stays
        assert "### mem0 " not in text                                                # over budget: least relevant out
    # Turn 2 carries turn 1 (its answer; the small window may archive the first request behind the session index)
    assert [m for m in fake.calls[calls_before] if m["role"] == "assistant"]
    assert second in fake.calls[calls_before][-1]["content"]
