"""
Settings of the tool dialects of coding turns (engine/tools/dialects, docs/TOOL_DIALECTS.md). A base class of
AgentSettings (agent.py), read as `settings.agent.<name>`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ToolDialectSettings:
    # tool_dialect: the tool interface coding turns show the model. carlegid = CarlEgid's own tools (default: every
    # request byte-identical to before) | pi | opencode = that harness's standard tools (exact names,
    # parameters, result texts, prompt framing), each running through its CarlEgid tool and every safety layer |
    # auto = the dialect tool_dialect_models gives the loaded model (none = carlegid). Owner decision 22/11: auto
    # stays off until an A/B
    tool_dialect: str = "carlegid"
    # model name pattern (case-insensitive glob) -> dialect, read by auto in this order
    tool_dialect_models: dict[str, str] = field(default_factory=lambda: {
        "*pi-adapted*": "pi", "*qwen3.8:27b-pi": "pi", "*qwen3.8:27b-opencode": "opencode"})
    # false = DUAL (default): the standard tools plus CarlEgid's tools that have no standard counterpart; true =
    # standard only: the harness's default set alone (pi: read, bash, edit, write), for the closest match to training
    tool_dialect_standard_only: bool = False
    # the dialect's thinking (pi-adapted was trained with thinking off: no thinking in its turns); false = CarlEgid's
    # own thinking decision
    tool_dialect_thinking: bool = True
