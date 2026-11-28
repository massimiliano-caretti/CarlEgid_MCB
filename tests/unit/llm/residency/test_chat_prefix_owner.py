"""
A side call continues a chat's prompt only for THAT chat (engine/llm/residency/residency.py, chat_prefix): review
2026-10-29, titles, follow-ups and memory extraction of chat A ran on top of chat B's prompt, its history included.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.llm.residency import warm_state
from engine.llm.residency.residency import ResidencyPolicy


@pytest.fixture(autouse=True)
def _no_chat_left_bound():
    yield
    from engine.llm.residency import warm_state

    warm_state.bind_conversation(None)            # a chat bound by a test never leaks into the next one



class _Client:
    async def show_model(self, name):
        return {"model_info": {"general.architecture": "llama", "llama.block_count": 2}}

    async def loaded_models(self, max_age=0):
        return [{"name": "m", "size": 1, "size_vram": 1}]


def test_2026_10_29_never_another_chat_s_prompt():
    async def main():
        policy = ResidencyPolicy(_Client(), defer_side_calls=True, extend_chat_prefix="auto")
        policy._cut_back["m"] = True

        async def chat_b():
            return {"messages": [{"role": "user", "content": "chat B secret"}]}

        warm_state.bind_conversation("B")
        policy.chat_turn_on("m")
        policy.register_chat_prefix("m", chat_b)
        own = await policy.chat_prefix("m")                       # B's own side call
        warm_state.bind_conversation("A")
        other = await policy.chat_prefix("m")                     # A's side call
        explicit = await policy.chat_prefix("m", "A")             # an HTTP route naming its chat (follow-ups)
        return own, other, explicit

    own, other, explicit = asyncio.run(main())
    assert own["messages"][0]["content"] == "chat B secret"
    assert other is None and explicit is None
