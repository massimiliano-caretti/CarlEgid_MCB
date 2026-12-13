"""The room kept for the reply and a model's extended context."""

from __future__ import annotations





# Reply reserve: room kept free after the prompt for the model's answer. The steps send no num_predict, so an
# answer may grow until the context is full: the reserve is what keeps prompt + answer inside num_ctx (no silent
# truncation). It is the output EXPECTED for the kind of turn, not a fixed share of the context (25% of a 64k
# window is 16k tokens nobody writes in one step): num_predict when set, else a chat answer ~2k, a coding step ~3k,
# more when a tool writes whole files in one call, plus room for the thinking of reasoning models.
REPLY_RESERVE_FLOOR = 1024
CHAT_REPLY_TOKENS = 2048
CODING_REPLY_TOKENS = 3072
LONG_WRITE_REPLY_TOKENS = 4096
THINKING_REPLY_TOKENS = 2048
LONG_WRITE_TOOLS = frozenset({"write_file", "create_document", "create_spreadsheet"})
# The reserve also covers a side request appended to the last step of a turn (prompt cache): the task-state summary
# of a mid-turn compaction (up to 2048 tokens of answer + ~400 tokens of request, agents/task_state_compactor.py)
SIDE_REQUEST_TOKENS = 2560
# The reserve kept out of the HISTORY window is the expected output, never more than this share of the context: on a
# small context (8k) the window keeps its room (the previous turns stay in it). The context itself is planned to hold
# the WHOLE expected output (agent_loop.required_context uses full_reply_reserve); when the cap binds, the answer is
# capped to the reserve instead (reply_limit -> num_predict), so prompt + answer always fit num_ctx (otherwise
# Ollama shifts the context and drops the system prompt in the middle of the answer).
REPLY_RESERVE_MAX_SHARE = 0.25


def expected_reply_tokens(*, coding: bool = False, thinking: bool = False, num_predict: int | None = None,
                          tool_names=(), thinking_tokens: int | None = None) -> int:
    """Output expected from one call of a turn (see the reply reserve constants). thinking_tokens: the most a step
    may think when a budget stops it (agent.coding_thinking_budget); None = THINKING_REPLY_TOKENS."""
    if num_predict and num_predict > 0:
        expected = int(num_predict)             # Ollama counts the thinking inside num_predict too
    else:
        expected = CODING_REPLY_TOKENS if coding else CHAT_REPLY_TOKENS
        if LONG_WRITE_TOOLS.intersection(tool_names or ()):
            expected = max(expected, LONG_WRITE_REPLY_TOKENS)
        if thinking:
            expected += THINKING_REPLY_TOKENS if thinking_tokens is None else max(0, int(thinking_tokens))
    return max(expected, SIDE_REQUEST_TOKENS)


def full_reply_reserve(reply_tokens: int | None = None) -> int:
    """The whole expected output (a chat turn when unknown), at least REPLY_RESERVE_FLOOR: what the context is planned for."""
    return max(REPLY_RESERVE_FLOOR, int(reply_tokens or expected_reply_tokens()))


def reply_reserve(num_ctx: int, reply_tokens: int | None = None) -> int:
    """
    Tokens kept free for the answer in a context of num_ctx: the expected output (a chat turn when unknown),
    at least REPLY_RESERVE_FLOOR, at most REPLY_RESERVE_MAX_SHARE of the context (but never below the floor).
    """
    return min(full_reply_reserve(reply_tokens), max(REPLY_RESERVE_FLOOR, int(num_ctx * REPLY_RESERVE_MAX_SHARE)))


def reply_limit(num_ctx: int, reply_tokens: int | None = None) -> int | None:
    """
    num_predict that keeps prompt + answer inside num_ctx when the reserve had to be capped (the context could not
    hold the whole expected output); None when the reserve is the whole expected output (nothing to limit).
    """
    reserve = reply_reserve(num_ctx, reply_tokens)
    return reserve if reserve < full_reply_reserve(reply_tokens) else None


# Models whose context is extended beyond their native maximum (YaRN through llama-server, memory_planner)
_EXTENDED_CONTEXT: dict[str, int] = {}


def set_extended_context(model_name: str, tokens: int | None) -> None:
    if tokens:
        _EXTENDED_CONTEXT[model_name] = int(tokens)
    else:
        _EXTENDED_CONTEXT.pop(model_name, None)


def extended_context(model_name: str) -> int:
    return _EXTENDED_CONTEXT.get(model_name, 0)
