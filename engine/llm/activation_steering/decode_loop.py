"""
INF-7: CarlEgid's own decode loop on the PyTorch path (steering.decode_loop, off until its GPU run:
scripts/bench/inf7_decode_bench.py). It answers for the steering worker, so for every user of it: a steered chat, a
run's adapter served through PyTorch, and the evaluation gate (its "steered" source, the Arena's turns). With the
switch off the worker never imports this module.

transformers' generate step costs about twice the GPU work of a 4-bit decode token in Python and launch overhead
(59.5 tokens/s on Qwen3-1.7B NF4 where Unsloth's own loop reaches 116; ours is measured later). The loop removes it:

  - a STATIC KV cache in windows of CHUNK, then powers of two positions, grown (its content kept) only when an answer
    needs more, and kept between answers;
  - the WHOLE decode step (embedding, every layer, the steering, the last norm, lm_head) captured in ONE CUDA graph
    per window and replayed per token: attention reads only the window, so an early token does not read the whole
    allocation;
  - the linear layers called directly (decode_linears.py): for one token the 4-bit GEMV of bitsandbytes without
    its Python wrapper, or INF-8's INT4 GEMV (int4_gemv.py, steering.decode_int4).

The maths is the model's own: the layers' norm modules, the model's rotary table and the same attention
(scores in the model dtype, softmax in fp32). Steering: the forward hooks of the attention / MLP modules are honoured
(steer_core.SteeringHooks registers them only while a scale is non-zero). Eagerly any hook is called as PyTorch
would call it; in a CUDA graph the SteeringHooks are applied with the scales as GPU tensors refreshed before every
replay (the live /steer value included), and a hook of any other kind makes that step eager.

Families: llama, mistral, qwen2, qwen3 (decoder-only, the usual names), plain, bitsandbytes 4-bit or with a peft LoRA
adapter. Anything else, a sliding window shorter than the answer, or ANY error: the current path
(steer_core.generate_tokens) answers instead, from the tokens already given, and the reason is logged once
(OwnDecode). On the CPU the same loop runs without graphs (the tests check its greedy tokens against the current
path's on a tiny Qwen3).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from typing import Callable, Iterable, Iterator

import torch

from engine.llm.activation_steering import decode_linears, steer_core
from engine.llm.activation_steering.decode_linears import Unsupported

FAMILIES = ("llama", "mistral", "qwen2", "qwen3")
ROPE_TYPES = ("default", "linear", "llama3", "yarn")       # a table by position (dynamic / longrope: by length)
CHUNK = 256                                                 # the cache grows by this many positions
MAX_GRAPHS = 16                                             # windows x steering shapes kept captured


@dataclass
class Layer:
    attn: torch.nn.Module
    mlp: torch.nn.Module
    input_norm: torch.nn.Module
    post_norm: torch.nn.Module
    q: Callable
    k: Callable
    v: Callable
    o: Callable
    gate: Callable
    up: Callable
    down: Callable
    act: Callable
    q_norm: torch.nn.Module | None
    k_norm: torch.nn.Module | None
    window: int | None


def _causal_lm(model):
    return model.get_base_model() if hasattr(model, "get_base_model") else model


def _window(attn, config) -> int | None:
    found = getattr(attn, "sliding_window", None)
    if found:
        return int(found)
    if getattr(config, "model_type", "") == "mistral" or getattr(config, "use_sliding_window", False):
        return int(getattr(config, "sliding_window", 0) or 0) or None
    return None


def _bucket(length: int) -> int:
    """The attention window of a position count: CHUNK, then powers of two."""
    window = CHUNK
    while window < length:
        window *= 2
    return window


class DecodeRunner:
    """The static cache, the layers as callables, the forward pass and the captured decode graphs of ONE model."""

    def __init__(self, model, int4: bool = False, source_dir: str | None = None, graphs: bool | None = None,
                 source: decode_linears.WeightSource | None = None):
        lm = _causal_lm(model)
        config = getattr(lm, "config", None)
        family = getattr(config, "model_type", "")
        if family not in FAMILIES:
            raise Unsupported(f"model type {family or type(lm).__name__} (the own loop covers {', '.join(FAMILIES)})")
        decoder = getattr(lm, "model", None)
        self.rotary = getattr(decoder, "rotary_emb", None)
        rope = str(getattr(self.rotary, "rope_type", "default") or "default")
        if self.rotary is None or rope not in ROPE_TYPES:
            raise Unsupported(f"rotary embedding {rope if self.rotary is not None else 'per layer'}")
        self.model, self.config = model, config
        self.embed, self.norm = decoder.embed_tokens, decoder.norm
        self.lm_head = lm.get_output_embeddings()
        self.device, self.dtype = self.embed.weight.device, self.embed.weight.dtype
        self.heads = int(config.num_attention_heads)
        self.kv_heads = int(getattr(config, "num_key_value_heads", None) or self.heads)
        self.source = source or (decode_linears.WeightSource(source_dir) if int4 else None)
        names = {id(module): name for name, module in model.named_modules()}
        self.layers = [self._layer(layer, names) for layer in decoder.layers]
        first = decoder.layers[0].self_attn
        self.head_dim = int(getattr(first, "head_dim", None) or config.hidden_size // self.heads)
        self.scaling = float(getattr(first, "scaling", None) or self.head_dim ** -0.5)
        self.graphs = self.device.type == "cuda" if graphs is None else bool(graphs and self.device.type == "cuda")
        self.capacity = 0
        self.keys: list[torch.Tensor] = []
        self.values: list[torch.Tensor] = []
        self.captured: dict[tuple, tuple] = {}
        self.eager_steps = self.graph_steps = 0

    def _layer(self, layer, names: dict) -> Layer:
        attn, mlp = layer.self_attn, layer.mlp
        missing = [n for n in ("q_proj", "k_proj", "v_proj", "o_proj") if not hasattr(attn, n)] + \
                  [n for n in ("gate_proj", "up_proj", "down_proj", "act_fn") if not hasattr(mlp, n)]
        if missing:
            raise Unsupported(f"a decoder layer without {', '.join(missing)}")
        if attn._forward_pre_hooks or mlp._forward_pre_hooks:
            raise Unsupported("forward pre-hooks on a decoder layer")

        def linear(module):
            return decode_linears.build(module, names.get(id(module), ""), self.source)
        return Layer(attn, mlp, layer.input_layernorm, layer.post_attention_layernorm,
                     linear(attn.q_proj), linear(attn.k_proj), linear(attn.v_proj), linear(attn.o_proj),
                     linear(mlp.gate_proj), linear(mlp.up_proj), linear(mlp.down_proj), mlp.act_fn,
                     getattr(attn, "q_norm", None), getattr(attn, "k_norm", None), _window(attn, self.config))

    # ------------------------------------------------------------------------------------------------------------
    # The cache and the rotary table

    def reserve(self, positions: int) -> None:
        """Room for `positions` tokens: the cache grows to the next window (CHUNK, then powers of two) keeping what
        it holds, and the graphs captured on the old one are dropped. Kept between answers: a later answer of the
        same length allocates and captures nothing."""
        windows = [layer.window for layer in self.layers if layer.window]
        if windows and positions > min(windows):
            raise Unsupported(f"a sliding window of {min(windows)} positions, the answer needs {positions}")
        if positions > self.capacity:
            with torch.inference_mode():
                self._allocate(_bucket(positions))

    def _allocate(self, capacity: int) -> None:
        shape = (1, self.kv_heads, capacity, self.head_dim)
        self.captured.clear()
        old_keys, old_values, held = self.keys, self.values, self.capacity
        self.keys = [torch.zeros(shape, dtype=self.dtype, device=self.device) for _ in self.layers]
        self.values = [torch.zeros(shape, dtype=self.dtype, device=self.device) for _ in self.layers]
        for new, old in zip(self.keys + self.values, old_keys + old_values):
            new[:, :, :held].copy_(old)
        del old_keys, old_values
        everywhere = torch.arange(capacity, device=self.device)
        cos, sin = self.rotary(self.keys[0], everywhere.unsqueeze(0))
        self.cos, self.sin = cos[0], sin[0]                            # [capacity, head_dim], the model's values
        self.slots = everywhere
        self.capacity = capacity
        self.token = torch.zeros((1, 1), dtype=torch.long, device=self.device)
        self.position = torch.zeros((1,), dtype=torch.long, device=self.device)
        self.scales = {"ffn": torch.zeros((), dtype=torch.float32, device=self.device),
                       "attn": torch.zeros((), dtype=torch.float32, device=self.device)}

    # ------------------------------------------------------------------------------------------------------------
    # The forward pass (T tokens at `positions`, attention over the first `window` slots)

    def _attention(self, index: int, layer: Layer, x: torch.Tensor, positions: torch.Tensor, window: int):
        tokens = x.shape[1]
        q = layer.q(x).view(1, tokens, -1, self.head_dim)
        k = layer.k(x).view(1, tokens, -1, self.head_dim)
        v = layer.v(x).view(1, tokens, -1, self.head_dim)
        if layer.q_norm is not None:
            q, k = layer.q_norm(q), layer.k_norm(k)
        q, k, v = q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2)
        cos, sin = self.cos.index_select(0, positions), self.sin.index_select(0, positions)
        q = q * cos + steer_rotate(q) * sin
        k = k * cos + steer_rotate(k) * sin
        self.keys[index].index_copy_(2, positions, k)
        self.values[index].index_copy_(2, positions, v)
        keys = self.keys[index][:, :, :window].unsqueeze(2)                  # [1, kv, 1, W, D]
        values = self.values[index][:, :, :window].unsqueeze(2)
        group = self.heads // self.kv_heads
        query = q.reshape(1, self.kv_heads, group, tokens, self.head_dim)    # head h reads kv head h // group
        scores = torch.matmul(query, keys.transpose(-1, -2)) * self.scaling  # [1, kv, group, T, W]
        allowed = self.slots[:window].unsqueeze(0) <= positions.unsqueeze(1)
        scores = scores.masked_fill(~allowed, float("-inf"))
        weights = torch.softmax(scores, dim=-1, dtype=torch.float32).to(q.dtype)
        out = torch.matmul(weights, values).reshape(1, self.heads, tokens, self.head_dim)
        return layer.o(out.transpose(1, 2).reshape(1, tokens, -1))

    def forward(self, ids: torch.Tensor, positions: torch.Tensor, window: int, steer: dict | None = None):
        """Logits [1, vocab] of the last of the tokens `ids` [1, T] at `positions` [T]. `steer` None: the modules'
        forward hooks are called as PyTorch calls them; a dict {(layer, component): [directions]}: the steering
        applied with the GPU scale tensors (the graph form)."""
        h = self.embed(ids)
        for index, layer in enumerate(self.layers):
            x = layer.input_norm(h)
            out = self._attention(index, layer, x, positions, window)
            out = self._hooked(layer.attn, (), out, index, "attn", steer, tuple_output=True)
            h = h + out
            x = layer.post_norm(h)
            out = layer.down(layer.act(layer.gate(x)) * layer.up(x))
            out = self._hooked(layer.mlp, (x,), out, index, "ffn", steer, tuple_output=False)
            h = h + out
        return self.lm_head(self.norm(h[:, -1:]))[:, -1]

    def _hooked(self, module, inputs, out, index: int, component: str, steer, tuple_output: bool):
        if steer is not None:
            for directions in steer.get((index, component), ()):
                out = project(out, directions[index], self.scales[component])
            return out
        if not module._forward_hooks:
            return out
        value = (out, None) if tuple_output else out
        for hook_id, hook in list(module._forward_hooks.items()):
            if hook_id in getattr(module, "_forward_hooks_with_kwargs", {}):
                result = hook(module, inputs, {}, value)
            else:
                result = hook(module, inputs, value)
            if result is not None:
                value = result
        return value[0] if tuple_output else value

    # ------------------------------------------------------------------------------------------------------------
    # Prefill and one decode step

    def prefill(self, ids: list[int]) -> torch.Tensor:
        self.reserve(len(ids))
        tokens = torch.tensor([ids], dtype=torch.long, device=self.device)
        positions = torch.arange(len(ids), device=self.device)
        self.eager_steps += 1
        return self.forward(tokens, positions, _bucket(len(ids)))

    def step(self, token: int, position: int, controller=None) -> torch.Tensor:
        """Logits of `token` at `position` (the cache holds every position before it)."""
        self.reserve(position + 1)
        window = _bucket(position + 1)
        steer = self.graph_steering(controller) if self.graphs else None
        if not self.graphs or steer is None:
            self.eager_steps += 1
            ids = torch.tensor([[token]], dtype=torch.long, device=self.device)
            return self.forward(ids, torch.tensor([position], device=self.device), window)
        self.token.fill_(token)
        self.position.fill_(position)
        if controller is not None:
            self.scales["ffn"].fill_(float(controller.ffn))
            self.scales["attn"].fill_(float(controller.attn))
        key = (window, tuple(sorted((k, tuple(id(d) for d in v)) for k, v in steer.items())))
        if key not in self.captured:
            self._capture(key, window, steer)
        graph, logits = self.captured[key]
        graph.replay()
        self.graph_steps += 1
        return logits

    def graph_steering(self, controller) -> dict | None:
        """{(layer, component): [direction tables]} of the SteeringHooks now registered, or None when a module
        carries a hook that is not one of theirs (that step runs eagerly)."""
        plan: dict = {}
        count = 0
        for hooks in list(getattr(controller, "hook_sets", ()) or ()):
            active = list(getattr(hooks, "_handles", {}) or {})
            for component in active:
                for index in hooks.selected:
                    plan.setdefault((index, component), []).append(hooks.directions)
                    count += 1
        registered = sum(len(layer.attn._forward_hooks) + len(layer.mlp._forward_hooks) for layer in self.layers)
        return plan if registered == count else None

    def _capture(self, key: tuple, window: int, steer: dict) -> None:
        if len(self.captured) >= MAX_GRAPHS:
            self.captured.clear()
        pool = getattr(self, "_pool", None) or torch.cuda.graph_pool_handle()
        self._pool = pool
        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):                      # warm-up: lazy inits and the Triton compile outside
            for _ in range(2):                               # the capture; it writes the same K / V slot again
                self.forward(self.token, self.position, window, steer)
        torch.cuda.current_stream().wait_stream(stream)
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, pool=pool):
            logits = self.forward(self.token, self.position, window, steer)
        self.captured[key] = (graph, logits)


def steer_rotate(x: torch.Tensor) -> torch.Tensor:
    """rotate_half of the rotary embedding (the second half negated, then the first)."""
    half = x.shape[-1] // 2
    return torch.cat((-x[..., half:], x[..., :half]), dim=-1)


def project(y: torch.Tensor, direction: torch.Tensor, scale: torch.Tensor) -> torch.Tensor:
    """steer_core.project with the scale a GPU tensor (read at replay, so a live change needs no new capture)."""
    y32 = y.float()
    d = direction.to(device=y.device, dtype=torch.float32)
    coeff = y32 @ d
    return (y32 - scale * coeff.unsqueeze(-1) * d).to(y.dtype)


def generate_tokens(runner: DecodeRunner, input_ids: list[int], controller, options: steer_core.SamplingOptions,
                    eos_ids: Iterable[int] = (), should_stop: Callable[[], bool] | None = None
                    ) -> Iterator[tuple[int, float, float]]:
    """steer_core.generate_tokens on the own loop: the same scales per token, the same sampling (sample_next, the
    same seeded generator), the same stop rules. Yields (token id, ffn scale, attn scale)."""
    eos = set(int(i) for i in eos_ids)
    generator = torch.Generator().manual_seed(options.seed) if options.seed is not None else None
    sequence = list(input_ids)
    with torch.inference_mode():
        for step in range(options.max_new_tokens):
            ffn, attn = controller.begin_token(step)
            for hooks in list(controller.hook_sets):
                hooks.sync(ffn, attn)
            if step == 0:
                logits = runner.prefill(sequence)
            else:
                logits = runner.step(sequence[-1], len(sequence) - 1, controller)
            token = steer_core.sample_next(logits[0], sequence, options, generator)
            sequence.append(token)
            yield token, ffn, attn
            if token in eos or (should_stop is not None and should_stop()):
                return


def _stderr(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


class OwnDecode:
    """The worker's side of the switch: the runner built at the first answer and kept, the fallback to the current
    path on any error (each reason logged once), and what it did (status, for /health)."""

    def __init__(self, int4: bool = False, source_dir: str | None = None, log: Callable[[str], None] = _stderr):
        self.int4, self.source_dir, self.log = bool(int4), source_dir, log
        self.runner: DecodeRunner | None = None
        self.disabled = ""                                   # why the own loop is off for this model
        self.logged: set[str] = set()
        self.answers = {"own": 0, "fallback": 0}

    def _note(self, reason: str, then: str = "the current path answers instead") -> None:
        if reason not in self.logged:
            self.logged.add(reason)
            self.log(f"own decode loop: {reason}; {then}")

    def _build(self, model) -> DecodeRunner:
        """The runner; INF-8's INT4 copies that do not fit the VRAM: the runner on the 4-bit GEMV instead."""
        with torch.inference_mode():
            try:
                return DecodeRunner(model, int4=self.int4, source_dir=self.source_dir)
            except torch.cuda.OutOfMemoryError as exc:
                if not self.int4:
                    raise
                self._note(f"the INT4 copies do not fit the VRAM ({exc})", "the 4-bit GEMV instead")
                self.int4 = False
                torch.cuda.empty_cache()
                return DecodeRunner(model, source_dir=self.source_dir)

    def status(self) -> dict:
        runner = self.runner
        return {"int4": self.int4, "disabled": self.disabled, "answers": dict(self.answers),
                "graph_steps": runner.graph_steps if runner else 0, "eager_steps": runner.eager_steps if runner else 0,
                "int4_from": dict(runner.source.used) if runner and runner.source else {}}

    def tokens(self, model, input_ids: list[int], controller, options: steer_core.SamplingOptions,
               eos_ids: Iterable[int] = (), should_stop: Callable[[], bool] | None = None
               ) -> Iterator[tuple[int, float, float]]:
        given: list[int] = []
        if not self.disabled:
            try:
                if self.runner is None:
                    self.runner = self._build(model)
                for item in generate_tokens(self.runner, input_ids, controller, options, eos_ids, should_stop):
                    given.append(item[0])
                    yield item
                self.answers["own"] += 1
                return
            except Exception as exc:                         # noqa: BLE001 - any failure: the current path
                reason = f"{type(exc).__name__}: {exc}"
                if not isinstance(exc, Unsupported) or self.runner is None:
                    self.disabled = reason                   # a failure, or a model not covered: not tried again
                    self.runner = None                       # its cache and graphs freed
                self._note(reason)                           # (Unsupported with a runner: this answer only)
        self.answers["fallback"] += 1
        rest = options.max_new_tokens - len(given)
        if rest <= 0:
            return
        yield from steer_core.generate_tokens(model, list(input_ids) + given, controller,
                                              replace(options, max_new_tokens=rest), eos_ids, should_stop,
                                              first_step=len(given))
