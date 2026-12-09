"""The llama-server command line: features of the installed binary, speculation, arguments."""

from __future__ import annotations

import re
import socket
from dataclasses import dataclass, field



from typing import TYPE_CHECKING

from engine.llm.backends.llamacpp.kv_pool import PER_SLOT_FLAG, KvPool
from engine.llm.backends.llamacpp.moe_placement import placement_args

if TYPE_CHECKING:
    from engine.llm.backends.llamacpp.profile import ModelProfile


# Option names of Ollama that llama-server accepts in the request body under the same or another name
OPTION_NAMES = {"temperature": "temperature", "top_p": "top_p", "top_k": "top_k", "min_p": "min_p",
                "typical_p": "typical_p", "repeat_penalty": "repeat_penalty", "repeat_last_n": "repeat_last_n",
                "presence_penalty": "presence_penalty", "frequency_penalty": "frequency_penalty", "seed": "seed",
                "stop": "stop", "mirostat": "mirostat", "mirostat_tau": "mirostat_tau", "mirostat_eta": "mirostat_eta"}


@dataclass
class ServerFeatures:
    flags: set[str] = field(default_factory=set)
    flash_attn_takes_value: bool = False          # newer builds: --flash-attn on|off|auto
    spec_types: tuple[str, ...] = ()              # values of --spec-type listed by --help (speculative decoding)
    load_modes: tuple[str, ...] = ()              # values of --load-mode (b11xxx+: mmap / mlock / dio in one option)

    def has(self, flag: str) -> bool:
        return flag in self.flags


# Speculative decoding without a draft model (prompt lookup: n-grams of the prompt / of the text so far propose the
# next tokens, the model verifies them in one batch), in order of preference among the types a build lists
NGRAM_SPEC_TYPES = ("ngram-mod", "ngram-map-k", "ngram-simple", "ngram-cache")
SPEC_TYPE_VALUE = re.compile(r"\b(none|draft|eagle\d*|ngram(?:-[a-z0-9]+)*)\b")


def _spec_types(text: str) -> tuple[str, ...]:
    """The values --spec-type accepts, from the help text of the option (its line and its continuation lines)."""
    match = re.search(r"--spec-type\b(?P<body>.*?)(?=\n\s*-{1,2}[a-z]|\Z)", text, re.DOTALL)
    if not match:
        return ()
    body = match.group("body")
    listed = re.search(r"\[([a-z0-9|-]+)\]", body)                 # --spec-type [none|ngram-cache|...]
    quoted = re.findall(r"'([a-z0-9-]+)'", body)                  # values: 'none', 'ngram-simple'
    commas = re.match(r"\s+([a-z0-9-]+(?:,[a-z0-9-]+)+)", body)    # b11xxx: --spec-type none,draft-mtp,...
    if commas:
        values = commas.group(1).split(",")
    elif listed:
        values = listed.group(1).split("|")
    elif quoted:
        values = quoted
    else:                                                          # free text: only n-gram type names
        values = [v for v in SPEC_TYPE_VALUE.findall(body) if v.startswith("ngram")]
    found: list[str] = []
    for value in values:
        if value not in found:
            found.append(value)
    return tuple(found)


# An option line of --help: its names, then (after two or more spaces) its description
OPTION_LINE = re.compile(r"^\s*(?P<names>-[^\n]*?)(?:\s{2,}|\t)(?P<text>[^\n]*)$", re.MULTILINE)
FLAG = re.compile(r"(?<![\w-])(--[a-z0-9][a-z0-9-]*)")


def removed_flags(text: str) -> set[str]:
    """Options newer builds still list only to say "the argument has been removed" (passing one stops the server)."""
    removed: set[str] = set()
    for match in OPTION_LINE.finditer(text):
        if "has been removed" in match.group("text"):
            removed.update(FLAG.findall(match.group("names")))
    return removed


def _load_modes(text: str) -> tuple[str, ...]:
    """The values --load-mode lists, one per "- <mode>:" line of its help (auto, none, mmap, mlock, mmap+mlock, dio)."""
    match = re.search(r"--load-mode\b(?P<body>.*?)(?=\n-{1,2}[a-z]|\Z)", text, re.DOTALL)
    return tuple(dict.fromkeys(re.findall(r"^\s+- ([a-z+]+):", match.group("body"), re.MULTILINE))) if match else ()


def parse_help(text: str) -> ServerFeatures:
    flags = set(FLAG.findall(text)) - removed_flags(text)
    takes_value = bool(re.search(r"--flash-attn\s+\[?on\|off|'on', 'off',? or 'auto'|--flash-attn\s+FA\b", text))
    return ServerFeatures(flags, takes_value, _spec_types(text) if "--spec-type" in flags else (),
                          _load_modes(text) if "--load-mode" in flags else ())


def speculation_args(features: ServerFeatures, mode: str = "auto", draft_path: str | None = None,
                     draft_max: int = 0) -> list[str]:
    """
    Speculative decoding flags of llama-server, only for options this build lists in --help (never assumed):
      - a draft model configured (llamacpp.draft_model, a readable GGUF) and --model-draft supported: draft model;
      - otherwise prompt-lookup (n-gram) speculation when --spec-type lists an n-gram type;
      - nothing when off or when the build supports neither.
    draft_max > 0 sets the most tokens drafted per step with the option this build lists for the chosen kind
    (current builds: --spec-draft-n-max / --spec-ngram-<type>-...; older ones: --draft-max for both).
    """
    if str(mode or "auto").lower() in ("off", "false", "0", "no"):
        return []
    args: list[str] = []
    if draft_path and features.has("--model-draft"):
        args += ["--model-draft", draft_path]
    else:
        chosen = next((kind for kind in NGRAM_SPEC_TYPES if kind in features.spec_types), None)
        if chosen is None:
            chosen = next((kind for kind in features.spec_types if kind.startswith("ngram")), None)
        if chosen is None:
            return []
        args += ["--spec-type", chosen]
    if draft_max > 0:
        kind = "draft" if args[0] == "--model-draft" else args[1]
        flag = next((name for name in DRAFT_MAX_FLAGS.get(kind, ()) + ("--draft-max",) if features.has(name)), None)
        if flag:
            args += [flag, str(int(draft_max))]
    return args


# The most tokens drafted per step, per speculation kind, newest name first (llama.cpp b11xxx split --draft-max)
DRAFT_MAX_FLAGS = {"draft": ("--spec-draft-n-max",), "ngram-mod": ("--spec-ngram-mod-n-max",),
                   "ngram-simple": ("--spec-ngram-simple-size-m",), "ngram-map-k": ("--spec-ngram-map-k-size-m",),
                   "ngram-map-k4v": ("--spec-ngram-map-k4v-size-m",)}


OLLAMA_SPECULATION_HINTS = re.compile(r"\b(OLLAMA_[A-Z0-9_]*(?:DRAFT|SPECULAT|LOOKUP|NGRAM)[A-Z0-9_]*)\b")


def ollama_speculation_options(help_text: str) -> list[str]:
    """Speculative-decoding settings Ollama lists in `ollama serve --help` (environment variables; none today)."""
    return sorted(set(OLLAMA_SPECULATION_HINTS.findall(help_text or "")))


def build_server_args(binary: str, profile: ModelProfile, *, host: str, port: int, context: int, cpu_moe_layers: int,
                      features: ServerFeatures, cache_type: str = "q8_0", flash_attn: bool = True, parallel: int = 1,
                      threads: int = 0, slot_dir: str | None = None, extra_args: list[str] | None = None,
                      yarn: dict | None = None, speculation: list[str] | None = None,
                      pool: KvPool | None = None, threads_batch: int = 0, ubatch: int = 0,
                      gpu_layers: int | None = None, gpu_args: list[str] | None = None) -> list[str]:
    # P3-13: with N slots llama-server gives each one -c / N tokens (no unified KV with an explicit --parallel): the
    # context asked is per request, so the server gets N times it (the VRAM plan counted N KV caches).
    # llamacpp.kv_unified (kv_pool.py): one pool of context + the light slot's reserve, shared by the slots
    if pool is None or not pool.unified:
        pool = KvPool(max(1, parallel) if features.has("--parallel") else 1)
    total = pool.total(context)
    # gpu_layers: a dense model's -ngl; gpu_args: its GPU plan instead (gpu_fit.py: llama.cpp's own --fit, no -ngl)
    layers = ["-ngl", str(999 if gpu_layers is None else int(gpu_layers))] if gpu_args is None else list(gpu_args)
    args = [binary, "-m", str(profile.gguf_path), "--host", host, "--port", str(port), "-c", str(total),
            *layers, "-a", profile.name]
    if yarn and int(yarn.get("factor") or 0) > 1:
        # YaRN context extension: scale factor F over the native (original) context N
        args += ["--rope-scaling", "yarn", "--rope-scale", str(int(yarn["factor"])),
                 "--yarn-orig-ctx", str(int(yarn["native"]))]
    # experts of cpu_moe_layers layers in RAM: --cpu-moe / --n-cpu-moe N for the first N layers, else (a looped
    # model's loop layers on the GPU first, or an older build) --override-tensor naming them (moe_placement.py)
    args += placement_args(profile, cpu_moe_layers, features)
    flash_on = flash_attn and features.has("--flash-attn")
    cache_type = (cache_type or "f16").lower()
    if flash_on:
        # P2-7: "auto" lets llama.cpp turn it on only where the device supports it; a quantized V cache needs it,
        # so "on" then (a device without it fails to load and the call goes to Ollama, as before)
        value = "on" if cache_type != "f16" else "auto"
        args += ["--flash-attn", value] if features.flash_attn_takes_value else ["--flash-attn"]
    if cache_type != "f16" and features.has("--cache-type-k"):
        args += ["--cache-type-k", cache_type]
        if flash_on and features.has("--cache-type-v"):   # a quantized V cache needs flash attention
            args += ["--cache-type-v", cache_type]
    if features.has("--jinja"):
        args += ["--jinja"]                              # the model's own chat template: native tool calling
    if features.has("--reasoning-format"):
        args += ["--reasoning-format", "deepseek"]       # thinking in a separate field (reasoning_content)
    if features.has("--parallel"):
        args += ["--parallel", str(max(1, parallel))]    # 1 slot = the whole context for each request
        args += pool.args(context, features.has(PER_SLOT_FLAG))   # unified pool: --kv-unified [--kv-unified-per-slot]
    if features.has("--cache-reuse"):
        args += ["--cache-reuse", "256"]                 # prompt cache: reuse shifted chunks of the previous prompt
    if slot_dir and features.has("--slot-save-path"):
        args += ["--slot-save-path", slot_dir]
    if features.has("--no-webui"):
        args += ["--no-webui"]
    if features.has("--metrics"):
        args += ["--metrics"]                            # GET /metrics: its counters for the live metrics page
    if threads > 0:
        args += ["--threads", str(threads)]
    # P3-17 (calibration/): passed only when this build lists them; 0 = llama.cpp's default
    if threads_batch > 0 and features.has("--threads-batch"):
        args += ["--threads-batch", str(threads_batch)]
    if ubatch > 0 and features.has("--ubatch-size"):
        args += ["--ubatch-size", str(ubatch)]
    args += list(speculation or [])                       # speculative decoding (speculation_args)
    return args + list(extra_args or [])


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]
