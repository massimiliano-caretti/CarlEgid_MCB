"""
Directional steering on PyTorch / transformers models (runs ONLY inside the worker process).

The edit is ds4's linear rule, applied to the output of the attention and/or MLP block of every
decoder layer, or of the selected ones (before it is added to the residual stream):

    y = y - scale * d * dot(d, y)          d = unit direction of the layer

Positive scale removes the direction, negative scale amplifies it, 0 = unchanged output.
Useful range to start with: -1..2; strong values collapse the model into repetition.
Intended for style and behaviour (verbosity, tone, formality). Refusal ablation is not a
supported use.

Contents: direction loading, forward hooks (registered only while their component's scale is
non-zero: zero overhead at scale 0), a per-token scale controller (constant, schedule, live
updates), a token-by-token generation loop with KV cache, the direction builder and the scale
sweep helper.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator

import torch

from engine.llm.activation_steering.directions import DirectionFileError, check_size, read_rows

COMPONENTS = ("ffn", "attn")
ATTENTION_NAMES = ("self_attn", "attention", "attn", "self_attention")
MLP_NAMES = ("mlp", "feed_forward", "ffn", "block_sparse_moe")


class SteeringError(RuntimeError):
    """Clear, user-facing error of the steering worker."""


# ---------------------------------------------------------------------------
# Directions
# ---------------------------------------------------------------------------

def normalize_rows(directions: torch.Tensor) -> torch.Tensor:
    """Unit rows in float32; zero rows stay zero (no steering on that layer)."""
    directions = directions.float()
    norms = directions.norm(dim=-1, keepdim=True)
    return torch.where(norms > 0, directions / norms.clamp_min(1e-30), torch.zeros_like(directions))


def load_directions(path: str, n_layers: int, hidden: int, device: torch.device | str = "cpu") -> torch.Tensor:
    """
    Direction file (.f32 ds4-compatible, .npy or .safetensors) -> float32 tensor [n_layers, hidden] on the
    model device, re-normalized per layer. A file of another shape (another model, e.g. 46 rows for a
    36-layer model) is rejected.
    """
    try:
        check_size(path, n_layers, hidden)
        rows = read_rows(path, n_layers, hidden, renormalize=False)
    except DirectionFileError as exc:
        raise SteeringError(str(exc)) from exc
    return normalize_rows(torch.tensor(rows, dtype=torch.float32)).to(device)


def project(y: torch.Tensor, direction: torch.Tensor, scale: float) -> torch.Tensor:
    """
    y - scale * d * dot(d, y) along the hidden (last) dimension, for y of shape [..., hidden]
    (e.g. [batch, seq, hidden]). Computed in float32, cast back to the dtype of y.
    """
    y32 = y.float()
    d = direction.to(device=y.device, dtype=torch.float32)
    coeff = y32 @ d                                     # [batch, seq]
    return (y32 - scale * coeff.unsqueeze(-1) * d).to(y.dtype)


# ---------------------------------------------------------------------------
# Locating the decoder layers
# ---------------------------------------------------------------------------

def find_decoder_layers(model) -> torch.nn.ModuleList:
    """The decoder layers of common architectures (Llama, Qwen2/3, Mistral, Gemma, Phi, GPT-NeoX...)."""
    candidates = []
    inner = getattr(model, "model", None)
    if inner is not None:
        candidates += [getattr(inner, "layers", None), getattr(getattr(inner, "language_model", None), "layers", None),
                       getattr(getattr(inner, "decoder", None), "layers", None)]
    for attribute in ("gpt_neox", "transformer"):
        base = getattr(model, attribute, None)
        if base is not None:
            candidates += [getattr(base, "layers", None), getattr(base, "h", None)]
    for candidate in candidates:
        if isinstance(candidate, torch.nn.ModuleList) and len(candidate):
            return candidate
    config = getattr(model, "config", None)
    expected = getattr(getattr(config, "text_config", None) or config, "num_hidden_layers", None)
    for name, module in model.named_modules():                 # generic fallback: the ModuleList of the right length
        if isinstance(module, torch.nn.ModuleList) and expected and len(module) == expected:
            return module
    raise SteeringError(f"{type(model).__name__}: decoder layers not found (supported: model.model.layers[i] with "
                        f"self_attn / mlp, as in Llama, Qwen2, Qwen3, Mistral, Gemma)")


def component_module(layer, component: str):
    names = ATTENTION_NAMES if component == "attn" else MLP_NAMES
    for name in names:
        module = getattr(layer, name, None)
        if isinstance(module, torch.nn.Module):
            return module
    raise SteeringError(f"{type(layer).__name__}: no {'attention' if component == 'attn' else 'MLP'} module "
                        f"(looked for {', '.join(names)})")


def model_shape(model) -> tuple[int, int]:
    """(decoder layers, hidden size) = the shape a direction file must have."""
    config = getattr(model, "config", None)
    text = getattr(config, "text_config", None) or config
    return len(find_decoder_layers(model)), int(getattr(text, "hidden_size"))


# ---------------------------------------------------------------------------
# Per-token scale
# ---------------------------------------------------------------------------

def schedule_value(schedule: dict | list | None, step: int, default: float) -> float:
    """
    Scale of the token `step` (0 = the first generated token, its forward pass includes the prompt).
      None / {"type": "constant"}             -> default
      [a, b, c] or {"type": "list", "values"} -> one value per token, the last one repeats
      {"type": "linear", "start", "end", "tokens"} -> linear ramp over `tokens` tokens, then `end`
    """
    if not schedule:
        return default
    if isinstance(schedule, list):
        schedule = {"type": "list", "values": schedule}
    kind = schedule.get("type", "constant")
    if kind == "list":
        values = [float(v) for v in schedule.get("values") or []]
        return values[min(step, len(values) - 1)] if values else default
    if kind == "linear":
        start = float(schedule.get("start", default))
        end = float(schedule.get("end", default))
        tokens = max(1, int(schedule.get("tokens", 1)))
        return end if step >= tokens else start + (end - start) * step / tokens
    return default


class ScaleController:
    """
    Mutable scales read by the hooks. The generation loop calls begin_token() before every forward
    pass; a live update (set_live, from another thread) takes effect at the next token.
    """

    def __init__(self, ffn: float = 1.0, attn: float = 0.0, schedule: dict | list | None = None):
        self._lock = threading.Lock()
        self.hook_sets: list["SteeringHooks"] = []          # synced by generate_tokens before every forward pass
        self.configure(ffn, attn, schedule)

    def configure(self, ffn: float = 1.0, attn: float = 0.0, schedule: dict | list | None = None) -> None:
        with self._lock:
            self.base_ffn, self.base_attn, self.schedule = float(ffn), float(attn), schedule
            self.live_ffn: float | None = None
            self.live_attn: float | None = None
            self.ffn, self.attn = self.base_ffn, self.base_attn
            self.history: list[tuple[int, float, float]] = []

    def set_live(self, ffn: float | None = None, attn: float | None = None) -> None:
        with self._lock:
            if ffn is not None:
                self.live_ffn = float(ffn)
            if attn is not None:
                self.live_attn = float(attn)

    def scales_for(self, step: int) -> tuple[float, float]:
        with self._lock:
            target = (self.schedule or {}).get("target", "ffn") if isinstance(self.schedule, dict) else "ffn"
            ffn = schedule_value(self.schedule, step, self.base_ffn) if target == "ffn" else self.base_ffn
            attn = schedule_value(self.schedule, step, self.base_attn) if target == "attn" else self.base_attn
            if self.live_ffn is not None:
                ffn = self.live_ffn
            if self.live_attn is not None:
                attn = self.live_attn
            return ffn, attn

    def begin_token(self, step: int) -> tuple[float, float]:
        self.ffn, self.attn = self.scales_for(step)
        self.history.append((step, self.ffn, self.attn))
        return self.ffn, self.attn

    def scale(self, component: str) -> float:
        return self.attn if component == "attn" else self.ffn


# ---------------------------------------------------------------------------
# Hooks
# ---------------------------------------------------------------------------

class SteeringHooks:
    """
    Forward hooks on the attention and MLP outputs of the selected decoder layers (default: all).
    A component's hooks are registered only while its scale is non-zero: sync() runs in the generation
    thread before every forward pass (generate_tokens), never from the HTTP thread, so a live change
    0 -> x registers them for the next token and x -> 0 removes them (the plain model path, no overhead).
    """

    def __init__(self, model, directions: torch.Tensor, controller: ScaleController,
                 components: Iterable[str] = COMPONENTS, layers: Iterable[int] | None = None):
        layers_list = find_decoder_layers(model)
        if directions.shape[0] != len(layers_list):
            raise SteeringError(f"direction has {directions.shape[0]} rows, the model has {len(layers_list)} layers")
        selected = sorted(set(range(len(layers_list)) if layers is None else (int(i) for i in layers)))
        if not selected or selected[0] < 0 or selected[-1] >= len(layers_list):
            raise SteeringError(f"layers {selected}: the model has {len(layers_list)} layers (0-{len(layers_list) - 1})")
        self.layers = layers_list
        self.selected = selected
        self.directions = directions
        self.controller = controller
        self.components = tuple(components)
        self._modules = {c: [(i, component_module(layers_list[i], c)) for i in selected] for c in self.components}
        self._handles: dict[str, list] = {}

    def attach(self) -> "SteeringHooks":
        """Follows the controller from now on (hooks registered for the components with a non-zero scale)."""
        self.remove()
        self.controller.hook_sets.append(self)
        self.sync(self.controller.ffn, self.controller.attn)
        return self

    def sync(self, ffn: float, attn: float) -> None:
        for component in self.components:
            scale = attn if component == "attn" else ffn
            if scale != 0.0 and component not in self._handles:
                self._handles[component] = [module.register_forward_hook(self._hook(index, component))
                                            for index, module in self._modules[component]]
            elif scale == 0.0 and component in self._handles:
                for handle in self._handles.pop(component):
                    handle.remove()

    @property
    def handle_count(self) -> int:
        return sum(len(handles) for handles in self._handles.values())

    def remove(self) -> None:
        for handles in self._handles.values():
            for handle in handles:
                handle.remove()
        self._handles.clear()
        if self in self.controller.hook_sets:
            self.controller.hook_sets.remove(self)

    def _hook(self, index: int, component: str) -> Callable:
        def hook(module, inputs, output):
            scale = self.controller.scale(component)
            if scale == 0.0:
                return None                                   # scale set to 0 outside generate_tokens: untouched
            direction = self.directions[index]
            if isinstance(output, tuple):                     # attention: (attn_output, attn_weights, ...)
                return (project(output[0], direction, scale),) + tuple(output[1:])
            if isinstance(output, torch.Tensor):
                return project(output, direction, scale)
            raise SteeringError(f"unsupported output type {type(output).__name__} of the {component} module")
        return hook


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

@dataclass
class SamplingOptions:
    temperature: float = 0.7
    top_p: float = 1.0
    top_k: int = 0
    min_p: float = 0.0
    repetition_penalty: float = 1.0
    repeat_last_n: int = 64                          # tokens the repetition penalty looks back at (Ollama's default)
    max_new_tokens: int = 1024
    seed: int | None = None

    @classmethod
    def from_ollama(cls, options: dict | None, max_new_tokens: int = 1024) -> "SamplingOptions":
        """Ollama option names (temperature, top_p, top_k, min_p, repeat_penalty, num_predict, seed)."""
        options = options or {}
        predict = options.get("num_predict")
        return cls(
            temperature=float(options.get("temperature", 0.7)), top_p=float(options.get("top_p", 1.0)),
            top_k=int(options.get("top_k", 0) or 0), min_p=float(options.get("min_p", 0.0) or 0.0),
            repetition_penalty=float(options.get("repeat_penalty", 1.0) or 1.0),
            repeat_last_n=int(options.get("repeat_last_n", 64)),
            max_new_tokens=int(predict) if isinstance(predict, int) and predict > 0 else max_new_tokens,
            seed=options.get("seed") if isinstance(options.get("seed"), int) else None)


def sample_next(logits: torch.Tensor, previous: list[int], options: SamplingOptions,
                generator: torch.Generator | None = None) -> int:
    """Next token from the last-position logits [vocab] (temperature 0 = greedy)."""
    logits = logits.float().clone()
    last_n = options.repeat_last_n                  # like Ollama: 0 = no penalty, -1 = the whole sequence
    window = previous if last_n < 0 else previous[-last_n:] if last_n > 0 else []
    if options.repetition_penalty and options.repetition_penalty != 1.0 and window:
        seen = torch.tensor(sorted(set(window)), device=logits.device)
        values = logits[seen]
        logits[seen] = torch.where(values > 0, values / options.repetition_penalty, values * options.repetition_penalty)
    if options.temperature <= 0:
        return int(torch.argmax(logits))
    logits = logits / options.temperature
    if options.top_k and options.top_k > 0:
        kth = torch.topk(logits, min(options.top_k, logits.numel())).values[-1]
        logits[logits < kth] = -math.inf
    probs = torch.softmax(logits, dim=-1)
    if options.min_p and options.min_p > 0:
        probs[probs < options.min_p * probs.max()] = 0
    if 0 < options.top_p < 1:
        sorted_probs, order = torch.sort(probs, descending=True)
        cumulative = torch.cumsum(sorted_probs, dim=-1)
        drop = cumulative - sorted_probs > options.top_p
        sorted_probs[drop] = 0
        probs = torch.zeros_like(probs).scatter(0, order, sorted_probs)
    probs = probs / probs.sum()
    return int(torch.multinomial(probs.cpu(), 1, generator=generator))


def generate_tokens(model, input_ids: list[int], controller: ScaleController, options: SamplingOptions,
                    eos_ids: Iterable[int] = (), should_stop: Callable[[], bool] | None = None,
                    first_step: int = 0) -> Iterator[tuple[int, float, float]]:
    """
    Token-by-token generation with KV cache. Before every forward pass the controller fixes the
    scales of that token (schedule / live value) and the hooks follow them (attached only for a
    non-zero scale). Yields (token id, ffn scale, attn scale). first_step: the schedule's step of the
    first token (INF-7's fallback goes on from the tokens the own loop already gave).
    """
    device = next(model.parameters()).device
    eos = set(int(i) for i in eos_ids)
    generator = torch.Generator().manual_seed(options.seed) if options.seed is not None else None
    sequence = list(input_ids)                       # prompt + generated tokens (the repetition window reads its end)
    past = None
    step_input = torch.tensor([input_ids], dtype=torch.long, device=device)
    with torch.inference_mode():
        for step in range(first_step, first_step + options.max_new_tokens):
            ffn, attn = controller.begin_token(step)
            for hooks in list(controller.hook_sets):     # zero overhead: only components with a non-zero scale
                hooks.sync(ffn, attn)
            output = model(input_ids=step_input, past_key_values=past, use_cache=True)
            past = output.past_key_values
            token = sample_next(output.logits[0, -1], sequence, options, generator)
            sequence.append(token)                       # one append per token, not a copy of the whole sequence
            yield token, ffn, attn
            if token in eos or (should_stop is not None and should_stop()):
                return
            step_input = torch.tensor([[token]], dtype=torch.long, device=device)


def eos_token_ids(model, tokenizer) -> list[int]:
    ids: set[int] = set()
    for source in (getattr(model, "generation_config", None), getattr(model, "config", None), tokenizer):
        value = getattr(source, "eos_token_id", None)
        if isinstance(value, int):
            ids.add(value)
        elif isinstance(value, (list, tuple)):
            ids.update(int(v) for v in value)
    return sorted(ids)


class TextStream:
    """
    Incremental detokenization: emits only complete characters (no half UTF-8 sequences).
    Only a small window of tokens is decoded again (the tokens of the last emitted piece + the new ones): text
    already emitted is never re-decoded, so a tokenizer that renders an earlier piece differently in a longer
    context (spaces, merges) cannot stall the stream and drop the rest of the answer.
    """

    def __init__(self, tokenizer):
        self._tokenizer = tokenizer
        self._ids: list[int] = []
        self._prefix = 0                      # start of the window (tokens before it are emitted for good)
        self._read = 0                        # tokens emitted so far

    def _decode(self, ids: list[int]) -> str:
        return self._tokenizer.decode(ids, skip_special_tokens=True) if ids else ""

    def _advance(self, final: bool) -> str:
        prefix_text = self._decode(self._ids[self._prefix:self._read])
        text = self._decode(self._ids[self._prefix:])
        if len(text) <= len(prefix_text) or (text.endswith("�") and not final):
            return ""                         # nothing new yet, or half a character
        new = text[len(prefix_text):]
        self._prefix, self._read = self._read, len(self._ids)
        return new

    def push(self, token: int) -> str:
        self._ids.append(token)
        return self._advance(final=False)

    def flush(self) -> str:
        return self._advance(final=True)


def render_prompt(tokenizer, messages: list[dict], tools: list[dict] | None = None,
                  enable_thinking: bool | None = None) -> tuple[list[int], bool]:
    """Prompt ids from the model's own chat template (+ tools); True if the prompt ends inside <think>."""
    kwargs = {}
    if enable_thinking is not None and "enable_thinking" in str(getattr(tokenizer, "chat_template", "") or ""):
        kwargs["enable_thinking"] = bool(enable_thinking)
    try:
        text = tokenizer.apply_chat_template(messages, tools=tools or None, add_generation_prompt=True,
                                             tokenize=False, **kwargs)
    except Exception as exc:
        raise SteeringError(f"the chat template of the model failed: {exc}") from exc
    ids = tokenizer(text, add_special_tokens=False)["input_ids"]
    return list(ids), text.rstrip().endswith("<think>")


# ---------------------------------------------------------------------------
# Direction builder (generic, like ds4's tools/build_direction.py)
# ---------------------------------------------------------------------------

def capture_last_token(model, input_ids: list[int], component: str = "ffn") -> torch.Tensor:
    """The chosen component's output at the LAST prompt token, per layer: float32 [layers, hidden]."""
    layers = find_decoder_layers(model)
    rows: list[torch.Tensor | None] = [None] * len(layers)
    handles = []
    for index, layer in enumerate(layers):
        def hook(module, inputs, output, index=index):
            tensor = output[0] if isinstance(output, tuple) else output
            rows[index] = tensor[0, -1].detach().float().cpu()
        handles.append(component_module(layer, component).register_forward_hook(hook))
    device = next(model.parameters()).device
    try:
        with torch.inference_mode():
            model(input_ids=torch.tensor([input_ids], dtype=torch.long, device=device), use_cache=False)
    finally:
        for handle in handles:
            handle.remove()
    return torch.stack(rows)


def build_direction(model, encode: Callable[[str], list[int]], targets: list[str], contrasts: list[str],
                    component: str = "ffn", pair_normalize: bool = False, orthogonalize: bool = True,
                    progress: Callable[[int, int], None] | None = None) -> torch.Tensor:
    """
    One unit direction per layer = normalize(mean(target) - mean(contrast)) of the component outputs at
    the last prompt token. Like ds4: optional average of normalized per-pair differences, and by default
    the component parallel to the contrast mean is removed. Returns float32 [layers, hidden].
    """
    if component not in COMPONENTS:
        raise SteeringError(f"component must be one of {COMPONENTS}")
    count = min(len(targets), len(contrasts))
    if not count:
        raise SteeringError("the target and contrast prompt lists must not be empty")
    target_sum = contrast_sum = pair_sum = None
    for index, (target, contrast) in enumerate(zip(targets[:count], contrasts[:count]), 1):
        good = capture_last_token(model, encode(target), component)
        bad = capture_last_token(model, encode(contrast), component)
        target_sum = good if target_sum is None else target_sum + good
        contrast_sum = bad if contrast_sum is None else contrast_sum + bad
        if pair_normalize:
            diff = normalize_rows(good - bad)
            pair_sum = diff if pair_sum is None else pair_sum + diff
        if progress:
            progress(index, count)
    contrast_mean = contrast_sum / count
    direction = normalize_rows(pair_sum / count if pair_normalize else target_sum / count - contrast_mean)
    if orthogonalize:
        base = normalize_rows(contrast_mean)
        direction = normalize_rows(direction - (direction * base).sum(-1, keepdim=True) * base)
    return direction


def sweep(model, tokenizer, directions: torch.Tensor, prompts: list[str], scales: list[float], tokens: int = 160,
          attn_scale: float = 0.0, system: str = "", enable_thinking: bool | None = False,
          layers: Iterable[int] | None = None) -> Iterator[dict]:
    """Greedy answers of every prompt at every FFN scale (to choose a scale): yields dicts with text and words."""
    controller = ScaleController()
    hooks = SteeringHooks(model, directions, controller, layers=layers).attach()
    eos = eos_token_ids(model, tokenizer)
    try:
        for prompt in prompts:
            messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
            ids, _ = render_prompt(tokenizer, messages, enable_thinking=enable_thinking)
            for scale in scales:
                controller.configure(ffn=scale, attn=attn_scale)
                out = [t for t, _, _ in generate_tokens(model, ids, controller, SamplingOptions(
                    temperature=0, max_new_tokens=tokens), eos)]
                text = tokenizer.decode(out, skip_special_tokens=True)
                yield {"prompt": prompt, "scale": scale, "text": text, "words": len(text.split())}
    finally:
        hooks.remove()
