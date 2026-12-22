"""
The context ring's panel (interface/js/components/context_panel.js) reads the context_usage stream event:

  - before every call of the main model the event carries `breakdown` (engine/agents/chat/context_usage.py
    parts_of): every part of PARTS, adding up exactly to `used` (the same estimate the ring always showed), with the
    model and the room kept for the answer; tool results are a part of their own;
  - the event after the call stays the model's own count (`measured`) without a split (the interface scales the
    estimate's split to it);
  - parts_of never reads more than the text: its parts equal the request's estimate on mixed scripts and images.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat import context_usage
from engine.core import stream_event_types
from engine.llm.context.context_builder import TURN_NOTE_LABEL, estimate_tokens


def test_parts_add_up_to_the_estimate_on_any_text():
    messages = [
        {"role": "system", "content": "Sei CarlEgid. Perché? città\n\n## Long-term memory index\n- 猫が好き\n\n## Ambiente\nLinux"},
        {"role": "user", "content": "guarda questa foto", "images": ["", ""]},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}],
         "thinking": "lo leggo prima"},
        {"role": "tool", "content": "def f():\n    return 'ü' * 3\n" * 40},
        {"role": "user", "content": f"e adesso?\n\n{TURN_NOTE_LABEL}\n## Time orientation\nnow\n## From the user's documents\n[1] x"},
    ]
    parts = context_usage.parts_of(messages, 321)
    assert list(parts) == list(context_usage.PARTS)
    assert sum(parts.values()) == sum(estimate_tokens(m) for m in messages) + 321
    assert parts["tools"] == 321 and parts["tool_results"] == estimate_tokens(messages[3])
    assert parts["memories"] > 0 and parts["documents"] > 0 and parts["turn_context"] > 0
    assert context_usage.parts_of([], 0) == {name: 0 for name in context_usage.PARTS}


def test_the_event_spec_declares_the_split_as_optional():
    spec = stream_event_types.EVENTS["context_usage"]
    assert {"breakdown", "reserve", "model", "measured"} <= set(spec.payload.__optional_keys__)
    assert spec.payload.__required_keys__ == {"used", "window"}                   # old clients keep working
    schema = stream_event_types.payload_schema("context_usage")
    assert schema["properties"]["breakdown"] == {"type": "object"} and schema["required"] == ["type", "used", "window"]


def test_every_estimate_before_a_call_carries_its_split(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import MODEL, new_chat, setup
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project, runner, fake, _ = setup(services, tmp_path, monkeypatch)
    conversation = new_chat(services, project)
    read = {"function": {"name": "read_file", "arguments": {"path": "calc.py"}}}
    fake.scripts = [{"message": {"content": "", "tool_calls": [read]}, "done": True},
                    {"message": {"content": "It returns the mean."}, "done": True}]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="read calc.py and tell me what average does", model=MODEL,
        language="en", verification="light"))))
    usage = [event for event in events if event["type"] == "context_usage"]
    estimates = [event for event in usage if not event.get("measured")]
    assert len(estimates) >= 2
    for event in estimates:
        assert set(event["breakdown"]) == set(context_usage.PARTS)
        assert sum(event["breakdown"].values()) == event["used"]                   # the split adds up exactly
        assert event["model"] == MODEL and 0 < event["reserve"] < event["window"]
    assert estimates[-1]["breakdown"]["tool_results"] > 0                         # the step after read_file
    assert all("breakdown" not in event for event in usage if event.get("measured"))
