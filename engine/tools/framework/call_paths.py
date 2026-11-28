"""
The paths a tool call names, wherever the model put them: the top-level path arguments AND the path-like arguments
inside the operation's arguments object (operation_args, "args" by default: operations.py) and inside the other object
arguments the tool names in Tool.path_objects (schedule_task's `schedule`: {"event": "folder", "path": ...}). Every
permission check reads them from here, so a file given as `args.path` meets the same rules as a top-level `path`:

  - the user's path permission rules (engine/security/permissions/path_rules.py: allow / ask / deny),
  - the write scope of a coding turn (engine/security/permissions/write_scope.py),
  - a network user's limits (engine/tools/framework/access_guard.py check_restricted_call: refused outside the
    user's chats, made absolute otherwise),
  - the injection guard's fence for a file that came from outside (engine/agents/loop/tools.py).

Which nested keys are paths (nested_path_keys):
  NESTED_PATH_KEYS ("path", "file", "paths", "files"): always, the safe default (a key with such a name is treated
                   as a path even when a tool means something else: a stricter check, never a looser one);
  Tool.path_arguments: the tool's own path names hold paths at either level;
  OperationSpec.path_arguments: the extra path arguments of one operation (e.g. "library", "dataset"); with no
                   operation named, those of every operation of the catalogue. A FLAT tool (no args object) has its
                   operation's arguments at the top level: there they join Tool.path_arguments (flat_path_arguments).

  nested_objects(tool, arguments)           [(name, object), ...]: the args object and the Tool.path_objects given
  listed_objects(nested)                    [(key, index, object), ...]: the objects inside a list of one of those
                                            objects (bio_cloning's fragments[].path): their path keys are paths too
  nested_path_values(tool, arguments)       [(key, raw string), ...] found inside those objects
  call_target_paths(tool, arguments, ctx)   Tool.target_paths() (its own resolution, an override included) plus the
                                            nested paths resolved from the tool's path_base(), deduplicated
  call_path_scope(tool, arguments)          tool.path_scope; a tool without one that is given a nested path reads it
                                            (PATH_SCOPE_READ), so the rules still apply
  call_write_targets(tool, arguments, ctx)  the paths of Tool.write_path_arguments: written by a tool whose scope is a
                                            read, so the path rules judge them as a write too (PATH_SCOPE_WRITE)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.tools.framework.operations import chosen_operation, is_nested, operation_keys, operation_specs

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext

NESTED_PATH_KEYS = ("path", "file", "paths", "files")


def nested_arguments(tool: Any, arguments: Any) -> tuple[str, dict]:
    """(the name of the operation's arguments object, that object) - {} when the call has none."""
    _, args_key = operation_keys(tool)
    nested = arguments.get(args_key) if isinstance(arguments, dict) else None
    return args_key, nested if isinstance(nested, dict) else {}


def nested_objects(tool: Any, arguments: Any) -> list[tuple[str, dict]]:
    """(name, object) of the call's objects whose path keys hold paths: the args object, then the Tool.path_objects."""
    if not isinstance(arguments, dict):
        return []
    args_key, nested = nested_arguments(tool, arguments)
    found = [(args_key, nested)] if nested else []
    for name in getattr(tool, "path_objects", ()) or ():
        value = arguments.get(name)
        if name != args_key and isinstance(value, dict) and value:
            found.append((name, value))
    return found


def operation_path_arguments(tool: Any, arguments: Any) -> set[str]:
    """The path arguments the catalogue declares for the call's operation (every operation's when none is named)."""
    specs = operation_specs(tool)
    if not specs:
        return set()
    operation = chosen_operation(arguments, specs, operation_keys(tool)[0])
    return {name for spec in ([specs[operation]] if operation else specs.values())
            for name in getattr(spec, "path_arguments", ()) or ()}


def flat_path_arguments(tool: Any, arguments: Any) -> set[str]:
    """The operation's path arguments of a FLAT tool, which sit at the top level (none for a tool with an args object)."""
    if is_nested(getattr(tool, "input_schema", None), operation_keys(tool)[1]):
        return set()
    return operation_path_arguments(tool, arguments)


def nested_path_keys(tool: Any, arguments: Any) -> set[str]:
    """The keys of the args object (and of the Tool.path_objects) that hold paths (module docstring)."""
    keys = set(NESTED_PATH_KEYS) | {name for name in getattr(tool, "path_arguments", ()) or () if isinstance(name, str)}
    return keys | operation_path_arguments(tool, arguments)


def listed_objects(nested: dict) -> list[tuple[str, int, dict]]:
    """(key, index, object) for each object inside a list of a nested object (e.g. fragments: [{"path": ...}])."""
    return [(key, index, item) for key in sorted(nested) if isinstance(nested[key], list)
            for index, item in enumerate(nested[key]) if isinstance(item, dict)]


def nested_path_values(tool: Any, arguments: Any) -> list[tuple[str, str]]:
    """
    (key, raw path) for each path inside the nested objects: strings, and the strings of a list; also those of the
    objects inside a list of a nested object (key "fragments[].path").
    """
    objects = nested_objects(tool, arguments)
    if not objects:
        return []
    keys = nested_path_keys(tool, arguments)
    found: list[tuple[str, str]] = []

    def collect(container: dict, prefix: str) -> None:
        for key in sorted(keys & set(container)):
            value = container[key]
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str) and item.strip():
                    found.append((prefix + key, item))

    for _, nested in objects:
        collect(nested, "")
        for key, _, item in listed_objects(nested):
            collect(item, f"{key}[].")
    return found


def call_target_paths(tool: "Tool", arguments: dict, context: "ToolContext") -> list[Path]:
    """Every path of the call, top-level and nested, as the permission checks must see them (module docstring)."""
    from engine.tools.framework.base import resolve_target

    targets = list(tool.target_paths(arguments, context)) if getattr(tool, "path_scope", None) else []
    nested = nested_path_values(tool, arguments)
    if nested:
        base = tool.path_base(context)
        for _, raw in nested:
            target = resolve_target(raw, base)
            if target not in targets:
                targets.append(target)
    return targets


def call_path_scope(tool: "Tool", arguments: dict) -> str | None:
    """The scope of the call's paths: the tool's, else a read when the call gives a nested path (module docstring)."""
    from engine.tools.framework.base import PATH_SCOPE_READ

    scope = getattr(tool, "path_scope", None)
    return scope or (PATH_SCOPE_READ if nested_path_values(tool, arguments) else None)


def call_write_targets(tool: "Tool", arguments: dict, context: "ToolContext") -> list[Path]:
    """The paths a READ-scope tool writes into (Tool.write_path_arguments), resolved like its other paths."""
    from engine.tools.framework.base import resolve_target

    names = getattr(tool, "write_path_arguments", ()) or ()
    if not names or not isinstance(arguments, dict):
        return []
    base = tool.path_base(context)
    raw = [item for name in names for item in (arguments.get(name) if isinstance(arguments.get(name), list)
                                                 else [arguments.get(name)])
           if isinstance(item, str) and item.strip()]
    return [resolve_target(text, base) for text in raw]
