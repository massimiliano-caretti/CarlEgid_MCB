"""
Reviewer effectiveness (engine/agents/review/reviewer.py, coordinator.py, levels.py, evidence_port.py), with fake
reviewer models:

  - the brief carries the project root, the exact test command of the turn (from the evidence), the file with the
    whole diff and the Conventions section of the knowledge file (<= 400 chars); without them the task reads as before;
  - a run_tests call on a target that does not exist is answered with the project's test files, nothing runs and the
    step is given back (AgentLoop.refund_step), at most agent.review_target_corrections times;
  - the review is skipped, with a card reason, when less than agent.review_min_budget_share of the turn's time budget
    is left;
  - maintainability findings (owner decision 9): low severity, never blocking, shown in the card, sent to a fix round
    only when the project's review guidelines ask for it; off = dropped; the role names the category only when on.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.review import levels
from engine.agents.review.evidence_port import TurnEvidence, collect_evidence, merge_verification
from engine.agents.review.findings import MAINTAINABILITY, parse_review
from engine.agents.review.reviewer import (MAX_CONVENTIONS_CHARS, AgentReviewSession, IndependentReviewer, ReviewInputs,
                                           brief_context, missing_target, project_test_files, review_task,
                                           reviewer_conventions, reviewer_role, target_checked)
from tests.unit.agents.review.test_review_layer import (GOOD_JSON, FakeLoop, FakeOllama, FakeSession, collect_events,
                                                        factory_for, fake_context, run)

MAINT_JSON = ('{"summary": "tidy", "findings": [{"severity": "medium", "category": "maintainability", '
              '"message": "average2 duplicates average", "evidence": "calc.py:3"}]}')
CLEAN_JSON = '{"summary": "fine", "findings": []}'


# --------------------------------------------------------------------------- #
# The brief
# --------------------------------------------------------------------------- #

def test_review_task_carries_the_project_facts_and_reads_as_before_without_them():
    plain = review_task(ReviewInputs("fix it", "+x"))
    assert "## Project" not in plain and "conventions" not in plain.lower()
    full = review_task(ReviewInputs("fix it", "+x", project_root="/work/proj", test_command="python -m pytest -q tests",
                                    diff_path="/ws/scripts/review_diff.patch",
                                    conventions="- f-strings everywhere\n- pathlib, never os.path"))
    assert "## Project\n- Project root: /work/proj" in full
    assert "- Test command of this turn: `python -m pytest -q tests`" in full
    assert "- The whole diff of the turn is in /ws/scripts/review_diff.patch" in full
    assert "## Project conventions [from the knowledge file, confirmed by the user]\n- f-strings everywhere" in full
    assert full.index("## Project\n") < full.index("## Changes of this turn") < full.index("## Project conventions")
    long = review_task(ReviewInputs("r", "+x", conventions="\n".join(f"- rule {n} is long enough" for n in range(60))))
    section = long.split("## Project conventions [from the knowledge file, confirmed by the user]\n", 1)[1]
    assert len(section.split("\nJudge the changes", 1)[0]) <= MAX_CONVENTIONS_CHARS


def test_reviewer_conventions_read_the_knowledge_file_whole_lines_within_the_cap(tmp_path):
    assert reviewer_conventions(None) == ("", "") and reviewer_conventions(tmp_path) == ("", "")   # no project, no file
    (tmp_path / ".carlegid").mkdir()
    rules = [f"- rule number {n}: keep the module style of the file you edit" for n in range(20)]
    (tmp_path / ".carlegid" / "knowledge.md").write_text(
        "# Engineering knowledge\n\n## Commands\n- pytest -q\n\n## Conventions\n" + "\n".join(rules) +
        "\n\n## Decisions\n- (none yet)\n", encoding="utf-8")
    digest, source = reviewer_conventions(tmp_path)
    assert source == "knowledge" and digest.startswith("- rule number 0") and len(digest) <= MAX_CONVENTIONS_CHARS
    assert all(line in rules for line in digest.splitlines())              # whole lines only, never a cut one
    assert "pytest" not in digest                                           # the Conventions section alone


def test_detected_conventions_fill_the_brief_when_the_knowledge_file_has_none(tmp_path):
    """engine/coding/knowledge/conventions_digest.py: the detector's bullets, capped, gated by agent.conventions_digest."""
    from engine.coding.knowledge import conventions_digest as cd
    from tests.unit.agents.specialists.test_curated_memory_team import python_repo

    cd.clear_cache()
    try:
        root = python_repo(tmp_path / "demo")
        detected, source = reviewer_conventions(root)
        assert source == "detected" and detected.startswith("- ") and len(detected) <= MAX_CONVENTIONS_CHARS
        assert cd.DIGEST_TITLE not in detected and "\n" in detected          # bullets only, several of them
        task = review_task(ReviewInputs("r", "+x", conventions=detected, conventions_source=source))
        assert "## Project conventions [detected on sample files of the project]\n- " in task
        # The knowledge file's own section wins over the detector
        (root / ".carlegid").mkdir()
        (root / ".carlegid" / "knowledge.md").write_text("# Engineering knowledge\n\n## Conventions\n- tabs, always\n",
                                                          encoding="utf-8")
        assert reviewer_conventions(root) == ("- tabs, always", "knowledge")
        (root / ".carlegid" / "knowledge.md").unlink()
        # Setting off: today's brief, byte for byte
        off = SimpleNamespace(agent=SimpleNamespace(conventions_digest=False))
        assert reviewer_conventions(root, off) == ("", "")
        context = SimpleNamespace(project_root=root, code_root=root)
        assert brief_context(context, None, "", off)["conventions"] == ""
        facts = brief_context(context, None, "")
        assert facts["conventions"] == detected and facts["conventions_source"] == "detected"
        assert "## Project conventions" not in review_task(ReviewInputs("r", "+x", **brief_context(context, None, "", off)))
    finally:
        cd.clear_cache()


def test_evidence_carries_the_exact_test_command():
    output = "Tests (pytest): ALL PASSED - 2 passed, 0 failed, 0 errors, 0 skipped\nCommand: python -m pytest -q tests/test_a.py"
    evidence = collect_evidence(FakeLoop(tool_log=[("run_tests", True)], outputs=[output]))
    assert evidence.test_command == "python -m pytest -q tests/test_a.py"
    assert collect_evidence(FakeLoop()).test_command == ""
    # The verification session's records win (they record run_tests too)
    from engine.coding.verification.evidence import EvidenceLog, RunRecord

    log = EvidenceLog()
    log.record(RunRecord(kind="test", source="impact", command="/venv/bin/python -m pytest -q tests/test_b.py",
                         framework="pytest", passed=["tests/test_b.py::test_x"], exit_code=0))
    merged = TurnEvidence()
    merge_verification(merged, SimpleNamespace(evidence=log))
    assert merged.test_command == "/venv/bin/python -m pytest -q tests/test_b.py" and merged.test_runs


def test_brief_context_writes_the_diff_where_the_reviewer_can_read_it(tmp_path):
    context = SimpleNamespace(project_root=tmp_path, code_root=tmp_path, workspace=tmp_path / "ws")
    facts = brief_context(context, TurnEvidence(test_command="pytest -q"), "--- a/x\n+++ b/x\n+1\n")
    assert facts["project_root"] == str(tmp_path) and facts["test_command"] == "pytest -q"
    assert facts["diff_path"] == str(tmp_path / "ws" / "scripts" / "review_diff.patch")
    assert (tmp_path / "ws" / "scripts" / "review_diff.patch").read_text(encoding="utf-8") == "--- a/x\n+++ b/x\n+1\n"
    assert facts["conventions"] == ""
    # No workspace (API callers, tests): the brief does without, nothing raises
    bare = brief_context(SimpleNamespace(project_root=None, code_root=tmp_path), None, "+x")
    assert bare["diff_path"] == "" and bare["test_command"] == "" and bare["project_root"] == str(tmp_path)


# --------------------------------------------------------------------------- #
# Budget
# --------------------------------------------------------------------------- #

def test_low_budget_reason_and_the_setting():
    assert levels.low_budget_reason(None, 0.25) == ""
    assert levels.low_budget_reason((900.0, 1000.0), 0.25) == ""
    assert levels.low_budget_reason((100.0, 1000.0), 0.0) == ""                    # 0 = never for the time left
    reason = levels.low_budget_reason((100.0, 1000.0), 0.25)
    assert "less than 25%" in str(reason) and "100 s of 1000 s" in str(reason) and reason.key
    assert levels.min_budget_share(None) == 0.25
    assert levels.min_budget_share(SimpleNamespace(agent=SimpleNamespace(review_min_budget_share=2))) == 1.0
    assert levels.min_budget_share(SimpleNamespace(agent=SimpleNamespace(review_min_budget_share="x"))) == 0.25
    loop = FakeLoop()
    assert levels.budget_left(loop) is None
    loop.strategy_budget = SimpleNamespace(budget_s=600.0, remaining=lambda: 120.0)
    assert levels.budget_left(loop) == (120.0, 600.0)
    loop.strategy_budget = SimpleNamespace(budget_s=0, remaining=lambda: 0.0)       # no budget known
    assert levels.budget_left(loop) is None


def test_review_is_skipped_with_a_card_reason_when_little_budget_is_left(tmp_path):
    from engine.agents.review.card import build_card
    from engine.agents.review.coordinator import review_coding_turn

    async def clean_verify(*args, **kwargs):
        return []

    events = []
    emit = run(collect_events(events))
    loop = FakeLoop()
    loop.strategy_budget = SimpleNamespace(budget_s=1000.0, remaining=lambda: 100.0)
    factory = factory_for(FakeSession([GOOD_JSON]))
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="standard", emit=emit, verify=clean_verify, session_factory=factory,
                                     diff_fn=lambda ctx: "+x"))
    assert factory.created == [] and outcome.findings == [] and loop.runs == 0
    assert any("less than 25%" in str(reason) for reason in outcome.skipped)
    card = build_card(level="standard", evidence=outcome.evidence, skipped=outcome.skipped)
    assert any("less than 25%" in row["text"] for row in card["skipped"])
    # Enough budget left: the review runs as usual
    loop = FakeLoop()
    loop.strategy_budget = SimpleNamespace(budget_s=1000.0, remaining=lambda: 400.0)
    factory = factory_for(FakeSession([GOOD_JSON]))
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="standard", emit=emit, verify=clean_verify, session_factory=factory,
                                     diff_fn=lambda ctx: "+x"))
    assert factory.created == [8] and outcome.findings


# --------------------------------------------------------------------------- #
# run_tests on a target that does not exist
# --------------------------------------------------------------------------- #

def test_missing_target_and_the_listing_of_test_files(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "util_test.go").write_text("", encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "x.test.js").write_text("", encoding="utf-8")
    assert missing_target("tests/test_missing.py", tmp_path)
    assert missing_target("tests/test_missing.py::test_x", tmp_path)
    assert missing_target(str(tmp_path / "nope.py"), tmp_path)
    assert not missing_target("tests/test_a.py::test_a", tmp_path) and not missing_target("tests", tmp_path)
    for name in ("", ".", "./pkg/...", "test_login", "tests/*.py", "my_filter"):       # not a path: the runner decides
        assert not missing_target(name, tmp_path)
    assert project_test_files(tmp_path) == ["src/util_test.go", "tests/test_a.py"]            # never node_modules


def test_wrong_target_is_answered_and_refunded_at_most_twice(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    ran = []

    class Tool:
        name = "run_tests"

        async def run(self, arguments, context):
            ran.append(arguments)
            return SimpleNamespace(output="Tests (pytest): ALL PASSED - 1 passed, 0 failed, 0 errors, 0 skipped", ok=True)

    settings = SimpleNamespace(agent=SimpleNamespace(review_target_corrections=2))
    session = AgentReviewSession(SimpleNamespace(services=SimpleNamespace(settings=settings)),
                                 SimpleNamespace(name="m"), steps=4, seed=1)
    refunds = []
    session._loop = SimpleNamespace(refund_step=lambda: refunds.append(1))
    tool = target_checked(Tool(), session)
    context = SimpleNamespace(code_root=tmp_path)
    first = run(tool.run({"target": "tests/test_missing.py"}, context))
    assert not first.ok and "does not exist" in first.output and "tests/test_a.py" in first.output
    assert "did not use a review step" in first.output and ran == [] and len(refunds) == 1
    good = run(tool.run({"target": "tests/test_a.py::test_a"}, context))
    assert good.ok and ran == [{"target": "tests/test_a.py::test_a"}]
    second = run(tool.run({"target": "tests/other_missing.py"}, context))
    assert not second.ok and len(refunds) == 2
    third = run(tool.run({"target": "tests/third_missing.py"}, context))              # over the cap: the runner answers
    assert third.ok and len(ran) == 2 and len(refunds) == 2
    # 0 = as before: never intercepted
    settings.agent.review_target_corrections = 0
    fresh = AgentReviewSession(SimpleNamespace(services=SimpleNamespace(settings=settings)), SimpleNamespace(name="m"), 4, 1)
    assert run(target_checked(Tool(), fresh).run({"target": "tests/test_missing.py"}, context)).ok


class ScriptedOllama(FakeOllama):
    """First step: run_tests on a target that does not exist; second: read_file; third: the JSON review."""

    def __init__(self):
        super().__init__()
        self.script = [
            {"content": "", "tool_calls": [{"function": {"name": "run_tests", "arguments": {"target": "tests/test_nope.py"}}}]},
            {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "calc.py"}}}]},
            {"content": GOOD_JSON},
        ]


def test_reviewer_session_gives_the_wrong_target_step_back(services, tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.llm.context.context_builder import ContextBuilder
    from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner
    from engine.tools.framework.base import ToolContext

    fake = ScriptedOllama()
    services.ollama = fake
    services.context_builder = ContextBuilder(16384)
    planner = MemoryPlanner(fake, 16384)

    async def no_gpu():
        return GpuMemory()
    planner.gpu = no_gpu
    services.memory_planner = planner
    services.settings.agent.first_token_warning_s = 0
    (tmp_path / "calc.py").write_text("def div(a, b):\n    return a / b\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_calc.py").write_text("def test_div():\n    assert True\n", encoding="utf-8")

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="coder:30b", services=services, emit=emit,
                          project_root=tmp_path)
    model = ModelInfo(name="coder:30b", capabilities=["tools"], context_length=16384)
    sessions = []

    async def factory(steps):
        sessions.append(AgentReviewSession(context, model, steps, seed=7))
        return sessions[-1]

    # Two steps: the wrong target would have used one of them and the verdict would never have come
    result = run(IndependentReviewer(factory).review(ReviewInputs("Add div", "+def div(a, b): return a / b"), steps=2))
    assert result.readable and len(result.findings) == 2
    assert len(fake.requests) == 3 and sessions[0]._loop.refunded_steps == 1 and sessions[0]._corrections == 1
    tool_results = [m["content"] for m in fake.requests[1]["messages"] if m.get("role") == "tool"]
    assert any("does not exist" in text and "tests/test_calc.py" in text for text in tool_results)
    assert "maintainability" in fake.requests[0]["messages"][0]["content"]       # the role names the category (default on)


# --------------------------------------------------------------------------- #
# Maintainability (owner decision 9)
# --------------------------------------------------------------------------- #

def test_maintainability_findings_are_low_never_blocking_and_dropped_when_off():
    parsed = parse_review(MAINT_JSON)
    [finding] = parsed.findings
    assert finding.category == MAINTAINABILITY and finding.severity == "low" and not finding.blocking
    aliases = parse_review('{"findings": [{"severity": "high", "category": "dead_code", "message": "unused helper", '
                           '"evidence": "a.py:9"}, {"severity": "low", "category": "naming", "message": "rename", '
                           '"evidence": "a.py:1"}]}')
    assert [f.category for f in aliases.findings] == [MAINTAINABILITY] and aliases.dropped == 1   # style still dropped
    off = parse_review(MAINT_JSON, maintainability=False)
    assert off.findings == [] and off.dropped == 1
    assert "maintainability" in reviewer_role(True) and "|maintainability" in reviewer_role(True)
    assert "maintainability" not in reviewer_role(False) and "{maintainability" not in reviewer_role(False)
    assert "{maintainability" not in reviewer_role(True)


def test_maintainability_goes_to_a_fix_round_only_when_the_guidelines_ask(tmp_path):
    from engine.agents.review.coordinator import review_coding_turn

    async def clean_verify(*args, **kwargs):
        return []

    (tmp_path / "calc.py").write_text("def average(v):\n    return sum(v) / len(v)\n\n\ndef average2(v):\n    return sum(v) / len(v)\n",
                                      encoding="utf-8")
    diff = "--- a/calc.py\n+++ b/calc.py\n@@ -1 +1,4 @@\n+def average2(v):\n+    return sum(v) / len(v)\n"
    emit = run(collect_events([]))
    loop = FakeLoop()
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="add average2", final_text="done",
                                     model_name="m", level="standard", emit=emit, verify=clean_verify,
                                     session_factory=factory_for(FakeSession([MAINT_JSON])), diff_fn=lambda ctx: diff))
    assert loop.runs == 0 and outcome.rounds == 0 and outcome.sent_to_fix == set()      # card only
    [finding] = outcome.findings
    assert finding.category == MAINTAINABILITY and finding.severity == "low" and not finding.blocking
    # The project's review guidelines ask for it: a fix round like a blocking finding
    (tmp_path / "CarlEgid.md").write_text("# Proj\n\n## Review guidelines\nFix maintainability findings too.\n",
                                          encoding="utf-8")
    loop = FakeLoop()
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="add average2", final_text="done",
                                     model_name="m", level="standard", emit=emit, verify=clean_verify,
                                     session_factory=factory_for(FakeSession([MAINT_JSON, CLEAN_JSON])),
                                     diff_fn=lambda ctx: diff))
    assert loop.runs == 1 and outcome.rounds == 1 and "[low] average2 duplicates average (calc.py:3)" in loop.notes[0]
    assert outcome.sent_to_fix == {0}
    # Off: the finding is not even kept
    context = fake_context(tmp_path)
    context.services.settings = SimpleNamespace(agent=SimpleNamespace(review_maintainability=False))
    loop = FakeLoop()
    outcome = run(review_coding_turn(loop, context, user_text="add average2", final_text="done", model_name="m",
                                     level="standard", emit=emit, verify=clean_verify,
                                     session_factory=factory_for(FakeSession([MAINT_JSON])), diff_fn=lambda ctx: diff))
    assert loop.runs == 0 and outcome.findings == []


def test_review_task_and_evidence_are_unchanged_by_default_fields():
    assert review_task(ReviewInputs("r", "d")) == review_task(ReviewInputs("r", "d", project_root="", test_command="",
                                                                            diff_path="", conventions=""))
    assert "test_command" in TurnEvidence().to_dict() and asyncio.iscoroutinefunction(IndependentReviewer.review)
