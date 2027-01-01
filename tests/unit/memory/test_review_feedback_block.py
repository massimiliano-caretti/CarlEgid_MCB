"""Review r8: learned rules with backslashes (Windows paths, regex) must replace the old block verbatim."""

from engine.memory.feedback_learner import BLOCK_END, BLOCK_START, replace_block


def test_rules_with_backslashes_replace_the_existing_block_verbatim():
    first = replace_block("# My rules\n- be brief\n", ["Old rule."])
    rules = [r"Save the files in C:\Users\anna\Documents.", r"Match digits with \d+ and refer to \1 groups."]
    updated = replace_block(first, rules)
    assert updated.count(BLOCK_START) == 1 and updated.count(BLOCK_END) == 1
    assert "Old rule." not in updated
    for rule in rules:
        assert f"- {rule}" in updated
    assert updated.startswith("# My rules\n- be brief")
