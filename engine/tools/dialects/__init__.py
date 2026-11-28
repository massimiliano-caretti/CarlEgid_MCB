"""
Tool dialects: the exact tool interface of popular open coding harnesses (pi, OpenCode...) laid over CarlEgid's own
tools, so a model fine-tuned inside such a harness finds the tool names, parameters, result texts and prompt framing it
was trained on, while every call still runs through CarlEgid's tools and safety layers (docs/TOOL_DIALECTS.md).

  base.py              StandardTool / Dialect: the model of a dialect
  view.py              DialectView: one turn's dialect (tool list, calls in, history out, texts, framing)
  carlegid_results.py  readers of CarlEgid's result texts (the renderers start from them)
  translate.py         argument helpers and the JSON Schema pieces of the standard tools
  pi.py / opencode.py  the dialects (pi from its sources, OpenCode from its 1.19.6 binary)

Settings (settings.agent, engine/core/settings/agent_tool_dialects.py): tool_dialect carlegid (default: nothing
changes) | pi | opencode | auto (tool_dialect_models: the loaded model's name -> its dialect); tool_dialect_standard_only;
tool_dialect_thinking. Only coding turns use a dialect.
"""

from __future__ import annotations

from fnmatch import fnmatchcase

from engine.tools.dialects.base import Dialect, StandardTool  # noqa: F401  (the public names)
from engine.tools.dialects.opencode import OPENCODE
from engine.tools.dialects.pi import PI
from engine.tools.dialects.view import DialectView

CarlEgid = "carlegid"
AUTO = "auto"
DIALECTS: dict[str, Dialect] = {PI.name: PI, OPENCODE.name: OPENCODE}
# auto: the first pattern (case-insensitive glob) matching the model's name gives its dialect; no match = carlegid
DEFAULT_MODEL_DIALECTS = {"*pi-adapted*": "pi", "*qwen3.8:27b-pi": "pi", "*qwen3.8:27b-opencode": "opencode"}


def dialect_named(name: str) -> Dialect | None:
    """The dialect of a setting value (None: carlegid, or a name no dialect has)."""
    return DIALECTS.get(str(name or "").strip().lower())


def dialect_of_model(model_name: str, mapping: dict | None) -> Dialect | None:
    """The dialect `mapping` (pattern -> dialect) gives the model, or None."""
    name = str(model_name or "").lower()
    for pattern, dialect in (DEFAULT_MODEL_DIALECTS if mapping is None else mapping).items():
        if fnmatchcase(name, str(pattern).lower()):
            return dialect_named(dialect)
    return None


def chosen_dialect(agent, model_name: str) -> Dialect | None:
    """settings.agent.tool_dialect for this model (None = CarlEgid's own tools)."""
    setting = str(getattr(agent, "tool_dialect", CarlEgid) or CarlEgid).strip().lower()
    if setting == AUTO:
        return dialect_of_model(model_name, getattr(agent, "tool_dialect_models", None))
    return dialect_named(setting)


def view_for(agent, model_name: str, offered) -> DialectView | None:
    """The turn's dialect view over the offered CarlEgid tool names (None = carlegid)."""
    dialect = chosen_dialect(agent, model_name)
    if dialect is None:
        return None
    return DialectView(dialect, frozenset(offered), bool(getattr(agent, "tool_dialect_standard_only", False)))
