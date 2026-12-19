"""
The model-facing tool a play-test would take: its DRAFT definition only. It is NOT a Tool and is NOT registered: a new
tool adds schema tokens to the turns that offer it, which only the owner approves (tests/support/
schema_tokens_baseline.json). schema_tokens() measures it exactly as tests/unit/tools/framework/test_schema_tokens.py
measures a registered tool, so the number given to the owner is the number the baseline would record.

When approved: a Tool subclass in engine/tools/ (feature "games", policy `ask`: it starts a program), registered
only while games.godot_bridge is on, whose run() builds a PlaytestSpec from these arguments, a ScriptedPolicy or a
ModelPolicy (policies.ollama_ask on the turn's model), calls playtest.run_playtest and answers report_text().
"""

from __future__ import annotations

import json

NAME = "game_playtest"
DESCRIPTION = ("Play-test a Godot 4 game through CarlEgid's bridge: a sandboxed copy of the project, only the "
               "actions the game declares, a deterministic episode log. Returns each check passed or failed.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "project": {"type": "string", "description": "Folder of the Godot project (with project.godot)."},
        "goal": {"type": "string", "description": "What the play should achieve."},
        "checks": {"type": "array", "items": {"type": "object"},
                   "description": "reach {state | node, target, distance; within_seconds}, no_crash, no_errors, "
                                  "min_fps {fps}, state_equals {key, value}."},
        "policy": {"type": "string", "enum": ["model", "scripted"],
                   "description": "model: you choose among the declared actions each decision; scripted: run script."},
        "script": {"type": "array", "items": {"type": "array", "items": {"type": "object"}},
                   "description": "Decisions, each a list of {cmd: press | release | hold | step, action, frames}."},
        "seed": {"type": "integer"},
    },
    "required": ["project", "goal"],
}


def schema_tokens() -> int:
    """The schema tokens the tool would add, measured as the schema-token ratchet measures a registered tool."""
    from engine.llm.context.context_builder import estimate_text_tokens
    from engine.tools.framework.definition import ToolDefinition, function_tool

    definition = ToolDefinition(name=NAME, description=DESCRIPTION, input_schema=INPUT_SCHEMA)
    return estimate_text_tokens(json.dumps(function_tool(definition), ensure_ascii=False))
