"""
engine/llm/backends/llamacpp/openai_bridge.py: CarlEgid's notes come as system messages in the middle of a turn too;
the Qwen 3.5+ GGUF templates served by llama-server raise "System message must be at the beginning". For CarlEgid's
own llama-server the leading system messages become one and every later one a user-side note, in place.
"""

from engine.llm.backends.llamacpp.openai_bridge import LATER_SYSTEM, one_leading_system, openai_payload

MESSAGES = [{"role": "system", "content": "rules"}, {"role": "system", "content": "persona"},
            {"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"},
            {"role": "system", "content": "a note of this turn"}, {"role": "user", "content": "how are you?"}]


def test_one_system_message_at_the_start_and_later_ones_as_notes():
    folded = one_leading_system(MESSAGES)
    assert [m["role"] for m in folded] == ["system", "user", "assistant", "user", "user"]
    assert folded[0]["content"] == "rules\n\npersona"
    assert folded[3]["content"] == LATER_SYSTEM + "a note of this turn"
    assert one_leading_system(MESSAGES) == folded                 # deterministic: the prompt prefix is kept


def test_only_carlegids_llama_server_folds_a_remote_endpoint_keeps_its_messages():
    local = openai_payload("m", MESSAGES, None, None, None, stream=False, single_system=True)
    remote = openai_payload("m", MESSAGES, None, None, None, stream=False)
    assert sum(m["role"] == "system" for m in local["messages"]) == 1
    assert [m["role"] for m in remote["messages"]] == [m["role"] for m in MESSAGES]


def test_a_conversation_without_system_messages_is_unchanged():
    plain = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    assert one_leading_system(plain) == plain
