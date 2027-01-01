"""
UNS-13 through the real ChatRunner (the scripted model and offline services of test_turn_characterisation.py):

  - preserve reasoning off (the default): no history message carries a "thinking" field, as before; on: the earlier
    answer goes back with its saved reasoning (and the window counts its tokens);
  - the owner's base instructions of the model: absent = no section; saved = one section in the stable prompt, the
    same bytes on the next turn (the prompt cache holds);
  - agent.family_sampling_chat: off = the options of every request unchanged; on = the card's keys added, the
    profile's never replaced.
"""

from __future__ import annotations

import asyncio
import json

from engine.agents.chat.runner import ChatRunner
from engine.llm.catalogue import family_chat_sampling
from engine.llm.catalogue.model_overrides import SYSTEM_PROMPT, overrides_for
from engine.llm.context.context_builder.tokens import estimate_tokens
from tests.unit.agents.chat.test_turn_characterisation import (MODEL, drain, offline, request, system_prompts,
                                                               text)

REASONED = [{"message": {"thinking": "The user greets: answer kindly.", "content": ""}, "done": False},
            text("Hello! How can I help?")]


def two_turns(services, preserve: bool, scripts=None):
    model = offline(services, scripts or [REASONED, [text("Paris.")]])
    runner = ChatRunner(services)

    async def run():
        before = {chat["id"] for chat in services.conversations.list_conversations()}
        await drain(runner.stream_turn(request(message="Hi there", preserve_reasoning=preserve)))
        conversation = next(chat["id"] for chat in services.conversations.list_conversations() if chat["id"] not in before)
        await drain(runner.stream_turn(request(conversation_id=conversation, message="Capital of France?",
                                               preserve_reasoning=preserve)))
        await asyncio.gather(*runner._background, return_exceptions=True)

    asyncio.run(run())
    return model


def history_messages(model):
    return [message for req in model.requests for message in req["messages"] if message.get("role") == "assistant"]


def test_preserve_reasoning_off_strips_and_on_keeps_it(services):
    off = two_turns(services, preserve=False)
    assert history_messages(off) and not any("thinking" in message for message in history_messages(off))

    on = two_turns(services, preserve=True)
    kept = [message for message in history_messages(on) if message.get("thinking")]
    assert kept and kept[0]["thinking"] == "The user greets: answer kindly."
    assert kept[0]["content"] == "Hello! How can I help?"
    plain = {"role": "assistant", "content": kept[0]["content"]}
    assert estimate_tokens(kept[0]) > estimate_tokens(plain)              # the window counts the reasoning


def test_the_owner_base_instructions_join_the_stable_prompt(services):
    plain = two_turns(services, preserve=False, scripts=[[text("One.")], [text("Two.")]])
    assert not any("Instructions for this model" in prompt for prompt in system_prompts(plain))

    overrides_for(services.settings).save(MODEL, SYSTEM_PROMPT, "Always answer in one short sentence.")
    model = two_turns(services, preserve=False, scripts=[[text("One.")], [text("Two.")]])
    prompts = system_prompts(model)
    assert prompts and all("Always answer in one short sentence." in prompt for prompt in prompts)
    first, second = (prompt.split("\n\n# Turn note", 1)[0] for prompt in prompts[:2])
    assert first == second                                                 # the stable part: byte-identical


def test_family_chat_sampling_off_sends_the_same_options_and_on_fills_gaps(services, monkeypatch):
    monkeypatch.setattr(family_chat_sampling, "card_sampling",
                        lambda model, think: ({"top_k": 33, "temperature": 9.0}, "test row"))

    def recorded(setting):
        services.settings.agent.family_sampling_chat = setting
        model = offline(services, [[text("One.")]])
        sent = []
        stream = model.chat_stream

        def recording(model_name, messages, tools=None, think=None, options=None, **kwargs):
            sent.append(json.loads(json.dumps(options or {})))
            return stream(model_name, messages, tools=tools, think=think, options=options, **kwargs)

        services.ollama.chat_stream = recording
        asyncio.run(drain(ChatRunner(services).stream_turn(request(message="Hi", profile="precise"))))
        return sent

    off = recorded("off")
    on = recorded("on")
    assert off and all("top_k" not in options or options["top_k"] != 33 for options in off)
    assert on and on[0].get("top_k") == 33
    # the behaviour profile's temperature (precise: 0.2) is never replaced by the card's
    assert on[0].get("temperature") == off[0].get("temperature") == 0.2


def test_the_builder_keeps_a_saved_or_inline_reasoning_only_when_asked():
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.llm.context.context_builder.builder import ContextBuilder

    model = ModelInfo(name="m", capabilities=["tools"])
    saved = {"role": "assistant", "content": "Answer.", "thinking": " Why. "}
    inline = {"role": "assistant", "content": "<think>Inline why.</think>\n\nAnswer."}
    called = {"role": "assistant", "content": "", "thinking": "Call it.", "tool_calls": [{"name": "t", "arguments": {}}]}
    assert ContextBuilder._convert_assistant(saved, model) == {"role": "assistant", "content": "Answer."}
    assert ContextBuilder._convert_assistant(saved, model, True)["thinking"] == "Why."
    assert ContextBuilder._convert_assistant(inline, model, True) == {"role": "assistant", "content": "Answer.",
                                                                       "thinking": "Inline why."}
    assert ContextBuilder._convert_assistant(called, model, True)["thinking"] == "Call it."
    assert "thinking" not in ContextBuilder._convert_assistant(called, model)
