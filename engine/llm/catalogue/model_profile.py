"""
How much help a model needs: one place that turns the detected facts of a model into a size class.

The assists of the agent loop (next-step hints, tail recap, escalation, quantization advice...) help small models
and only cost tokens to large ones. Instead of every assist reading `parameter_size` with its own threshold, they
ask this module:

    profile = profile_of(model, settings.agent)      # ModelInfo-like: name, parameter_size, family, size_bytes
    if wants("next_step", profile, settings.agent): ...

Size of a model
  - dense: parameter_size reported by Ollama (/api/tags details), else the size tag of the name ("qwen3:4b"),
    else an estimate from the file size (same 0.6 bytes per parameter as engine/llm/residency/memory_planner/);
  - mixture of experts (MoE): a name like "30b-a3b" gives total and active parameters; known MoE releases without
    the tag (qwen3-coder:30b, gpt-oss) use a small table; any other MoE family assumes ~10% active.
    Knowledge grows with the TOTAL parameters, per-token reasoning depth with the ACTIVE ones, so the class is
    judged on a dense-equivalent size: total^0.7 * active^0.3 (qwen3-coder:30b, 30.5B/3.3B -> ~15.7B: "medium";
    gpt-oss:120b, 117B/5.1B -> ~46B: "medium"; 235B-A22B -> ~115B: "large"). A dense model's equivalent is its size.

Size classes (thresholds from the settings, defaults below): small <= assist_small_max_b (14) < medium <
assist_large_min_b (60) <= large; "unknown" when nothing is known (treated like medium by the policy: the assists
are cheap, and a big GPU with a large model is always recognised as large). The small threshold sits below the 30B
MoE coders on purpose: classed "small" (threshold 16) the 30B got the agentless safe mode on bug fixes (2 runs, 2
failures in the bench), a recitation every 4 steps, the KV-cache floor and the quantization advice, none of which
helped it. Dense models up to 14B stay "small"; a dense coder Ollama reports as 14.8B is now "medium".

Policy: POLICY maps every assist to the classes it is for; `agent.assist_off: [names]` turns assists off.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from engine.llm.catalogue.model_size import parameters_in_billions

logger = logging.getLogger(__name__)

SMALL = "small"
MEDIUM = "medium"
LARGE = "large"
UNKNOWN = "unknown"

DEFAULT_SMALL_MAX_B = 14.0
DEFAULT_LARGE_MIN_B = 60.0
# Same estimate as engine/llm/residency/memory_planner/ (a typical Q4/Q5 file) when nothing else is known
BYTES_PER_PARAMETER_ESTIMATE = 0.6
# Dense-equivalent size of a MoE: total^TOTAL_WEIGHT * active^(1 - TOTAL_WEIGHT)
TOTAL_WEIGHT = 0.7
# Active share assumed for a MoE family whose active parameters are not known
DEFAULT_ACTIVE_SHARE = 0.10

MOE_NAME = re.compile(r"(?:^|[:\-_/])(\d+(?:\.\d+)?)b[-_]a(\d+(?:\.\d+)?)b\b", re.IGNORECASE)
ACTIVE_TAG = re.compile(r"(?:^|[:\-_/])a(\d+(?:\.\d+)?)b\b", re.IGNORECASE)
EXPERTS_NAME = re.compile(r"(?:^|[:\-_/])(\d+)x(\d+(?:\.\d+)?)b\b", re.IGNORECASE)    # mixtral:8x7b
MOE_FAMILY_HINTS = ("moe", "mixtral", "deepseek2", "deepseek3", "gptoss", "gpt-oss", "llama4", "dbrx", "arctic",
                    "jamba", "granitemoe", "olmoe", "phimoe", "ernie4_5_moe", "hunyuan", "glm4moe")
# Known MoE releases whose names carry no "aXb" tag: (name pattern, total B, active B)
KNOWN_MOE = (
    (re.compile(r"qwen3(?:-coder)?:30b", re.I), 30.5, 3.3),
    (re.compile(r"qwen3(?:-coder)?:235b", re.I), 235.0, 22.0),
    (re.compile(r"qwen3-coder:480b", re.I), 480.0, 35.0),
    (re.compile(r"gpt-oss:20b", re.I), 20.9, 3.6),
    (re.compile(r"gpt-oss:120b", re.I), 116.8, 5.1),
    (re.compile(r"deepseek-(?:v3|r1:671b)", re.I), 671.0, 37.0),
)
# Coder-tuned models (preferred by the escalation)
CODER_NAME = re.compile(r"coder|codestral|devstral|codegemma|codellama|starcoder|codeqwen|granite-code|"
                        r"(?:^|[:\-_/])code(?:[:\-_/]|$)", re.IGNORECASE)

ALL_CLASSES = frozenset({SMALL, MEDIUM, LARGE, UNKNOWN})
NOT_LARGE = frozenset({SMALL, MEDIUM, UNKNOWN})
# Which classes every assist is for. Structural checks help every model; guidance only below "large".
POLICY: dict[str, frozenset[str]] = {
    "repetition_guard": ALL_CLASSES,          # a degenerate loop can hit any model; detection costs nothing
    "next_step": NOT_LARGE,                   # rule-based "Next step:" line after tool results
    "recap": NOT_LARGE,                       # tail recap of goal and constraints (lost in the middle)
    "escalation": frozenset({SMALL, MEDIUM}), # hand the turn to a bigger installed model
    "quant_advice": frozenset({SMALL}),       # a higher-precision variant would fit
    "kv_cache_floor": frozenset({SMALL}),     # never a q4 KV cache for a small model
    # Deterministic checks of the edits (loop_hooks.py): facts every model benefits from
    "api_card": ALL_CLASSES,                  # installed signatures of the names an edit uses
    "signature_watch": ALL_CLASSES,           # callers still using a changed signature
    "constraints": ALL_CLASSES,               # "standard library only", "no new dependencies", protected files
    "deprecations": ALL_CLASSES,              # deprecated APIs reported by the runs, in the changed files
    "auto_format": ALL_CLASSES,               # project formatter on the lines written in the turn
    "probes": ALL_CLASSES,                    # changed functions run on edge inputs / growth / old vs new
    "self_review": ALL_CLASSES,               # the turn's diff + quality checklist once before the final answer
    "unrelated_hunks": ALL_CLASSES,           # changed files nothing ties to the request (information + card row)
    "dependency_card": NOT_LARGE,             # callers, callees and fields of the edited function
    "workflow_example": frozenset({SMALL}),   # one similar verified workflow in the turn note (agent.workflow_examples)
}
DEFAULT_CLASSES = NOT_LARGE                   # an assist missing from POLICY


@dataclass(frozen=True)
class ModelProfile:
    name: str = ""
    params_b: float | None = None             # total parameters (billions)
    size_class: str = UNKNOWN
    is_moe: bool = False
    active_params_b: float | None = None      # MoE only, when known or estimated
    coder: bool = False                       # coder-tuned name
    estimated: bool = False                   # size estimated from the file size or an assumed active share

    @property
    def effective_b(self) -> float | None:
        """Dense-equivalent size in billions (see the module docstring); None when unknown."""
        return effective_params_b(self.params_b, self.active_params_b if self.is_moe else None)

    @property
    def needs_help(self) -> bool:
        return self.size_class != LARGE


def setting(settings: Any, name: str, default: Any) -> Any:
    """A value of the agent settings (object or mapping); `default` when missing or settings is None."""
    if settings is None:
        return default
    if isinstance(settings, dict):
        value = settings.get(name, default)
    else:
        value = getattr(settings, name, default)
    return default if value is None else value


OFF, AUTO, ON = "off", "auto", "on"


def mode_setting(settings: Any, name: str, default: str = AUTO) -> str:
    """
    An off | auto | on setting as one of those three words. YAML reads a bare `on` / `off` as a boolean, so True and
    False (and "true" / "false", "yes" / "no") are accepted; anything else unknown is the default.
    """
    value = setting(settings, name, default)
    if value is True:
        return ON
    if value is False:
        return OFF
    text = str(value).strip().lower()
    text = {"true": ON, "yes": ON, "false": OFF, "no": OFF}.get(text, text)
    return text if text in (OFF, AUTO, ON) else default


def effective_params_b(total_b: float | None, active_b: float | None = None) -> float | None:
    if not total_b or total_b <= 0:
        return None
    if not active_b or active_b <= 0 or active_b >= total_b:
        return total_b
    return total_b ** TOTAL_WEIGHT * active_b ** (1 - TOTAL_WEIGHT)


def classify_size(effective_b: float | None, small_max_b: float = DEFAULT_SMALL_MAX_B,
                  large_min_b: float = DEFAULT_LARGE_MIN_B) -> str:
    if effective_b is None:
        return UNKNOWN
    if effective_b <= small_max_b:
        return SMALL
    return LARGE if effective_b >= large_min_b else MEDIUM


def _float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _moe_facts(name: str, family: str, total_b: float | None) -> tuple[bool, float | None, float | None, bool]:
    """(is_moe, total B, active B, estimated) from the name, known releases and the family."""
    tagged = MOE_NAME.search(name)
    if tagged:
        return True, total_b or float(tagged.group(1)), float(tagged.group(2)), False
    for pattern, known_total, known_active in KNOWN_MOE:
        if pattern.search(name):
            return True, total_b or known_total, known_active, False
    experts = EXPERTS_NAME.search(name)
    if experts:                                   # NxMb: about 2 of N experts active, shared layers counted once
        count, size = int(experts.group(1)), float(experts.group(2))
        total = total_b or count * size * 0.8
        return True, total, min(total, 2 * size * 0.9), True
    lowered = f"{family} {name}".lower()
    active_tag = ACTIVE_TAG.search(name)
    if active_tag:
        return True, total_b, float(active_tag.group(1)), False
    if any(hint in lowered for hint in MOE_FAMILY_HINTS):
        return True, total_b, total_b * DEFAULT_ACTIVE_SHARE if total_b else None, True
    return False, total_b, None, False


def profile_of(model: Any, settings: Any = None) -> ModelProfile:
    """
    Profile of a ModelInfo-like object (name, parameter_size, family, size_bytes; all optional).
    settings: the agent settings (assist_small_max_b, assist_large_min_b). Never raises: UNKNOWN on bad input.
    """
    try:
        return _profile_of(model, settings)
    except Exception as exc:                     # a help: never a reason to fail the turn
        logger.warning("Model profile not computed: %s", exc)
        return ModelProfile(name=str(getattr(model, "name", "") or ""))


def _profile_of(model: Any, settings: Any) -> ModelProfile:
    name = str(getattr(model, "name", "") or "")
    family = str(getattr(model, "family", "") or "")
    total = parameters_in_billions(getattr(model, "parameter_size", None), name)
    estimated = False
    if total is None and getattr(model, "size_bytes", None):
        total, estimated = model.size_bytes / (BYTES_PER_PARAMETER_ESTIMATE * 1e9), True
    is_moe, total, active, moe_estimated = _moe_facts(name, family, total)
    small_max = _float(setting(settings, "assist_small_max_b", DEFAULT_SMALL_MAX_B), DEFAULT_SMALL_MAX_B)
    large_min = _float(setting(settings, "assist_large_min_b", DEFAULT_LARGE_MIN_B), DEFAULT_LARGE_MIN_B)
    effective = effective_params_b(total, active if is_moe else None)
    return ModelProfile(name=name, params_b=total, size_class=classify_size(effective, small_max, large_min),
                        is_moe=is_moe, active_params_b=active if is_moe else None,
                        coder=bool(CODER_NAME.search(name)), estimated=estimated or moe_estimated)


def on_for_size(settings: Any, name: str, model: Any, default: str = AUTO) -> bool:
    """
    An off | auto | on setting whose auto means "the models of size class small" (the coding loop's small-model
    paths, plan 2026-12-13: no pre-step model calls, the deterministic final gate, the thinking budget). settings:
    the agent settings; model: a ModelInfo-like object. Never raises (auto on an unknown model = off).
    """
    mode = mode_setting(settings, name, default)
    if mode != AUTO:
        return mode == ON
    return model is not None and profile_of(model, settings).size_class == SMALL


def wants(assist_name: str, profile: ModelProfile, settings: Any = None) -> bool:
    """True when the assist is on for this model: POLICY by size class, minus agent.assist_off."""
    off = setting(settings, "assist_off", ()) or ()
    if isinstance(off, str):
        off = [part.strip() for part in off.split(",")]
    if assist_name in off or "all" in off:
        return False
    return profile.size_class in POLICY.get(assist_name, DEFAULT_CLASSES)

