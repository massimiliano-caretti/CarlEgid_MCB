"""The long-chat opening bench (bench/latency/chat_view_long.py, PERF-7): its pure parts, without a browser."""

from __future__ import annotations

from bench.latency import chat_view_long as bench


def test_the_synthetic_chat_has_every_kind_of_turn_and_ends_with_an_answer():
    messages = bench.synthetic_messages(1000)
    assert 990 <= len(messages) <= 1000 and messages[-1]["role"] == "assistant"
    assert len({message["id"] for message in messages}) == len(messages)
    tools = {call["name"] for message in messages for call in message["tool_calls"]}
    assert tools == {"edit_file", "run_shell", "write_file"}
    answered = {message["tool_call_id"] for message in messages if message["role"] == "tool"}
    assert answered == {call["id"] for message in messages for call in message["tool_calls"]}
    text = "\n".join(message["content"] for message in messages)
    assert "```python" in text and "```javascript" in text and "| name |" in text and "## Overview" in text
    assert len({message["created_at"][:10] for message in messages}) > 20          # many days: day lines
    assert bench.conversation(120)["messages"] == bench.synthetic_messages(120)


def test_the_profile_summary_counts_self_and_total_time_per_function():
    node = lambda i, name, children=(): {"id": i, "callFrame": {"functionName": name, "url": "http://x/js/a.js",  # noqa: E731
                                                                "lineNumber": i}, "children": list(children)}
    profile = {"nodes": [node(1, "(root)", [2]), node(2, "outer", [3]), node(3, "inner")],
               "samples": [2, 3, 3], "timeDeltas": [0, 1000, 2000]}
    summary = bench._top_functions(profile)
    own = dict(summary["self_ms"])
    total = dict(summary["total_ms"])
    assert own == {"outer a.js:3": 1.0, "inner a.js:4": 2.0}
    assert total["outer a.js:3"] == 3.0 and total["inner a.js:4"] == 2.0
