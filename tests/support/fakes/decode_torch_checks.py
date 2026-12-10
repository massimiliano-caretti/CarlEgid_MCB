"""
Torch-side checks of the own decode loop (INF-7, engine/llm/activation_steering/decode_loop.py), on the CPU only: tiny
randomly initialised Qwen3 / Llama / Qwen2 models built from a config, nothing downloaded, the GPU never touched
(CUDA_VISIBLE_DEVICES is emptied first).

  - the own loop gives the SAME greedy tokens as the current path (steer_core.generate_tokens), also across a cache
    growth, with steering hooks and a per-token schedule, with seeded sampling, with a LoRA adapter, and through the
    worker's /generate; the graph form of the steering equals the hooks; any error falls back to the current path
    from the tokens already given, logged once; a bitsandbytes NF4 model gives the same tokens too.

Run by tests/unit/llm/activation_steering/test_decode_loop.py, in process when torch is importable, otherwise in a
subprocess with the worker's Python (`python tests/support/fakes/decode_torch_checks.py`, prints ALL OK).
"""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

os.environ["CUDA_VISIBLE_DEVICES"] = ""                    # never the GPU
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import torch  # noqa: E402

from engine.llm.activation_steering import decode_linears, decode_loop  # noqa: E402
from engine.llm.activation_steering import steer_core as core  # noqa: E402

torch.set_num_threads(1)                                    # tiny models: threads only add contention
PROMPTS = ([3, 17, 42, 9, 77, 5, 11], [5, 6], list(range(1, 120)) * 2)    # the last one crosses the 256 window


def tiny(kind: str = "qwen3", vocab: int = 128, seed: int = 0, **extra):
    from transformers import (LlamaConfig, LlamaForCausalLM, Qwen2Config, Qwen2ForCausalLM, Qwen3Config,
                              Qwen3ForCausalLM)
    torch.manual_seed(seed)
    classes = {"qwen3": (Qwen3Config, Qwen3ForCausalLM), "llama": (LlamaConfig, LlamaForCausalLM),
               "qwen2": (Qwen2Config, Qwen2ForCausalLM)}
    config_class, model_class = classes[kind]
    common = dict(vocab_size=vocab, hidden_size=64, intermediate_size=128, num_hidden_layers=3, num_attention_heads=4,
                  num_key_value_heads=2, max_position_embeddings=1024)
    if kind == "qwen3":
        common["head_dim"] = 16
    common.update(extra)
    model = model_class(config_class(**common)).eval()
    if kind == "qwen2":                                     # the q / k / v biases are zero at init: make them count
        with torch.no_grad():
            for layer in model.model.layers:
                for name in ("q_proj", "k_proj", "v_proj"):
                    getattr(layer.self_attn, name).bias.normal_(0, 0.5)
    return model


def greedy(max_new: int = 40, **extra) -> core.SamplingOptions:
    return core.SamplingOptions(temperature=0, max_new_tokens=max_new, **extra)


def plain_tokens(model, ids, options, controller=None, eos=()):
    controller = controller or core.ScaleController(0.0, 0.0)
    return list(core.generate_tokens(model, ids, controller, options, eos))


def own_tokens(runner, ids, options, controller=None, eos=()):
    controller = controller or core.ScaleController(0.0, 0.0)
    return list(decode_loop.generate_tokens(runner, ids, controller, options, eos))


# ---------------------------------------------------------------------------------------------------------------
# INF-7: the decode loop

def check_greedy_tokens_equal_the_current_path_on_qwen3():
    model = tiny("qwen3")
    runner = decode_loop.DecodeRunner(model)
    assert runner.graphs is False and runner.device.type == "cpu"           # the CPU path: no CUDA graph
    for ids in PROMPTS:
        options = greedy(60)
        assert own_tokens(runner, ids, options) == plain_tokens(model, ids, options), ids
    assert runner.capacity == 512                                          # grew once, from 256, keeping its content
    with torch.inference_mode():                                           # and the logits themselves agree
        expected = model(input_ids=torch.tensor([PROMPTS[0]])).logits[0, -1].float()
        got = runner.prefill(PROMPTS[0])[0].float()
    assert torch.allclose(got, expected, atol=1e-4, rtol=1e-4), (got - expected).abs().max()


def check_greedy_tokens_equal_on_llama_and_qwen2_with_biases():
    for kind in ("llama", "qwen2"):
        model = tiny(kind, seed=3)
        runner = decode_loop.DecodeRunner(model)
        for ids in PROMPTS[:2]:
            options = greedy(30)
            assert own_tokens(runner, ids, options) == plain_tokens(model, ids, options), (kind, ids)


def check_the_cache_is_kept_between_answers():
    model = tiny("qwen3", seed=1)
    runner = decode_loop.DecodeRunner(model)
    first = own_tokens(runner, PROMPTS[0], greedy(20))
    keys = runner.keys[0]
    again = own_tokens(runner, PROMPTS[0], greedy(20))
    assert again == first and runner.keys[0] is keys                      # no new allocation, the same answer


def check_steering_hooks_and_schedule_give_the_same_tokens():
    model = tiny("qwen3", seed=2)
    layers, hidden = core.model_shape(model)
    directions = core.normalize_rows(torch.randn(layers, hidden, generator=torch.Generator().manual_seed(4)))
    schedule = {"type": "linear", "start": 2.0, "end": 0.0, "tokens": 8}
    results = []
    for use_own in (False, True):
        controller = core.ScaleController(ffn=1.5, attn=0.7, schedule=schedule)
        hooks = core.SteeringHooks(model, directions, controller).attach()
        try:
            if use_own:
                results.append(own_tokens(decode_loop.DecodeRunner(model), PROMPTS[0], greedy(24), controller))
            else:
                results.append(plain_tokens(model, PROMPTS[0], greedy(24), controller))
        finally:
            hooks.remove()
    assert results[0] == results[1]                                         # tokens AND the yielded scales
    unsteered = plain_tokens(model, PROMPTS[0], greedy(24))
    assert [t for t, _, _ in unsteered] != [t for t, _, _ in results[0]]  # the steering did change the answer


def check_the_graph_form_of_the_steering_equals_the_hooks():
    model = tiny("qwen3", seed=5)
    layers, hidden = core.model_shape(model)
    directions = core.normalize_rows(torch.randn(layers, hidden, generator=torch.Generator().manual_seed(6)))
    controller = core.ScaleController(ffn=1.2, attn=-0.8)
    hooks = core.SteeringHooks(model, directions, controller, layers=[0, 2]).attach()
    runner = decode_loop.DecodeRunner(model)
    try:
        with torch.inference_mode():
            runner.reserve(16)
            plan = runner.graph_steering(controller)
            assert sorted(plan) == [(0, "attn"), (0, "ffn"), (2, "attn"), (2, "ffn")]
            runner.scales["ffn"].fill_(controller.ffn)
            runner.scales["attn"].fill_(controller.attn)
            ids, positions = torch.tensor([PROMPTS[0]]), torch.arange(len(PROMPTS[0]))
            with_hooks = runner.forward(ids, positions, 256, None)
            graph_form = runner.forward(ids, positions, 256, plan)
        assert torch.equal(with_hooks, graph_form)
        foreign = model.model.layers[1].mlp.register_forward_hook(lambda module, inputs, output: None)
        assert runner.graph_steering(controller) is None                   # another hook: that step runs eagerly
        foreign.remove()
        controller.configure(0.0, 0.0)
        hooks.sync(0.0, 0.0)
        assert runner.graph_steering(controller) == {}                     # scale 0: no hook, the plain graph
    finally:
        hooks.remove()


def check_seeded_sampling_gives_the_same_tokens():
    model = tiny("qwen3", seed=7)
    options = core.SamplingOptions(temperature=0.9, top_k=20, top_p=0.9, repetition_penalty=1.1, seed=11,
                                   max_new_tokens=30)
    assert own_tokens(decode_loop.DecodeRunner(model), PROMPTS[0], options) == \
        plain_tokens(model, PROMPTS[0], options)


def check_a_lora_adapter_gives_the_same_tokens():
    try:
        from peft import LoraConfig, get_peft_model
    except ImportError:
        print("  (peft missing: LoRA check skipped)")
        return
    model = get_peft_model(tiny("qwen3", seed=8), LoraConfig(r=4, lora_alpha=8, target_modules=[
        "q_proj", "v_proj", "down_proj"], lora_dropout=0.0)).eval()
    with torch.no_grad():
        for name, parameter in model.named_parameters():
            if "lora_B" in name:
                parameter.normal_(0, 0.3)                                   # zero at init: make the adapter count
    options = greedy(30)
    assert own_tokens(decode_loop.DecodeRunner(model), PROMPTS[0], options) == \
        plain_tokens(model, PROMPTS[0], options)


def check_an_error_falls_back_from_the_tokens_already_given_and_is_logged_once():
    model = tiny("qwen3", seed=9)
    logged: list[str] = []
    own = decode_loop.OwnDecode(log=logged.append)
    expected = plain_tokens(model, PROMPTS[0], greedy(25))
    original = decode_loop.DecodeRunner.step

    def broken(self, token, position, controller=None):
        if position >= len(PROMPTS[0]) + 4:
            raise RuntimeError("capture failed")
        return original(self, token, position, controller)
    decode_loop.DecodeRunner.step = broken
    try:
        got = list(own.tokens(model, PROMPTS[0], core.ScaleController(0.0, 0.0), greedy(25)))
    finally:
        decode_loop.DecodeRunner.step = original
    assert got == expected and own.answers == {"own": 0, "fallback": 1}
    assert "capture failed" in own.disabled and own.runner is None
    again = list(own.tokens(model, PROMPTS[0], core.ScaleController(0.0, 0.0), greedy(25)))
    assert again == expected and len(logged) == 1 and "the current path answers instead" in logged[0]


def check_an_unsupported_model_is_answered_by_the_current_path():
    from transformers import GPT2Config, GPT2LMHeadModel
    torch.manual_seed(0)
    model = GPT2LMHeadModel(GPT2Config(vocab_size=64, n_embd=32, n_layer=2, n_head=4, n_positions=128)).eval()
    logged: list[str] = []
    own = decode_loop.OwnDecode(log=logged.append)
    for _ in range(2):
        assert list(own.tokens(model, [1, 2, 3], core.ScaleController(0.0, 0.0), greedy(10))) == \
            plain_tokens(model, [1, 2, 3], greedy(10))
    assert "gpt2" in own.disabled and len(logged) == 1


def check_a_sliding_window_shorter_than_the_answer_falls_back_for_that_answer():
    model = tiny("qwen2", seed=10, use_sliding_window=True, sliding_window=20, max_window_layers=0)
    logged: list[str] = []
    own = decode_loop.OwnDecode(log=logged.append)
    short = list(own.tokens(model, [4, 5], core.ScaleController(0.0, 0.0), greedy(8)))
    assert short == plain_tokens(model, [4, 5], greedy(8)) and own.answers["own"] == 1
    long = list(own.tokens(model, PROMPTS[0], core.ScaleController(0.0, 0.0), greedy(30)))
    assert [t for t, _, _ in long] == [t for t, _, _ in plain_tokens(model, PROMPTS[0], greedy(30))]
    assert own.runner is not None and not own.disabled and "sliding window" in logged[0]


def char_tokenizer():
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast
    vocab = {"<eos>": 0, "<unk>": 1, **{chr(i): i - 30 for i in range(32, 127)}}
    words = Tokenizer(models.WordLevel(vocab, unk_token="<unk>"))
    words.pre_tokenizer = pre_tokenizers.Split("", "isolated")
    words.decoder = decoders.Fuse()
    fast = PreTrainedTokenizerFast(tokenizer_object=words, eos_token="<eos>", unk_token="<unk>")
    fast.chat_template = ("{% for m in messages %}<{{ m.role }}>{{ m.content }}{% endfor %}"
                          "{% if add_generation_prompt %}<assistant>{% endif %}")
    return fast


def check_the_worker_answers_alike_with_the_switch_on_and_off():
    from engine.llm.activation_steering.worker import WorkerState
    body = {"messages": [{"role": "user", "content": "hello there"}], "options": {"temperature": 0, "num_predict": 24}}
    answers, health = [], []
    for spec in ({"path": "tiny"}, {"path": "tiny", "decode_loop": "own"}):
        state = WorkerState()
        state.model, state.tokenizer = tiny("qwen3", vocab=100, seed=12), char_tokenizer()
        state.spec = spec
        state._own_decode(spec)
        events: list[dict] = []
        state.generate(body, events.append)
        answers.append([e for e in events if e["type"] == "token"])
        health.append(state.health())
    assert answers[0] == answers[1] and answers[0]
    assert "decode_loop" not in health[0]                                  # off: the /health of before
    assert health[1]["decode_loop"]["answers"] == {"own": 1, "fallback": 0}


def check_a_bitsandbytes_nf4_model_gives_the_same_tokens():
    try:
        import bitsandbytes as bnb
    except ImportError:
        print("  (bitsandbytes missing: NF4 check skipped)")
        return
    model = tiny("qwen3", seed=14, hidden_size=128, intermediate_size=256, head_dim=32)
    for layer in model.model.layers:                                        # NF4 on the CPU, bitsandbytes' own way
        for parent, name in ((layer.self_attn, n) for n in ("q_proj", "k_proj", "v_proj", "o_proj")):
            dense = getattr(parent, name)
            quantised = bnb.nn.Linear4bit(dense.in_features, dense.out_features, bias=False,
                                          compute_dtype=torch.float32, quant_type="nf4")
            quantised.weight = bnb.nn.Params4bit(dense.weight.data.clone(), requires_grad=False, quant_type="nf4")
            setattr(parent, name, quantised.to("cpu"))
    assert decode_linears.is_nf4(model.model.layers[0].self_attn.q_proj)
    options = greedy(30)
    assert own_tokens(decode_loop.DecodeRunner(model), PROMPTS[0], options) == \
        plain_tokens(model, PROMPTS[0], options)


CHECKS = [value for name, value in sorted(globals().items()) if name.startswith("check_") and callable(value)]


def main() -> int:
    failures = 0
    for check in CHECKS:
        try:
            check()
            print(f"PASS {check.__name__}")
        except Exception:                                                   # noqa: BLE001
            failures += 1
            print(f"FAIL {check.__name__}\n{traceback.format_exc()}")
    print("ALL OK" if not failures else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
