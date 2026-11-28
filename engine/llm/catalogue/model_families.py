"""
Per-model-family prompt and tool-call format profiles (Qwen, Llama, Gemma, DeepSeek, Mistral, Phi, GPT-OSS...).

The family is detected from what Ollama reports (/api/show, read by engine/llm/catalogue/model_registry.py):
  1. the model name when it names a known family ("deepseek-r1:8b" is a DeepSeek even on a Llama/Qwen base);
  2. the chat template (its special tokens: <|im_start|>, <|start_header_id|>, <start_of_turn>, [INST], <|channel|>...);
  3. the architecture (general.architecture) and the details.family.

A profile adjusts, for that family only:
  - extra_call_formats   text formats of tool calls recovered when the model writes a call in the answer instead of the
                         native format (engine/agents/loop/tool_call_repair.py; tried only after the default formats found
                         nothing, so they can only recover calls, never change a parse that works today);
  - few_shot_rules       extra rule lines of the small-model tool-use examples (engine/agents/tool_choice/few_shot.py);
  - stop                 extra stop sequences, merged with the model's own (an Ollama "stop" option replaces them);
  - thinking             whether thinking is supported (None = what Ollama's capabilities say);
  - hint                 a short prompt-style hint placed in the NOTE OF THE TURN (never in the stable CODING_MODE
                         prompt: the prompt cache and the prefix contract are untouched).

Profiles are data (PROFILES below) and get measured on the coding bench before they are tuned; the "generic" profile
(unknown families, and every model with agent.model_profiles: off) is exactly the behaviour without profiles.

Sampling and thinking per family (agent.family_sampling: on | off, default off until the bench A/B):
  - SAMPLING      the sampling each vendor recommends for its models (source cited next to every row), used for coding
                  turns INSTEAD of the sampling keys of agent.coding_options (non-sampling keys such as num_predict
                  stay). Sampling keys a vendor does not specify are not sent: the model's own Modelfile parameters
                  (Ollama packages the vendor's defaults there) or Ollama's defaults apply. A model without a row (an
                  unknown family, Codestral, Code Llama...) keeps agent.coding_options exactly.
                  agent.family_sampling_overrides {family or exact model name: options} replaces a row.
  - EDITOR_THINKING the think flag of the EDITOR steps of an adaptive-thinking coding turn (None = adaptive as today).
                  The planning role (first step, steps after a strategy reset, the initial analysis, the planner model)
                  keeps thinking; side calls never think (unchanged).
With family_sampling off the options and think flags sent are byte-identical to the behaviour without it.

Template audit (always on, logs and ModelInfo.template_audit only, nothing sent changes): at load time (registry
refresh) the Ollama chat template of a model with the "tools" capability is checked for its family's NATIVE tool-call
markers (TOOL_MARKERS). A template without them means the model may write calls as text (recovered by the repair
formats) or that a third-party GGUF lost the vendor's template: logged as a warning and shown in the model list.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

GENERIC = "generic"


@dataclass(frozen=True)
class FamilyProfile:
    family: str = GENERIC
    extra_call_formats: tuple[str, ...] = ()
    few_shot_rules: tuple[str, ...] = ()
    stop: tuple[str, ...] = ()
    thinking: bool | None = None
    hint: str = ""


# --------------------------------------------------------------------------- #
# Data: detection and profiles
# --------------------------------------------------------------------------- #

# family -> (name pattern, template markers, architecture / details.family prefixes)
DETECTION: dict[str, dict[str, Any]] = {
    "gpt-oss": {"name": r"gpt-oss", "template": ("<|channel|>", "<|constrain|>"), "architecture": ("gptoss", "gpt-oss")},
    "deepseek": {"name": r"deepseek", "template": ("<｜Assistant｜>", "<｜tool▁calls▁begin｜>", "<｜begin▁of▁sentence｜>"),
                 "architecture": ("deepseek",)},
    "mistral": {"name": r"mistral|mixtral|devstral|codestral|magistral|ministral|pixtral",
                "template": ("[TOOL_CALLS]", "[AVAILABLE_TOOLS]", "[INST]"), "architecture": ("mistral", "mixtral")},
    "phi": {"name": r"(?:^|[/_-])phi\d*(?:[.:_-]|$)", "template": ("<|assistant|>", "<|end|>"), "architecture": ("phi",)},
    "gemma": {"name": r"gemma|codegemma", "template": ("<start_of_turn>",), "architecture": ("gemma",)},
    "llama": {"name": r"llama", "template": ("<|start_header_id|>", "<|python_tag|>"), "architecture": ("llama", "mllama")},
    "qwen": {"name": r"qwen|qwq", "template": ("<|im_start|>",), "architecture": ("qwen",)},
}
# Order matters: specific names before generic ones ("deepseek-coder" before "coder" bases, "codegemma"...)
DETECTION_ORDER = ("gpt-oss", "deepseek", "mistral", "phi", "gemma", "qwen", "llama")

PROFILES: dict[str, FamilyProfile] = {
    GENERIC: FamilyProfile(),
    # The baseline every default was tuned on: nothing changes
    "qwen": FamilyProfile("qwen"),
    "llama": FamilyProfile(
        "llama", extra_call_formats=("python_tag", "json_parameters"),
        few_shot_rules=("Never write a tool call as JSON in your answer: use the tool-call format.",),
        hint="Tool calls: use the native tool-call format, one call per step; do not describe the call in prose."),
    "gemma": FamilyProfile(
        "gemma", extra_call_formats=("tool_code", "json_parameters"),
        few_shot_rules=("Do not write a ```tool_code``` block: call the tool directly.",),
        hint="Tool calls: call tools through the tool-call format, never as a code block in the answer."),
    "deepseek": FamilyProfile("deepseek", extra_call_formats=("deepseek_tags", "json_parameters")),
    "mistral": FamilyProfile("mistral", extra_call_formats=("mistral_tool_calls", "json_parameters")),
    "phi": FamilyProfile(
        "phi", extra_call_formats=("functools", "json_parameters"),
        hint="Tool calls: one tool call per step with valid JSON arguments; then wait for its result."),
    "gpt-oss": FamilyProfile("gpt-oss", extra_call_formats=("harmony",)),
}

# Vendor-recommended sampling (agent.family_sampling: on). family -> [(model name pattern, options, source)]: the
# first pattern found in the model name wins ("" = every model of the family). Values copied from the vendors' model
# cards / generation_config.json; a model matching no row keeps agent.coding_options.
SAMPLING: dict[str, tuple[tuple[str, dict[str, Any], str], ...]] = {
    "qwen": (
        (r"qwen3-coder", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05},
         "Qwen3-Coder model card, Best Practices (Qwen/Qwen3-Coder-30B-A3B-Instruct)"),
        (r"qwen2\.5-coder", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05},
         "Qwen2.5-Coder-Instruct generation_config.json"),
        (r"qwq", {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0},
         "QwQ-32B model card, Usage Guidelines (TopK 20-40)"),
        # Qwen3 hybrid models (qwen3, qwen3.5...): the non-thinking values, because with family_sampling on their
        # editor steps do not think (EDITOR_THINKING); thinking mode would be 0.6 / 0.95 / 20 / 0
        (r"qwen3", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0},
         "Qwen3 model card, Best Practices (non-thinking mode)"),
        (r"qwen2\.5|qwen2", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05},
         "Qwen2.5-Instruct generation_config.json"),
    ),
    # No top-k cut: "top_p 1.0" means the whole distribution (Ollama's default top_k 40 would cut it)
    "gpt-oss": ((r"", {"temperature": 1.0, "top_p": 1.0, "top_k": 0},
                 "OpenAI gpt-oss model card / README: recommended sampling temperature=1.0, top_p=1.0"),),
    "mistral": (
        (r"magistral", {"temperature": 0.7, "top_p": 0.95}, "Magistral model card, sampling parameters"),
        (r"devstral", {"temperature": 0.15}, "Devstral model card (Mistral AI): temperature 0.15"),
        (r"mistral-small", {"temperature": 0.15},
         "Mistral Small 3.x model card: a relatively low temperature, such as 0.15"),
    ),
    "llama": ((r"llama3|llama-3", {"temperature": 0.6, "top_p": 0.9},
               "Meta Llama 3.1 / 3.2 / 3.3 Instruct generation_config.json"),),
    "gemma": ((r"gemma3|gemma-3|gemma4|gemma-4", {"temperature": 1.0, "top_k": 64, "top_p": 0.95, "min_p": 0.0},
               "Gemma 3 generation_config.json / Gemma team recommended inference settings"),),
    "deepseek": ((r"deepseek-r1", {"temperature": 0.6, "top_p": 0.95},
                  "DeepSeek-R1 model card, Usage Recommendations (temperature 0.5-0.7, 0.6 recommended)"),),
    "phi": ((r"phi4-reasoning|phi-4-reasoning", {"temperature": 0.8, "top_k": 50, "top_p": 0.95},
             "Phi-4-reasoning model card, inference parameters"),),
}
# The keys of agent.coding_options that are SAMPLING: replaced as a whole by a vendor row (the others stay)
SAMPLING_KEYS = ("temperature", "top_p", "top_k", "min_p", "typical_p", "repeat_penalty", "repeat_last_n",
                 "presence_penalty", "frequency_penalty", "mirostat", "mirostat_eta", "mirostat_tau")

# Thinking per role (agent.family_sampling: on): the think flag of the EDITOR steps of an adaptive coding turn
# (families not listed: adaptive as today). Thinking on hurt Qwen3 on Aider Polyglot (49.8% vs 54.7-61.3% without,
# research of 2026-10-08): its editor steps do not think; planning steps (first step, after a reset) still do
EDITOR_THINKING: dict[str, bool] = {"qwen": False}

# Native tool-call markers of each family's chat template (template audit at load time)
TOOL_MARKERS: dict[str, tuple[str, ...]] = {
    "qwen": ("<tool_call>",),
    "llama": ("<|python_tag|>", '"parameters"', "ipython"),
    "mistral": ("[TOOL_CALLS]",),
    "gpt-oss": ("to=functions", "<|call|>"),
    "deepseek": ("tool▁call", "tool_call"),
    "phi": ("<|tool_call|>", "functools", "<|tool|>"),
    "gemma": ("tool_call", "tool_code", "<start_function_call>"),
}
AUDIT_OK, AUDIT_NO_TOOLS, AUDIT_NOT_NATIVE, AUDIT_UNKNOWN = "ok", "no_tools", "not_native", "unknown"


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def family_from_template(template: str | None) -> str:
    """Family whose special tokens the chat template uses ("" when none is recognized)."""
    text = template or ""
    if not text:
        return ""
    for family in DETECTION_ORDER:
        if any(marker in text for marker in DETECTION[family]["template"]):
            return family
    return ""


def detect_family(name: str = "", family: str | None = None, architecture: str | None = None,
                  template: str | None = None) -> str:
    """The prompt family of a model (GENERIC when nothing is recognized). See the module docstring for the order."""
    lowered = (name or "").lower()
    base = lowered.rsplit("/", 1)[-1]
    for candidate in DETECTION_ORDER:
        if re.search(DETECTION[candidate]["name"], base):
            return candidate
    from_template = family_from_template(template)
    if from_template:
        return from_template
    for value in (architecture, family):
        text = (value or "").lower()
        if not text:
            continue
        for candidate in DETECTION_ORDER:
            if any(text.startswith(prefix) for prefix in DETECTION[candidate]["architecture"]):
                return candidate
    return GENERIC


def _enabled(settings: Any) -> bool:
    agent = getattr(settings, "agent", settings)
    mode = str(getattr(agent, "model_profiles", "auto") or "auto").lower()
    return mode not in ("off", "false", "0", "no")


def family_of(model: Any) -> str:
    """The family of a ModelInfo-like object (prompt_family detected by the registry, else from its fields)."""
    detected = str(getattr(model, "prompt_family", "") or "")
    if detected:
        return detected
    return detect_family(str(getattr(model, "name", "") or ""), getattr(model, "family", None),
                         getattr(model, "architecture", None), None)


def profile_for(model: Any, settings: Any = None) -> FamilyProfile:
    """The profile of a model (generic when unknown or when agent.model_profiles is off). Never raises."""
    try:
        if settings is not None and not _enabled(settings):
            return PROFILES[GENERIC]
        return PROFILES.get(family_of(model), PROFILES[GENERIC])
    except Exception as exc:
        logger.debug("Model family profile not computed: %s", exc)
        return PROFILES[GENERIC]


# --------------------------------------------------------------------------- #
# What the profile changes
# --------------------------------------------------------------------------- #

def thinking_supported(model: Any, settings: Any = None) -> bool:
    """Ollama's capability, unless the family profile says otherwise."""
    override = profile_for(model, settings).thinking
    return bool(getattr(model, "has_thinking", False)) if override is None else bool(override)


def turn_hint(model: Any, settings: Any = None) -> str:
    """The prompt-style hint of the family for the note of the turn ("" for most families and without tools)."""
    if not getattr(model, "has_tools", False):
        return ""
    hint = profile_for(model, settings).hint
    return f"[Model notes] {hint}" if hint else ""


def stop_sequences(model: Any, settings: Any = None) -> list[str] | None:
    """
    The "stop" option for the model: its own stop sequences plus the family's extra ones, or None when the family
    adds none (then no "stop" option is sent: the model's own apply, exactly as without profiles).
    """
    extra = profile_for(model, settings).stop
    if not extra:
        return None
    own = list(getattr(model, "stop_sequences", None) or [])
    return own + [stop for stop in extra if stop not in own]


def apply_stops(options: dict, model: Any, settings: Any = None) -> dict:
    """options with the family's stop sequences merged in (unchanged when the family adds none)."""
    stops = stop_sequences(model, settings)
    if not stops:
        return options
    current = options.get("stop")
    merged = list(current) if isinstance(current, (list, tuple)) else ([current] if current else [])
    return {**options, "stop": merged + [stop for stop in stops if stop not in merged]}


# --------------------------------------------------------------------------- #
# Sampling and thinking per family (agent.family_sampling), template audit
# --------------------------------------------------------------------------- #

def sampling_enabled(settings: Any) -> bool:
    from engine.core.turn_agent import agent_of

    agent = agent_of(settings, settings)          # agent.family_sampling, or the model's override of the turn
    value = getattr(agent, "family_sampling", "off")
    if isinstance(value, bool):                   # YAML reads an unquoted on / off as a boolean
        return value
    return str(value or "off").strip().lower() in ("on", "true", "1", "yes")


def family_sampling(model: Any, settings: Any = None) -> tuple[dict[str, Any] | None, str]:
    """
    (options, source) the vendor recommends for this model, or (None, "") when the setting is off or the model has
    no row (then agent.coding_options apply). A user override (exact model name, then family) wins. Never raises.
    """
    try:
        if settings is None or not sampling_enabled(settings):
            return None, ""
        name = str(getattr(model, "name", "") or "")
        family = family_of(model)
        agent = getattr(settings, "agent", settings)
        overrides = getattr(agent, "family_sampling_overrides", None) or {}
        for key in (name, family):
            override = overrides.get(key) if key else None
            if isinstance(override, dict) and override:
                return dict(override), f"agent.family_sampling_overrides[{key}]"
        base = name.lower().rsplit("/", 1)[-1]
        for pattern, options, source in SAMPLING.get(family, ()):
            if re.search(pattern, base):
                return dict(options), source
    except Exception as exc:
        logger.debug("Family sampling not computed: %s", exc)
    return None, ""


def coding_sampling(coding_options: dict | None, model: Any, settings: Any = None) -> dict[str, Any]:
    """
    The coding options of a turn: agent.coding_options, with its sampling keys replaced by the family's recommended
    sampling when agent.family_sampling is on and the model has a row. Unchanged (a copy) otherwise.
    """
    base = dict(coding_options or {})
    recommended, source = family_sampling(model, settings)
    if recommended is None:
        return base
    kept = {key: value for key, value in base.items() if key not in SAMPLING_KEYS}
    logger.info("Family sampling for %s: %s (%s)", getattr(model, "name", "?"), recommended, source)
    return {**kept, **recommended}


def editor_thinking(model: Any, settings: Any = None) -> bool | None:
    """The think flag of the editor steps of an adaptive coding turn (None = adaptive as today, or the setting off)."""
    if settings is None or not sampling_enabled(settings):
        return None
    return EDITOR_THINKING.get(family_of(model))


def audit_template(family: str, template: str | None, capabilities: list[str] | None,
                   modelfile: str | None = None) -> str:
    """
    Whether the chat template carries the family's native tool-call format: ok | not_native (tools capability but no
    native marker: calls may come as text, or the GGUF lost the vendor template) | no_tools | unknown.
    A Modelfile with a RENDERER / PARSER line (recent Ollama, e.g. qwen3-coder) formats and parses the tool calls inside
    Ollama with the vendor's format, and its TEMPLATE is only "{{ .Prompt }}": that is the native path (ok).
    """
    if "tools" not in (capabilities or []):
        return AUDIT_NO_TOOLS
    if any(line.split(None, 1)[0] in ("RENDERER", "PARSER")
           for line in (modelfile or "").splitlines() if line.strip()):
        return AUDIT_OK
    markers = TOOL_MARKERS.get(family or "")
    if not template or not markers:
        return AUDIT_UNKNOWN
    return AUDIT_OK if any(marker in template for marker in markers) else AUDIT_NOT_NATIVE


def stops_from_parameters(parameters: str | None) -> list[str]:
    """Stop sequences of an Ollama Modelfile parameters text ('stop "<|im_end|>"' lines)."""
    stops = []
    for line in (parameters or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0] == "stop":
            value = parts[1].strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            if value and value not in stops:
                stops.append(value)
    return stops


__all__ = ["FamilyProfile", "GENERIC", "PROFILES", "SAMPLING", "TOOL_MARKERS", "apply_stops", "audit_template",
           "coding_sampling", "detect_family", "editor_thinking", "family_from_template", "family_of", "family_sampling",
           "profile_for", "sampling_enabled", "stop_sequences", "stops_from_parameters", "thinking_supported",
           "turn_hint"]
