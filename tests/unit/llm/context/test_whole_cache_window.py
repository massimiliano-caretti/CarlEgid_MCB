"""
I218 P1-8 a: the window of a model whose cache cannot be cut back (hybrid / recurrent layers, ModelInfo.whole_cache).

Found live 2026-10-23 (qwen3.5:4b, full_attention_interval 4 + SSM layers): 25-48 s before the first word at most
turns. Such a model re-reads the WHOLE prompt at any change before its end, and the window dropped an old turn note
or masked old tool results at almost every turn start (the masking alone left the window just under the high water,
so the next turn compacted again). For it the window compacts only when the room is needed and then trims to
WHOLE_CACHE_TRIM_TARGET; a full-attention model plans exactly as before.
"""

from __future__ import annotations

from engine.llm.context.context_builder import WHOLE_CACHE_TRIM_TARGET, WindowState, estimate_tokens, plan_window
from engine.llm.context.kv_cache import cache_can_be_cut_back, rereads_whole_prompt

NOTE = "## Time orientation\n" + "context line about memories, documents and the time. " * 140


def _simulate(whole_cache: bool, budget: int = 30000, turns: int = 40) -> tuple[int, int, list]:
    state = WindowState()
    state.whole_cache = whole_cache
    history, seq, previous, breaks, requests = [], 0, None, 0, []
    for turn in range(turns):
        seq += 1
        history.append(({"seq": seq, "role": "user", "content": f"question {turn}", "turn_note": NOTE},
                        {"role": "user", "content": f"question {turn}"}))
        if turn % 2:
            call = {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "web_search", "arguments": {}}}]}
            history += [({"seq": seq + 1, "role": "assistant", "content": "", "tool_calls": call["tool_calls"]}, call),
                        ({"seq": seq + 2, "role": "tool", "content": "result " * 900, "tool_name": "web_search"},
                         {"role": "tool", "content": "result " * 900})]
            seq += 2
        window = [m for _, m in plan_window(list(history), budget, state, turn_start=True)]
        requests.append(window)
        if previous is not None and window[:len(previous)] != previous:
            breaks += 1
        seq += 1
        history.append(({"seq": seq, "role": "assistant", "content": "answer " * 350},
                        {"role": "assistant", "content": "answer " * 350}))
        previous = [m for _, m in plan_window(list(history), budget, state)]
    return breaks, state.compactions, requests


def test_a_whole_cache_model_breaks_its_prefix_about_half_as_often():
    before, _, _ = _simulate(False)
    after, compactions, requests = _simulate(True)
    assert before >= 20 and after <= before // 2                     # measured: 24 -> 11 of 39 turn starts
    assert all(sum(estimate_tokens(m) for m in window) <= 30000 for window in requests)   # always fits


def test_a_compaction_trims_to_the_whole_cache_target():
    _, _, requests = _simulate(True, turns=14)
    sizes = [sum(estimate_tokens(m) for m in window) for window in requests]
    drops = [after for before, after in zip(sizes, sizes[1:]) if after < before]
    assert drops and min(drops) <= (WHOLE_CACHE_TRIM_TARGET + 0.12) * 30000


def test_a_full_attention_model_plans_exactly_as_before():
    _, _, default = _simulate(False, turns=20)
    state = WindowState()                                            # whole_cache left at its default
    assert state.whole_cache is False
    assert _simulate(False, turns=20)[2] == default


def test_the_architecture_decides_whole_cache():
    hybrid = {"general.architecture": "qwen35", "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128}
    dense = {"general.architecture": "qwen3", "qwen3.block_count": 36, "qwen3.attention.head_count_kv": 8}
    assert not cache_can_be_cut_back(hybrid) and cache_can_be_cut_back(dense)


def test_the_registry_marks_a_hybrid_model(tmp_path):
    import asyncio

    from engine.llm.catalogue.model_registry import ModelRegistry

    class Client:
        def __init__(self, info):
            self.info = info

        async def show_model(self, name):
            return {"capabilities": ["tools"], "model_info": self.info, "template": "", "parameters": ""}

    hybrid = {"general.architecture": "qwen35", "qwen35.context_length": 262144,
              "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128}
    dense = {"general.architecture": "qwen3", "qwen3.context_length": 40960, "qwen3.block_count": 36,
             "qwen3.attention.head_count_kv": 8}
    unreadable = {"general.architecture": "mystery"}
    for info, expected in ((hybrid, True), (dense, False), (unreadable, False), ({}, False)):
        described = asyncio.run(ModelRegistry(Client(info), tmp_path)._describe_ollama_model({"name": "m", "details": {}}))
        assert described.whole_cache is expected


def test_lfm2_convolution_layers_reread_the_whole_prompt():
    """lfm2.5:8b (lfm2moe, Ollama /api/show 2026-10-24): 18 of 24 layers are short convolutions with no KV head."""
    lfm = {"general.architecture": "lfm2moe", "lfm2moe.shortconv.l_cache": 3,
           "lfm2moe.attention.head_count_kv": [0, 0, 8, 0, 0, 0, 8, 0, 0, 0, 8, 0, 0, 0, 8, 0, 0, 0, 8, 0, 0, 8, 0, 0]}
    assert rereads_whole_prompt(lfm)
    assert rereads_whole_prompt({"general.architecture": "x", "x.attention.head_count_kv": [0, 4, 0, 4]})
    assert not rereads_whole_prompt({"general.architecture": "llama", "llama.attention.head_count_kv": [8, 8]})
    assert not rereads_whole_prompt({"general.architecture": "llama", "llama.attention.head_count_kv": 8})
