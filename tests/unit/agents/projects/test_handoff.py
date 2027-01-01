"""PC-7.2: the hand-off contract between the coordinator and the roles."""

from engine.agents.projects.handoff import Budget, Evidence, RoleResult, TaskBrief


def test_a_brief_renders_every_part_and_round_trips():
    brief = TaskBrief(task_id="t2", project_id="p1", role="tester", goal="Check the parser",
                      snapshot="abc123", files=["src/parser/"], tools=["run_tests"],
                      budget=Budget(seconds=600, tokens=20000, attempts=2), success=["tests pass"],
                      context="t1: parser written")
    text = brief.render()
    for part in ("role: tester", "Check the parser", "abc123", "src/parser/", "run_tests", "600 s",
                 "20000 tokens", "2 attempt(s)", "1. tests pass", "t1: parser written", "handoff-result"):
        assert part in text
    assert TaskBrief.from_dict(brief.to_dict()) == brief
    assert TaskBrief.from_dict({"task_id": "x", "project_id": "p", "role": "r", "goal": "g", "extra": 1}).budget \
        == Budget()


def test_the_last_result_block_is_read():
    text = ("work...\n```handoff-result\n{\"status\": \"failed\"}\n```\nmore\n```handoff-result\n"
            "{\"status\": \"done\", \"summary\": \"ok\", \"evidence\": [{\"kind\": \"test\", \"text\": \"3 passed\"}],"
            " \"checked_snapshot\": \"abc\"}\n```")
    result = RoleResult.from_text(text)
    assert result.status == "done" and result.evidence == [Evidence("test", "3 passed")]
    assert result.checked_snapshot == "abc" and RoleResult.from_dict(result.to_dict()) == result


def test_no_block_or_no_evidence_is_never_done():
    assert RoleResult.from_text("All done, trust me").status == "unclear"
    assert RoleResult.from_text("All done, trust me").summary == "All done, trust me"
    assert RoleResult.from_text("```handoff-result\n{not json\n```").status == "unclear"
    assert RoleResult.from_dict({"status": "done"}).status == "unclear"
    assert RoleResult.from_dict({"status": "nonsense"}).status == "unclear"
    assert RoleResult.from_dict({"status": "blocked", "blockers": ["needs the API key"]}).status == "blocked"
