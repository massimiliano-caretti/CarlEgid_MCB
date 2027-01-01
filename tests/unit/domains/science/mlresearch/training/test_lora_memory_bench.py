"""
The memory bench of the fine-tuning options (scripts/training/lora_memory_bench.py, I213 A1 / A3): the Qwen3-1.7B
random-weight shape (the only base model trained here), its config, the parser, and the planner's estimate carried
by every row. No torch needed.
"""

from __future__ import annotations

import importlib

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
bench = importlib.import_module("lora_memory_bench")
memory = importlib.import_module("lora_memory")


def test_qwen3_shape_builds_a_qwen3_config_with_the_real_dimensions():
    family, kwargs = bench.config_kwargs("qwen3-1.7b", 0, 4096)
    assert family == "Qwen3"
    assert (kwargs["hidden_size"], kwargs["num_hidden_layers"], kwargs["num_attention_heads"],
            kwargs["num_key_value_heads"], kwargs["intermediate_size"], kwargs["vocab_size"]) == \
        (2048, 28, 16, 8, 6144, 151936)
    assert kwargs["head_dim"] == 128 and kwargs["tie_word_embeddings"] is True and kwargs["use_cache"] is False
    family, kwargs = bench.config_kwargs("qwen1.5b", 4, 8192)
    assert family == "Qwen2" and kwargs["num_hidden_layers"] == 4 and kwargs["max_position_embeddings"] == 8192
    assert "head_dim" not in kwargs


def test_parser_accepts_the_qwen3_shape_and_refuses_a_busy_gpu(monkeypatch, capsys):
    monkeypatch.setattr(bench, "free_cuda_mb", lambda: 1000)
    assert bench.main(["--device", "cuda", "--shape", "qwen3-1.7b", "--tokens", "4096", "--steps", "3",
                       "--variants", "full_loss,chunked_loss,chunked_packed"]) == 2
    assert "1000 MB free" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        bench.main(["--shape", "qwen3-2b"])


def test_rows_carry_the_planners_estimate_with_and_without_the_cuda_overhead():
    row = bench.estimate("qwen3-1.7b", 1_720_000_000, 28, 4096, True, 0)
    assert row["estimate_mb"] - row["estimate_allocated_mb"] == memory.CUDA_OVERHEAD_MB
    full = bench.estimate("qwen3-1.7b", 1_720_000_000, 28, 4096, False, 0)
    assert full["estimate_mb"] > row["estimate_mb"] + 3000      # the full fp32 logits of 4096 x 151936 tokens
