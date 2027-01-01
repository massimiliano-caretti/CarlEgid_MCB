"""
The classification of each tool call read from a model (classify_call); the counts, their rates and the store live in
engine/llm/catalogue/tool_telemetry.py (moved down in G:001.0075, C4: the model catalogue reads them) and are
re-exported here, the same objects.
"""

from __future__ import annotations

from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY, REPAIRED_ARGUMENT_STEPS
from engine.llm.catalogue.tool_telemetry import (  # noqa: F401  (the store and the outcomes: same objects)
    BACKEND_PARSE_ERROR,
    CLEAN,
    INVALID,
    INVALID_JSON,
    MAX_ENTRIES,
    MIN_SAMPLES,
    NATIVE,
    OUTCOMES,
    REPAIRED,
    REPAIRED_ARGUMENTS,
    SAVE_EVERY_S,
    SCHEMA,
    STATS_FILE,
    TEXT_FORMAT,
    TRUNCATED,
    TelemetryStore,
    UNKNOWN_TOOL,
    UNNAMED,
    enabled,
    flush,
    forget_stores,
    rates,
    record_outcomes,
    store_for,
)
from engine.tools.framework.arguments import schema_problems


# --------------------------------------------------------------------------- #
# Classification (pure)
# --------------------------------------------------------------------------- #

def classify_call(name: str, arguments: dict, argument_step: str | None, known_tools, schema: dict | None,
                  text_format: str | None = None) -> tuple[str, str]:
    """(outcome, detail) of one call read from a model (module docstring: the first outcome that applies)."""
    if name not in known_tools:
        return UNKNOWN_TOOL, name[:60]
    if INVALID_ARGUMENTS_KEY in (arguments or {}):
        return INVALID_JSON, text_format or ""
    problems = schema_problems(arguments, schema)
    if problems:
        return SCHEMA, ",".join(problems[:4])
    if text_format:
        return TEXT_FORMAT, text_format
    if argument_step in REPAIRED_ARGUMENT_STEPS:
        return REPAIRED_ARGUMENTS, argument_step
    return NATIVE, ""
