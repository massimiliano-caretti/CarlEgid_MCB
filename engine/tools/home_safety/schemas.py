"""Input schemas and MCP annotations of the home-safety tools (the contract the strict argument check applies)."""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations

# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #

STATUS_SCHEMA = {"type": "object", "properties": {}, "required": []}
ARM_SCHEMA = {
    "type": "object",
    "properties": {
        "away": {"type": "boolean", "default": False,
                 "description": "True when the home is empty and nobody should be there (the intrusion sense reads "
                                "only then)"},
    },
    "required": [],
}
DISARM_SCHEMA = {"type": "object", "properties": {}, "required": []}
TEST_ALERT_SCHEMA = {"type": "object", "properties": {}, "required": []}
EVENTS_SCHEMA = {
    "type": "object",
    "properties": {
        "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 200,
                  "description": "How many decisions, newest first (1-200)"},
        "decision": {"type": "string", "enum": ["suspicion", "alarm", "repeat", "dismissed", "armed", "disarmed",
                                                "test_alert", "second_look", "look_failed"],
                     "description": "Only the decisions of this kind"},
    },
    "required": [],
}

# --------------------------------------------------------------------------- #
# Annotations
# --------------------------------------------------------------------------- #

READ_ONLY_LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
ARMING = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
TEST_ALERT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                             open_world_hint=False)
