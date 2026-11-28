"""Claude Code's per-request attribution line never reaches the local model (engine/api/compat/anthropic.py): at the
head of the system prompt it changed at every step, so the prompt cache was never reused."""

from engine.api.compat.anthropic import system_text

LINE = "x-anthropic-billing-header: cc_version=2.1.332.a1b; cc_entrypoint=cli; cch=9f3e2;"


def test_the_attribution_block_and_line_are_dropped_the_rest_kept():
    blocks = [{"type": "text", "text": LINE}, {"type": "text", "text": "You are Claude Code."},
              {"type": "text", "text": "Rules."}]
    assert system_text(blocks) == "You are Claude Code.\n\nRules."
    assert system_text(f"{LINE}\nYou are Claude Code.") == "You are Claude Code."
    other = LINE.replace("cch=9f3e2", "cch=11111")
    assert system_text([{"type": "text", "text": other}, *blocks[1:]]) == system_text(blocks)   # same prefix
    assert system_text("plain prompt") == "plain prompt" and system_text(None) == ""
