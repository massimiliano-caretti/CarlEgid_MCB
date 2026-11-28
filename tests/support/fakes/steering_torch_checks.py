"""
Torch-side checks of the directional steering (engine/llm/activation_steering/steer_core.py, worker.py).

Tiny random Llama / Qwen2 models built in memory on the CPU: nothing is downloaded, nothing
touches the GPU. Run by tests/unit/llm/activation_steering/test_steering.py, directly when torch is importable, otherwise
in a subprocess with the worker's Python (`python tests/support/fakes/steering_torch_checks.py`).
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")          # never the GPU
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import torch  # noqa: E402

from engine.llm.activation_steering import directions as dirfiles  # noqa: E402
from engine.llm.activation_steering import steer_core as core  # noqa: E402

LAYERS, HIDDEN, VOCAB = 3, 16, 64


def tiny_model(kind: str = "llama"):
    from transformers import LlamaConfig, LlamaForCausalLM, Qwen2Config, Qwen2ForCausalLM
    torch.manual_seed(0)
    common = dict(vocab_size=VOCAB, hidden_size=HIDDEN, intermediate_size=32, num_hidden_layers=LAYERS,
                  num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=128)
    if kind == "qwen2":
        model = Qwen2ForCausalLM(Qwen2Config(**common))
    else:
        model = LlamaForCausalLM(LlamaConfig(**common))
    return model.eval()


def random_directions(seed: int = 1) -> torch.Tensor:
    generator = torch.Generator().manual_seed(seed)
    return core.normalize_rows(torch.randn(LAYERS, HIDDEN, generator=generator))


def logits_of(model, ids):
    with torch.inference_mode():
        return model(input_ids=torch.tensor([ids])).logits


# ---------------------------------------------------------------------------

def check_loader_good_size_and_renormalization():
    rows = (torch.randn(LAYERS, HIDDEN) * 7).tolist()          # NOT normalized on disk
    rows[1] = [0.0] * HIDDEN                                    # a zero row stays zero
    with tempfile.TemporaryDirectory() as folder:
        path = dirfiles.write_rows(Path(folder) / "d.f32", rows)
        assert path.stat().st_size == LAYERS * HIDDEN * 4
        loaded = core.load_directions(str(path), LAYERS, HIDDEN)
    assert loaded.dtype == torch.float32 and tuple(loaded.shape) == (LAYERS, HIDDEN)
    norms = loaded.norm(dim=-1)
    assert torch.allclose(norms[[0, 2]], torch.ones(2), atol=1e-5), norms
    assert norms[1] == 0
    expected = torch.tensor(rows[0]) / torch.tensor(rows[0]).norm()
    assert torch.allclose(loaded[0], expected, atol=1e-6)


def check_loader_rejects_wrong_size():
    with tempfile.TemporaryDirectory() as folder:
        path = dirfiles.write_rows(Path(folder) / "d.f32", torch.randn(LAYERS + 1, HIDDEN).tolist())   # one row too many
        try:
            core.load_directions(str(path), LAYERS, HIDDEN)
        except core.SteeringError as exc:
            assert "another model" in str(exc)
        else:
            raise AssertionError("a file with the wrong number of rows was accepted")
        truncated = Path(folder) / "t.f32"
        truncated.write_bytes(b"\0" * (LAYERS * HIDDEN * 4 - 2))
        try:
            core.load_directions(str(truncated), LAYERS, HIDDEN)
        except core.SteeringError:
            pass
        else:
            raise AssertionError("a truncated file was accepted")


def check_projection_formula_by_hand():
    d = torch.tensor([0.6, 0.8, 0.0])                            # unit vector
    y = torch.tensor([[[1.0, 2.0, 3.0], [0.0, 0.0, 1.0]],        # batch 2, seq 2, hidden 3
                      [[-1.0, 1.0, 0.0], [5.0, 0.0, -2.0]]])
    out = core.project(y, d, 1.0)
    # by hand: dot([1,2,3], d) = 0.6 + 1.6 = 2.2 -> [1,2,3] - 2.2 * [0.6, 0.8, 0] = [-0.32, 0.24, 3]
    assert torch.allclose(out[0, 0], torch.tensor([-0.32, 0.24, 3.0]), atol=1e-6)
    assert torch.allclose(out[0, 1], y[0, 1])                    # orthogonal to d: unchanged
    # general case, scale 0.5 and -1 (amplifies): explicit loop of the formula
    for scale in (0.5, -1.0, 2.0):
        result = core.project(y, d, scale)
        for b in range(2):
            for s in range(2):
                expected = y[b, s] - scale * d * torch.dot(d, y[b, s])
                assert torch.allclose(result[b, s], expected, atol=1e-6), (scale, b, s)
    # float32 maths, dtype of the input kept
    half = core.project(y.to(torch.bfloat16), d, 1.0)
    assert half.dtype == torch.bfloat16
    assert torch.allclose(half.float(), out, atol=0.05)


def check_hooks_on_tuple_and_tensor_outputs():
    class Attention(torch.nn.Module):
        def forward(self, x):
            return x * 1.0, "weights", None                      # tuple like HF attention modules

    class Mlp(torch.nn.Module):
        def forward(self, x):
            return x * 1.0

    class Layer(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.self_attn, self.mlp = Attention(), Mlp()

    class Fake(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model = torch.nn.Module()
            self.model.layers = torch.nn.ModuleList([Layer(), Layer()])

    fake = Fake()
    dirs = torch.tensor([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    controller = core.ScaleController(ffn=1.0, attn=-1.0)
    hooks = core.SteeringHooks(fake, dirs, controller).attach()
    x = torch.tensor([[[2.0, 3.0, 4.0]], [[1.0, 1.0, 1.0]]])     # batch 2, seq 1
    attn_out = fake.model.layers[0].self_attn(x)
    assert isinstance(attn_out, tuple) and attn_out[1] == "weights" and attn_out[2] is None
    assert torch.allclose(attn_out[0], torch.tensor([[[4.0, 3.0, 4.0]], [[2.0, 1.0, 1.0]]]))   # -1 amplifies
    mlp_out = fake.model.layers[1].mlp(x)
    assert torch.allclose(mlp_out, torch.tensor([[[2.0, 0.0, 4.0]], [[1.0, 0.0, 1.0]]]))       # +1 removes
    controller.configure(ffn=0.0, attn=0.0)
    assert torch.equal(fake.model.layers[1].mlp(x), x)
    hooks.remove()
    controller.configure(ffn=1.0)
    assert torch.equal(fake.model.layers[1].mlp(x), x)          # removed hooks: no edit


def check_zero_vector_gives_identical_logits():
    for kind in ("llama", "qwen2"):
        model = tiny_model(kind)
        ids = [1, 5, 9, 3, 7]
        reference = logits_of(model, ids)
        controller = core.ScaleController(ffn=1.0, attn=1.0)
        hooks = core.SteeringHooks(model, torch.zeros(LAYERS, HIDDEN), controller).attach()
        steered = logits_of(model, ids)
        hooks.remove()
        assert torch.equal(reference, steered), kind
        # a real direction does change the logits; scale 0 does not
        hooks = core.SteeringHooks(model, random_directions(), controller).attach()
        assert not torch.allclose(reference, logits_of(model, ids))
        controller.configure(ffn=0.0, attn=0.0)
        assert torch.equal(reference, logits_of(model, ids))
        hooks.remove()


def check_layers_found_for_architectures():
    for kind in ("llama", "qwen2"):
        model = tiny_model(kind)
        assert core.model_shape(model) == (LAYERS, HIDDEN)
        layer = core.find_decoder_layers(model)[0]
        assert core.component_module(layer, "attn") is layer.self_attn
        assert core.component_module(layer, "ffn") is layer.mlp
    try:
        core.find_decoder_layers(torch.nn.Linear(2, 2))
    except core.SteeringError as exc:
        assert "decoder layers not found" in str(exc)
    else:
        raise AssertionError("expected a clear error")


def _run(model, controller, steps, live_at=None, live_value=None):
    """Greedy generation recording the logits of every step (forward hook on lm_head)."""
    recorded = []
    handle = model.lm_head.register_forward_hook(lambda m, i, o: recorded.append(o[0, -1].detach().clone()))
    tokens = []
    try:
        for index, (token, ffn, attn) in enumerate(core.generate_tokens(
                model, [1, 2, 3, 4], controller, core.SamplingOptions(temperature=0, max_new_tokens=steps))):
            tokens.append(token)
            if live_at is not None and index == live_at:
                controller.set_live(ffn=live_value)                # e.g. the slider moved during the answer
    finally:
        handle.remove()
    return tokens, recorded


def check_per_token_schedule_and_live_update():
    model = tiny_model()
    dirs = random_directions()
    baseline_controller = core.ScaleController(ffn=0.0)
    hooks = core.SteeringHooks(model, dirs, baseline_controller).attach()
    base_tokens, base_logits = _run(model, baseline_controller, 5)
    hooks.remove()

    # schedule: scale 0 for tokens 0 and 1, then 8 from token 2 on
    controller = core.ScaleController(ffn=0.0, schedule=[0.0, 0.0, 8.0])
    hooks = core.SteeringHooks(model, dirs, controller).attach()
    tokens, logits = _run(model, controller, 5)
    assert [h[1] for h in controller.history] == [0.0, 0.0, 8.0, 8.0, 8.0]
    assert tokens[:2] == base_tokens[:2]
    assert torch.equal(logits[0], base_logits[0]) and torch.equal(logits[1], base_logits[1])
    assert not torch.allclose(logits[2], base_logits[2])        # same input, the new scale took effect at token 2

    # live update after token 1: applied from token 2, not before
    controller.configure(ffn=0.0)
    tokens, logits = _run(model, controller, 5, live_at=1, live_value=8.0)
    assert [h[1] for h in controller.history] == [0.0, 0.0, 8.0, 8.0, 8.0]
    assert torch.equal(logits[1], base_logits[1]) and not torch.allclose(logits[2], base_logits[2])

    # linear ramp
    assert [core.schedule_value({"type": "linear", "start": 0, "end": 1, "tokens": 4}, s, 9) for s in range(6)] == \
        [0, 0.25, 0.5, 0.75, 1, 1]
    assert core.schedule_value(None, 3, 1.5) == 1.5
    hooks.remove()


def check_sampling_options():
    options = core.SamplingOptions.from_ollama({"temperature": 0, "top_k": 5, "repeat_penalty": 1.1, "num_predict": 7})
    assert options.temperature == 0 and options.top_k == 5 and options.max_new_tokens == 7
    logits = torch.tensor([0.0, 3.0, 1.0, 2.0])
    assert core.sample_next(logits, [], options) == 1
    options.repetition_penalty = 100.0
    assert core.sample_next(logits, [1], options) == 3          # the repeated token is penalized
    sampled = core.sample_next(logits, [], core.SamplingOptions(temperature=1.0, top_k=1, seed=3),
                               torch.Generator().manual_seed(3))
    assert sampled == 1


def check_builder_normalized_rows_and_file_round_trip():
    model = tiny_model("qwen2")
    encode = lambda text: [3 + (ord(c) % (VOCAB - 3)) for c in text][:24]       # noqa: E731
    targets = ["short answer please", "one line only", "be brief"]
    contrasts = ["explain in great detail with examples", "write several paragraphs", "describe everything at length"]
    for component in ("ffn", "attn"):
        direction = core.build_direction(model, encode, targets, contrasts, component=component)
        assert tuple(direction.shape) == (LAYERS, HIDDEN) and direction.dtype == torch.float32
        assert torch.allclose(direction.norm(dim=-1), torch.ones(LAYERS), atol=1e-5)
        contrast_mean = sum(core.capture_last_token(model, encode(c), component) for c in contrasts) / len(contrasts)
        cosine = (direction * core.normalize_rows(contrast_mean)).sum(-1)
        assert torch.allclose(cosine, torch.zeros(LAYERS), atol=1e-4)               # orthogonal to the contrast mean
    paired = core.build_direction(model, encode, targets, contrasts, pair_normalize=True, orthogonalize=False)
    assert torch.allclose(paired.norm(dim=-1), torch.ones(LAYERS), atol=1e-5)
    with tempfile.TemporaryDirectory() as folder:
        path = dirfiles.write_rows(Path(folder) / "v.f32", direction.tolist(), metadata={"component": "attn_out"})
        assert dirfiles.read_metadata(path)["shape"] == [LAYERS, HIDDEN]
        assert torch.allclose(core.load_directions(str(path), LAYERS, HIDDEN), direction, atol=1e-6)


class FakeTokenizer:
    """Just enough of a tokenizer for the worker: one char = one token; '<think>' handling like Qwen3."""
    chat_template = "{% if enable_thinking %}{% endif %}{{ tools }}"
    eos_token_id = 0

    def apply_chat_template(self, messages, tools=None, add_generation_prompt=True, tokenize=False, **kwargs):
        text = "".join(f"{m['role']}:{m['content']};" for m in messages) + ("T" if tools else "")
        return text + ("<think>" if kwargs.get("enable_thinking") else "")

    def __call__(self, text, add_special_tokens=False):
        return {"input_ids": [1 + (ord(c) % (VOCAB - 1)) for c in text][:40]}

    def decode(self, ids, skip_special_tokens=True):
        return "".join(chr(97 + (i % 26)) for i in ids if i != 0)


def check_worker_generate_protocol():
    from engine.llm.activation_steering.worker import WorkerState
    state = WorkerState()
    state.model, state.tokenizer = tiny_model(), FakeTokenizer()
    state.spec = {"path": "tiny"}
    events = []
    body = {"messages": [{"role": "user", "content": "hi"}], "enable_thinking": True,
            "options": {"temperature": 0, "num_predict": 6}, "steering": {"ffn": 1.0}}
    state.generate(body, events.append)                         # no direction file: plain model
    assert events[0]["type"] == "start" and events[0]["in_think"] is True and events[0]["steered"] is False
    assert events[-1]["type"] == "done" and events[-1]["eval_count"] <= 6
    plain_text = "".join(e.get("text", "") for e in events if e["type"] == "token")
    with tempfile.TemporaryDirectory() as folder:
        zero = dirfiles.write_rows(Path(folder) / "z.f32", [[0.0] * HIDDEN] * LAYERS)
        state._load_direction(str(zero))
        events = []
        state.generate(body, events.append)
        assert events[0]["steered"] is True
        assert "".join(e.get("text", "") for e in events if e["type"] == "token") == plain_text   # zero = identical
        wrong = dirfiles.write_rows(Path(folder) / "w.f32", [[1.0] * HIDDEN] * (LAYERS + 2))
        try:
            state._load_direction(str(wrong))
        except core.SteeringError:
            pass
        else:
            raise AssertionError("wrong-size direction accepted by the worker")


def real_tokenizer():
    """An in-memory transformers tokenizer (one token per character) with a Qwen-like chat template."""
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast
    vocab = {"<eos>": 0, "<unk>": 1, **{chr(i): i - 30 for i in range(32, 127)}}
    tokenizer = Tokenizer(models.WordLevel(vocab, unk_token="<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Split("", "isolated")
    tokenizer.decoder = decoders.Fuse()
    fast = PreTrainedTokenizerFast(tokenizer_object=tokenizer, eos_token="<eos>", unk_token="<unk>")
    fast.chat_template = (
        "{% for m in messages %}<{{ m.role }}>{{ m.content }}{% for c in m.tool_calls or [] %}<tool_call>"
        "{{ c.function.name }}{{ c.function.arguments | tojson }}</tool_call>{% endfor %}{% endfor %}"
        "{% if tools %}TOOLS:{% for t in tools %}{{ t.function.name }} {% endfor %}{% endif %}"
        "{% if add_generation_prompt %}<assistant>{% if enable_thinking %}<think>{% endif %}{% endif %}")
    return fast


def check_render_prompt_with_real_tokenizer():
    from engine.llm.activation_steering.chat_format import to_template_messages
    tokenizer = real_tokenizer()
    messages = to_template_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "x", "arguments": {"a": 1}}}]},
        {"role": "tool", "content": "ok", "tool_name": "x"}])
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    ids, in_think = core.render_prompt(tokenizer, messages, tools=tools, enable_thinking=True)
    text = tokenizer.decode(ids)
    assert in_think and text.endswith("<assistant><think>"), text
    assert '<tool_call>x{"a": 1}</tool_call>' in text and "TOOLS:read_file" in text
    ids, in_think = core.render_prompt(tokenizer, messages, enable_thinking=False)
    assert not in_think and "TOOLS" not in tokenizer.decode(ids)
    stream = core.TextStream(tokenizer)
    assert "".join(stream.push(i) for i in ids) + stream.flush() == tokenizer.decode(ids)


def check_worker_http_server():
    import json
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer
    from engine.llm.activation_steering.worker import TOKEN_HEADER, WorkerState, make_handler
    state = WorkerState()
    state.model, state.tokenizer, state.spec = tiny_model(), FakeTokenizer(), {"path": "tiny"}
    ref: dict = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state, "secret", ref))
    ref["server"] = server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None, token="secret"):
        request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={TOKEN_HEADER: token, "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode()
    try:
        try:
            call("/health", token="wrong")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
        else:
            raise AssertionError("request without the token accepted")
        assert json.loads(call("/health"))["loaded"] == {"path": "tiny"}
        lines = [json.loads(line) for line in call("/generate", {
            "messages": [{"role": "user", "content": "hi"}], "options": {"temperature": 0, "num_predict": 4}}).splitlines()]
        assert lines[0]["type"] == "start" and lines[-1]["type"] == "done"
        assert json.loads(call("/steer", {"ffn": -1.0}))["ok"] is True
        assert state.controller.scales_for(0)[0] == -1.0
        try:
            call("/load", {"path": "/nonexistent/model"})
        except urllib.error.HTTPError as exc:
            assert exc.code in (400, 500) and json.loads(exc.read())["error"]
    finally:
        server.shutdown()


def _hook_counts(model) -> dict[str, list[int]]:
    """Forward hooks registered on every layer's attention and MLP module."""
    layers = core.find_decoder_layers(model)
    return {c: [len(core.component_module(layer, c)._forward_hooks) for layer in layers] for c in core.COMPONENTS}


def check_npy_and_safetensors_load_like_f32():
    import numpy
    from safetensors.torch import save_file
    rows = torch.randn(LAYERS, HIDDEN, generator=torch.Generator().manual_seed(4))
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        reference = core.load_directions(str(dirfiles.write_rows(folder / "d.f32", rows.tolist())), LAYERS, HIDDEN)
        numpy.save(folder / "d.npy", rows.numpy())
        save_file({"directions": rows, "other": torch.zeros(2, 2)}, str(folder / "d.safetensors"))
        for name in ("d.npy", "d.safetensors"):
            assert torch.equal(core.load_directions(str(folder / name), LAYERS, HIDDEN), reference), name
        for dtype, tol in ((torch.float16, 2e-3), (torch.bfloat16, 1e-2), (torch.float64, 1e-7)):
            save_file({"w": rows.to(dtype)}, str(folder / "h.safetensors"))
            loaded = core.load_directions(str(folder / "h.safetensors"), LAYERS, HIDDEN)
            assert torch.allclose(loaded, reference, atol=tol), dtype
            expected = core.normalize_rows(rows.to(dtype).float())           # exact up to the stored precision
            assert torch.allclose(loaded, expected, atol=1e-6), dtype
        numpy.save(folder / "h.npy", rows.numpy().astype("float16"))
        assert torch.allclose(core.load_directions(str(folder / "h.npy"), LAYERS, HIDDEN), reference, atol=2e-3)
        save_file({"directions": torch.randn(LAYERS + 1, HIDDEN)}, str(folder / "w.safetensors"))
        try:
            core.load_directions(str(folder / "w.safetensors"), LAYERS, HIDDEN)
        except core.SteeringError as exc:
            assert "another model" in str(exc)
        else:
            raise AssertionError("a .safetensors file of another model was accepted")


def check_hooks_only_on_selected_layers():
    model = tiny_model()
    ids = [1, 5, 9, 3]
    reference = logits_of(model, ids)
    controller = core.ScaleController(ffn=1.0, attn=-1.0)
    hooks = core.SteeringHooks(model, random_directions(), controller, layers=[0, 2]).attach()
    assert _hook_counts(model) == {"ffn": [1, 0, 1], "attn": [1, 0, 1]} and hooks.handle_count == 4
    selected = logits_of(model, ids)
    hooks.remove()
    assert _hook_counts(model) == {"ffn": [0, 0, 0], "attn": [0, 0, 0]}
    hooks = core.SteeringHooks(model, random_directions(), controller).attach()
    every = logits_of(model, ids)
    hooks.remove()
    assert not torch.allclose(selected, reference) and not torch.allclose(selected, every)
    try:
        core.SteeringHooks(model, random_directions(), controller, layers=[LAYERS])
    except core.SteeringError as exc:
        assert "layers" in str(exc)
    else:
        raise AssertionError("a layer the model does not have was accepted")


def check_zero_scale_registers_no_hooks_and_live_change_attaches_them():
    model = tiny_model()
    plain_tokens, plain_logits = _run(model, core.ScaleController(0.0, 0.0), 6)       # no SteeringHooks at all
    controller = core.ScaleController(ffn=0.0, attn=0.0)
    hooks = core.SteeringHooks(model, random_directions(), controller).attach()
    assert hooks.handle_count == 0 and _hook_counts(model) == {"ffn": [0] * LAYERS, "attn": [0] * LAYERS}
    seen = []                                                       # MLP hooks present during each forward pass
    probe = model.lm_head.register_forward_hook(lambda m, i, o: seen.append(sum(_hook_counts(model)["ffn"])))
    try:
        tokens, logits = _run(model, controller, 6)
        assert seen == [0] * 6 and tokens == plain_tokens
        assert all(torch.equal(a, b) for a, b in zip(logits, plain_logits))   # scale 0 = the plain model, bit for bit
        seen.clear()
        controller.configure(0.0, 0.0)
        tokens, logits = _run(model, controller, 6, live_at=1, live_value=8.0)  # the slider moves during the answer
        assert seen == [0, 0, LAYERS, LAYERS, LAYERS, LAYERS], seen
        assert torch.equal(logits[1], plain_logits[1]) and not torch.allclose(logits[2], plain_logits[2])
        assert sum(_hook_counts(model)["attn"]) == 0                  # the attention scale stayed 0
        seen.clear()
        _run(model, controller, 4, live_at=0, live_value=0.0)         # back to 0: detached from the next token
        assert seen == [LAYERS, 0, 0, 0], seen
    finally:
        probe.remove()
        hooks.remove()
    assert _hook_counts(model) == {"ffn": [0] * LAYERS, "attn": [0] * LAYERS}


def check_worker_build_and_sweep_jobs():
    from engine.llm.activation_steering.cli import DEFAULT_SYSTEM
    from engine.llm.activation_steering.directions import LayerSpecError
    from engine.llm.activation_steering.worker import WorkerState
    state = WorkerState()
    state.model, state.tokenizer, state.spec = tiny_model(), FakeTokenizer(), {"path": "tiny"}
    targets, contrasts = ["be brief", "one line"], ["explain at length", "write a lot", "unpaired"]

    def encode(prompt):
        messages = [{"role": "system", "content": DEFAULT_SYSTEM}, {"role": "user", "content": prompt}]
        return core.render_prompt(state.tokenizer, messages, enable_thinking=False)[0]
    expected = core.build_direction(state.model, encode, targets, contrasts, component="attn")
    with tempfile.TemporaryDirectory() as folder:
        # the chat steering is attached with a non-zero scale: the build must not see it
        state._load_direction(str(dirfiles.write_rows(Path(folder) / "chat.f32", random_directions().tolist())), "1-2")
        assert state.hooks.selected == [1, 2]
        state.controller.configure(ffn=5.0, attn=5.0)
        state.hooks.sync(5.0, 5.0)
        assert state.hooks.handle_count == 4
        events = []
        out = Path(folder) / "built.f32"
        state.build({"targets": targets, "contrasts": contrasts, "component": "attn", "out": str(out),
                     "metadata": {"model": "tiny", "component": "attn_out"}}, events.append)
        assert events[:2] == [{"type": "progress", "done": 1, "total": 2}, {"type": "progress", "done": 2, "total": 2}]
        assert events[-1] == {"type": "done", "path": str(out), "shape": [LAYERS, HIDDEN]}
        assert state.hooks.handle_count == 0
        built = core.load_directions(str(out), LAYERS, HIDDEN)
        assert torch.allclose(built, expected, atol=1e-6)
        assert dirfiles.read_metadata(out)["component"] == "attn_out"

        # sweep with the built direction on layer 0 only (override of the model's 1-2)
        state._load_direction(str(out), "1-2")
        events = []
        state.sweep({"prompts": ["hi", "yo"], "scales": [0.0, 8.0], "tokens": 5, "layers": "0"}, events.append)
        results = [e for e in events if e["type"] == "result"]
        assert [(r["prompt"], r["scale"]) for r in results] == [("hi", 0.0), ("hi", 8.0), ("yo", 0.0), ("yo", 8.0)]
        assert events[-1] == {"type": "done"} and all(r["words"] == len(r["text"].split()) for r in results)
        reference = list(core.sweep(state.model, state.tokenizer, built, ["hi"], [0.0, 8.0], 5, system=DEFAULT_SYSTEM,
                                    layers=[0]))
        assert [r["text"] for r in results[:2]] == [r["text"] for r in reference]
        assert state.hooks.handle_count == 0 and sum(sum(v) for v in _hook_counts(state.model).values()) == 0
        try:
            state.sweep({"prompts": ["hi"], "scales": [1.0], "layers": "7"}, events.append)
        except LayerSpecError:
            pass
        else:
            raise AssertionError("a layer override outside the model was accepted")
        state._load_direction("")
        try:
            state.sweep({"prompts": ["hi"], "scales": [1.0]}, events.append)
        except core.SteeringError as exc:
            assert "direction file" in str(exc)
        else:
            raise AssertionError("sweep without a direction file")


def check_worker_lab_endpoints_refused_while_generating():
    import json
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer
    from engine.llm.activation_steering.worker import TOKEN_HEADER, WorkerState, make_handler
    state = WorkerState()
    state.model, state.tokenizer, state.spec = tiny_model(), FakeTokenizer(), {"path": "tiny"}
    ref: dict = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state, "k", ref))
    ref["server"] = server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body):
        request = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={TOKEN_HEADER: "k"})
        with urllib.request.urlopen(request, timeout=60) as response:
            return [json.loads(line) for line in response.read().decode().splitlines()]
    try:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "v.f32"
            lines = call("/build", {"targets": ["a"], "contrasts": ["b"], "out": str(out)})
            assert lines[-1]["type"] == "done" and out.exists()
            state._load_direction(str(out))
            lines = call("/sweep", {"prompts": ["a"], "scales": [0, 1], "tokens": 3})
            assert [line["type"] for line in lines] == ["result", "result", "done"]
            state.generation_lock.acquire()
            state.generating = True                              # a chat answer is being written
            try:
                call("/sweep", {"prompts": ["a"], "scales": [1]})
            except urllib.error.HTTPError as exc:
                assert exc.code == 409 and "chat answer" in json.loads(exc.read())["error"]
            else:
                raise AssertionError("sweep accepted during a chat answer")
            finally:
                state.generating = False
                state.generation_lock.release()
            lines = call("/sweep", {"prompts": ["a"], "scales": [1], "layers": "99"})
            assert lines == [{"type": "error", "error": lines[0]["error"]}] and "does not exist" in lines[0]["error"]
    finally:
        server.shutdown()


CHECKS = [value for name, value in sorted(globals().items()) if name.startswith("check_") and callable(value)]


def save_tiny_folder(path: str) -> None:
    """A tiny Qwen2 model + tokenizer saved as a Hugging Face folder (for the worker process test)."""
    global VOCAB
    VOCAB = 128                                               # the character tokenizer uses ids up to ~96
    model, tokenizer = tiny_model("qwen2"), real_tokenizer()
    model.generation_config.eos_token_id = 0
    model.save_pretrained(path)
    tokenizer.save_pretrained(path)


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--save-tiny":
        save_tiny_folder(sys.argv[2])
        return 0
    failures = 0
    for check in CHECKS:
        try:
            check()
            print(f"PASS {check.__name__}")
        except Exception:                                       # noqa: BLE001
            failures += 1
            print(f"FAIL {check.__name__}\n{traceback.format_exc()}")
    print("ALL OK" if not failures else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
