"""
Settings-dependent variants of shared tool schemas, applied to the registry's tool instances.

A few tools grow an optional argument when a setting is on (run_python `edits`: agent.script_repair_by_edit; read_file
`paths`: agent.read_file_multi_path; find_tools names its operation detail: agent.tool_operation_help; edit_file's
description says how old_text is matched: agent.edit_matching; ml_train's names the fine-tuning tools only while the
"finetuning" feature runs). The registry holds one instance per tool, so the variant is a state of that instance, set
here from the settings: at start-up and again before every turn's tool selection (a change in the settings applies
from the next turn; inside a turn the tool definitions never change). With a setting off the tool's `input_schema` is
the class's own, so the definitions sent to the model are byte-identical to before. A domain run's own tools are made
for each run, outside the registry: domain_run applies the same table to them (apply_variants).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.core.service_views import ToolCatalogue


def _edit_matching(settings) -> str:
    """agent.edit_matching (engine/tools/files/edit_match.py): its description follows the mode."""
    from engine.tools.files.edit_match import mode_of

    return mode_of(settings)

# tool name -> (method of the tool instance, agent setting, default)
VARIANTS = (
    ("run_python", "set_repair_edits", "script_repair_by_edit", True),
    ("read_file", "set_multi_path", "read_file_multi_path", True),
    ("edit_file", "set_line_ranges", "edit_line_ranges", False),
    ("edit_file", "set_keep_rejected", "edit_keep_rejected", False),
    ("edit_file", "set_tolerant_matching", lambda settings: _edit_matching(settings) == "tolerant", False),
    ("find_tools", "set_operation_help", "tool_operation_help", True),
    # a callable reads any settings: generate_image's reference images when comfyui.reference_model names a model
    ("generate_image", "set_references", lambda settings: bool((getattr(getattr(settings, "comfyui", None),
                                                                        "reference_model", None) or {}).get("unet")),
     False),
    # a domain run's tool (apply_variants): the ML Research agent's ml_train while fine-tuning is a running feature
    ("ml_train", "set_finetuning", lambda settings: "finetuning" in _features(settings), True),
)


def _features(settings) -> set[str]:
    from engine.core.features import active

    return active(settings)


def _apply(tool, settings, agent) -> None:
    for name, method, setting, default in VARIANTS:
        setter = getattr(type(tool), method, None) if name == tool.name else None
        if callable(setter):
            setter(tool, bool(setting(settings) if callable(setting) else getattr(agent, setting, default)))


def sync_tool_variants(services: ToolCatalogue) -> None:
    """Applies the settings to the registry's tool instances (never raises)."""
    agent = getattr(getattr(services, "settings", None), "agent", None)
    registry = getattr(services, "tools", None)
    if agent is None or registry is None or not hasattr(registry, "get"):
        return
    for name in dict.fromkeys(variant[0] for variant in VARIANTS):
        tool = registry.get(name)
        if tool is not None:
            _apply(tool, services.settings, agent)


def apply_variants(tools, settings) -> None:
    """The variants of tools made outside the registry (a domain run's own tools), from these settings."""
    agent = getattr(settings, "agent", None)
    for tool in tools:
        _apply(tool, settings, agent)
