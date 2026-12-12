"""
Torch-side checks of the own decode loop (INF-7, engine/llm/activation_steering/decode_loop.py) and of the INT4 GEMV
(INF-8, int4_gemv.py / int4_triton.py), on the CPU only: tiny randomly initialised Qwen3 / Llama / Qwen2 models built
from a config, nothing downloaded, the GPU never touched (CUDA_VISIBLE_DEVICES is emptied first).

  - the own loop gives the SAME greedy tokens as the current path (steer_core.generate_tokens), also across a cache
    growth, with steering hooks and a per-token schedule, with seeded sampling, with a LoRA adapter, and through the
    worker's /generate; the graph form of the steering equals the hooks; any error falls back to the current path
    from the tokens already given, logged once;
  - INT4: packing, quantisation, the PyTorch reference against a dense matmul, the launch parameters, the lazy import
    of the kernel, and the Triton kernel itself run by Triton's CPU interpreter (TRITON_INTERPRET=1, in a child
    process) against the reference; the interpreter does not apply the compiler's rules (a module global read by
    the kernel must be a tl.constexpr instance), so the kernel is also compiled to a cubin for an sm_86 target in a
    child process: Triton's compiler and ptxas only, no GPU, no driver call.

Run by tests/unit/llm/activation_steering/test_decode_loop.py, in process when torch is importable, otherwise in a
subprocess with the worker's Python (`python tests/support/fakes/decode_torch_checks.py`, prints ALL OK).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

os.environ["CUDA_VISIBLE_DEVICES"] = ""                    # never the GPU
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import torch  # noqa: E402

from engine.llm.activation_steering import decode_linears, decode_loop, int4_gemv  # noqa: E402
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


# ---------------------------------------------------------------------------------------------------------------
# INF-8: the INT4 format and its GEMV

def check_packing_puts_code_k_at_bits_4k_of_word_k_over_8():
    codes = torch.tensor([[1, 2, 3, 4, 5, 6, 7, 15, 0, 0, 0, 0, 0, 0, 0, 9]], dtype=torch.uint8)
    words = int4_gemv.pack(codes)
    assert words.dtype == torch.int32 and words.shape == (1, 2)
    assert words[0, 0].item() & 0xFFFFFFFF == 0xF7654321 and words[0, 1].item() == 0x90000000 - 2 ** 32
    random = torch.randint(0, 16, (24, 256), dtype=torch.uint8, generator=torch.Generator().manual_seed(1))
    assert torch.equal(int4_gemv.unpack(int4_gemv.pack(random)), random)


def check_quantisation_stays_within_half_a_step():
    weight = torch.randn(48, 512, generator=torch.Generator().manual_seed(2)) * 0.05
    weight[3, :128] = 0.25                                                  # a constant group
    packed = int4_gemv.quantize(weight)
    assert packed.packed.shape == (48, 64) and packed.scales.shape == (48, 4) and packed.zeros.dtype == torch.uint8
    error = (int4_gemv.dequantize(packed) - weight).abs().reshape(48, 4, 128).amax(-1)
    assert bool((error <= packed.scales.float() * 0.5 + 1e-6).all())
    assert error[3, 0] <= 1e-3                                              # the range holds 0: c = 15 steps
    zeros = int4_gemv.quantize(torch.zeros(2, 128))
    assert torch.equal(int4_gemv.dequantize(zeros), torch.zeros(2, 128))


def check_the_reference_gemv_matches_a_dense_matmul():
    generator = torch.Generator().manual_seed(3)
    weight, bias = torch.randn(96, 1024, generator=generator), torch.randn(96, generator=generator)
    packed = int4_gemv.quantize(weight, bias=bias)
    for rows in (1, 5):
        x = torch.randn(rows, 1024, generator=generator)
        dense = x @ weight.T + bias
        got = int4_gemv.reference(x, packed)
        assert float((got - dense).norm() / dense.norm()) < 0.12             # INT4 + int8 against the 32-bit layer
        exact = int4_gemv.dense_reference(x, packed)                        # against the weights it stands for
        assert float((got - exact).norm() / exact.norm()) < 0.01
    x16 = torch.randn(1, 1, 1024, generator=generator).to(torch.bfloat16)
    out = int4_gemv.gemv(x16, packed)                                       # the CPU: the reference, x's dtype
    assert out.dtype == torch.bfloat16 and out.shape == (1, 1, 96)


def check_the_reference_is_the_formula_term_by_term():
    generator = torch.Generator().manual_seed(4)
    packed = int4_gemv.quantize(torch.randn(3, 256, generator=generator))
    x = torch.randn(1, 256, generator=generator)
    qx, sx = int4_gemv.quantize_activation(x)
    codes = int4_gemv.unpack(packed.packed)
    expected = []
    for n in range(3):
        total = 0.0
        for g in range(2):
            span = range(g * 128, (g + 1) * 128)
            dot = sum(int(codes[n, k]) * int(qx[0, k]) for k in span)
            sum_x = sum(int(qx[0, k]) for k in span)
            total += float(packed.scales[n, g]) * float(sx[0, g]) * (dot - int(packed.zeros[n, g]) * sum_x)
        expected.append(total)
    assert torch.allclose(int4_gemv.reference(x, packed)[0].double(), torch.tensor(expected, dtype=torch.float64),
                          rtol=1e-5, atol=1e-4)


def check_the_launch_parameters_cover_every_row_and_group():
    shapes = {(2048, 2048), (1024, 2048), (6144, 2048), (2048, 6144), (151936, 2048), (16, 896), (40, 128)}
    for n, k in shapes:
        config = int4_gemv.launch_config(n, k, sm_count=40)
        tiles, split = config["grid"]
        groups = k // 128
        assert tiles * config["BLOCK_N"] >= n > (tiles - 1) * config["BLOCK_N"]
        assert split == config["SPLIT_K"] and split * config["GROUPS_PER_SPLIT"] == groups   # even: no tail
        assert config["BLOCK_N"] in (16, 32, 64) and config["num_warps"] in (4, 8)
    assert int4_gemv.launch_config(2048, 6144)["SPLIT_K"] > 1               # the down projection is split
    assert int4_gemv.launch_config(151936, 2048)["SPLIT_K"] == 1
    for bad in ((10, 100), (0, 128)):
        try:
            int4_gemv.launch_config(*bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad} accepted")


def check_the_kernel_is_imported_only_for_a_cuda_tensor():
    x = torch.randn(1, 256)
    assert int4_gemv.kernel_ready(x) is False
    int4_gemv.gemv(x, int4_gemv.quantize(torch.randn(8, 256)))
    assert "engine.llm.activation_steering.int4_triton" not in sys.modules
    os.environ[int4_gemv.FORCE_FALLBACK] = "fallback"                       # forced off: never, even on a GPU
    try:
        assert int4_gemv.kernel_ready(type("Cuda", (), {"is_cuda": True, "shape": (256,), "numel": lambda s: 256})())\
            is False
    finally:
        os.environ.pop(int4_gemv.FORCE_FALLBACK)


def check_the_triton_kernel_in_the_cpu_interpreter_equals_the_reference():
    try:
        import importlib.util
        if importlib.util.find_spec("triton") is None:
            print("  (triton missing: kernel check skipped)")
            return
    except ImportError:
        return
    env = {**os.environ, "TRITON_INTERPRET": "1", "CUDA_VISIBLE_DEVICES": "", "PYTHONPATH": str(ROOT)}
    done = subprocess.run([sys.executable, __file__, "--kernel-in-interpreter"], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0 and "KERNEL OK" in done.stdout, done.stdout[-2000:] + done.stderr[-3000:]


def kernel_in_interpreter() -> None:
    """Child process (TRITON_INTERPRET=1): int4_triton.gemv against int4_gemv.reference on uneven shapes."""
    from engine.llm.activation_steering import int4_triton
    generator = torch.Generator().manual_seed(5)
    for n, k, dtype in ((48, 256, torch.float32), (40, 1024, torch.float32), (16, 896, torch.bfloat16),
                        (33, 128, torch.float32)):
        packed = int4_gemv.quantize(torch.randn(n, k, generator=generator), bias=torch.randn(n, generator=generator))
        packed.__dict__["_launch"] = int4_gemv.launch_config(n, k, sm_count=4)
        x = torch.randn(1, 1, k, generator=generator).to(dtype)
        got, expected = int4_triton.gemv(x, packed), int4_gemv.reference(x, packed)
        assert got.dtype == dtype and got.shape == (1, 1, n)
        assert torch.allclose(got.float(), expected.float(), rtol=1e-5, atol=1e-4 if dtype == torch.float32 else 0.1), \
            (n, k, (got.float() - expected.float()).abs().max())
    print("KERNEL OK")


def check_the_triton_kernel_compiles_for_a_gpu_target_without_a_gpu():
    """The trials of 2026-12-12 stopped at the first GPU GEMV: `ROUNDER: tl.constexpr = ...` (an annotation, not a
    constexpr) passes the CPU interpreter but the compiler refuses the global. Compile the very kernel here."""
    import importlib.util
    if importlib.util.find_spec("triton") is None:
        print("  (triton missing: compile check skipped)")
        return
    with tempfile.TemporaryDirectory() as cache:
        env = {**os.environ, "CUDA_VISIBLE_DEVICES": "", "PYTHONPATH": str(ROOT), "TRITON_CACHE_DIR": cache}
        env.pop("TRITON_INTERPRET", None)
        env.pop("TRITON_ALLOW_NON_CONSTEXPR_GLOBALS", None)
        done = subprocess.run([sys.executable, __file__, "--kernel-compile"], cwd=str(ROOT), env=env,
                              capture_output=True, text=True, timeout=600)
    if "COMPILE SKIPPED" in done.stdout:
        print("  " + done.stdout.strip().splitlines()[-1])
        return
    assert done.returncode == 0 and "COMPILE OK" in done.stdout, done.stdout[-2000:] + done.stderr[-3000:]


def kernel_compile() -> None:
    """Child process: the kernel through Triton's whole compiler (TTIR, TTGIR, LLVM IR, PTX, cubin) for an sm_86
    target (the RTX 30 series), the argument types of a real launch, two launch shapes; no GPU is used."""
    import triton
    import triton.language as tl
    from triton.backends.compiler import GPUTarget
    from triton.compiler import ASTSource
    from engine.llm.activation_steering import int4_triton
    # in the child: this process keeps int4_triton unimported (check_the_kernel_is_imported_only_for_a_cuda_tensor)
    assert isinstance(int4_triton.ROUNDER, tl.constexpr) and int4_triton.ROUNDER.value == 1.5 * 2 ** 23
    try:
        from triton.backends import backends
        if "nvidia" not in backends:
            raise ImportError("no nvidia backend")
    except ImportError as exc:
        print(f"COMPILE SKIPPED ({exc})")
        return
    packed = int4_gemv.quantize(torch.randn(48, 256))
    types = {torch.int32: "*i32", torch.float16: "*fp16", torch.uint8: "*u8"}
    for x_type, (n, k) in (("*bf16", (2048, 2048)), ("*fp32", (48, 256))):
        config = int4_gemv.launch_config(n, k, packed.group, sm_count=40)
        signature = {"X": x_type, "PACKED": types[packed.packed.dtype], "SCALES": types[packed.scales.dtype],
                     "ZEROS": types[packed.zeros.dtype], "OUT": "*fp32", "N": "i32", "WORDS": "i32", "GROUPS": "i32",
                     "GROUP": "constexpr", "BLOCK_N": "constexpr", "GROUPS_PER_SPLIT": "constexpr"}
        source = ASTSource(int4_triton._int4_gemv, signature, constexprs={
            "GROUP": packed.group, "BLOCK_N": config["BLOCK_N"], "GROUPS_PER_SPLIT": config["GROUPS_PER_SPLIT"]})
        kernel = triton.compile(source, target=GPUTarget("cuda", 86, 32), options={"num_warps": config["num_warps"]})
        assert kernel.asm.get("cubin"), sorted(kernel.asm)
    print("COMPILE OK")


def check_int4_layers_in_the_loop_stay_close_to_the_dense_ones():
    model = tiny("qwen3", seed=13, hidden_size=128, intermediate_size=256, head_dim=32)    # K: groups of 128
    runner = decode_loop.DecodeRunner(model, source=decode_linears.WeightSource(None, dense_too=True))
    assert runner.source.used["dense"] == 3 * 7 and hasattr(runner.layers[0].q, "int4")
    dense = decode_loop.DecodeRunner(model)
    with torch.inference_mode():
        first = runner.prefill(PROMPTS[0])
        assert torch.equal(first, dense.prefill(PROMPTS[0]))                # the prompt: the original layers
        a, b = runner.step(42, len(PROMPTS[0])), dense.step(42, len(PROMPTS[0]))
    assert float(torch.nn.functional.cosine_similarity(a.float(), b.float())) > 0.98
    assert len(own_tokens(runner, PROMPTS[0], greedy(12))) == 12


def check_a_bitsandbytes_nf4_model_gives_the_same_tokens_and_int4_copies():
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
    int4 = decode_loop.DecodeRunner(model, int4=True)                       # INT4 from the dequantised NF4
    assert int4.source.used["nf4"] == 3 * 4 and int4.source.used["dense"] == 0    # 16-bit layers stay 16-bit
    assert decode_linears.is_nf4(model.model.layers[0].self_attn.q_proj)
    options = greedy(30)
    assert own_tokens(decode_loop.DecodeRunner(model), PROMPTS[0], options) == \
        plain_tokens(model, PROMPTS[0], options)
    assert len(own_tokens(int4, PROMPTS[0], greedy(10))) == 10


def check_the_weight_source_reads_the_checkpoint_names():
    from safetensors.torch import save_file

    class Linear4bit(torch.nn.Module):                                      # the name decode_linears looks for
        def __init__(self):
            super().__init__()
            self.weight = torch.nn.Parameter(torch.zeros(4), requires_grad=False)
            self.weight.quant_state = type("State", (), {"shape": torch.Size([2, 8])})()
    with tempfile.TemporaryDirectory() as folder:
        tensor = torch.arange(16, dtype=torch.float32).reshape(2, 8)
        save_file({"model.layers.0.mlp.up_proj.weight": tensor}, str(Path(folder) / "model.safetensors"))
        source = decode_linears.WeightSource(folder)
        name = "base_model.model.model.layers.0.mlp.up_proj.base_layer"
        assert source.key(name) == "model.layers.0.mlp.up_proj.weight"
        assert torch.equal(source.weight(name, Linear4bit()), tensor) and source.used["safetensors"] == 1


CHECKS = [value for name, value in sorted(globals().items()) if name.startswith("check_") and callable(value)]


def main() -> int:
    if sys.argv[1:] == ["--kernel-in-interpreter"]:
        kernel_in_interpreter()
        return 0
    if sys.argv[1:] == ["--kernel-compile"]:
        kernel_compile()
        return 0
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
