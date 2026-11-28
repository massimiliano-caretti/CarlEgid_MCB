"""
Census of the path arguments of every registered tool (TM-2 / AR-6): an argument a tool reads as a file or folder, at
any nesting, must reach the permission checks (engine/tools/framework/call_paths.py):

  - static: every string / string-array property of the input schema and of each operation's args whose name says
    path / file / folder / dir / script / cwd, or whose description starts by naming a file / folder / script, and
    every path-like key the tool's own code reads from its arguments;
  - dynamic: a call giving that argument an absolute sentinel path must show the sentinel among call_target_paths()
    with a scope (the user's path rules), and the network-user guard must check that key (access_guard) unless the
    tool is never run for a network user (computer-access groups, owner_only).

An argument that is not a path (a name, a format, a URL, a remote file name...) is listed in NOT_PATHS with the reason.
"""

from __future__ import annotations

import asyncio
import inspect
import re

import pytest

from engine.tools.framework.access_guard import path_argument_names, restricted_refusal
from engine.tools.framework.base import ToolContext
from engine.tools.framework.call_paths import (NESTED_PATH_KEYS, call_path_scope, call_target_paths, flat_path_arguments,
                                               nested_path_keys)
from engine.tools.framework.operations import is_nested, operation_keys, operation_specs
from tests.support.registered_tools import unique_tools

NAME_TOKENS = {"path", "paths", "file", "files", "folder", "folders", "dir", "directory", "script", "cwd"}
DESCRIPTION_START = re.compile(
    r"^(?:an? |the )?(?:[\w.\-/]+ ){0,4}(?:files?|folders?|director(?:y|ies)|scripts?)\b"
    r"(?! (?:formats?|filter|kind|names?|types?|to write|to download|extension|stem))", re.I)
# A path-like key of a nested object named in a description: {'event':'folder','path':'~/Downloads'}
QUOTED_KEY = re.compile(r"""['"]([a-z_]+)['"]\s*:""")
# The variables a tool's code reads its arguments from
ARGUMENT_READ = re.compile(r"""\b(?:arguments|args|a|nested)(?:\.get\(|\[)\s*["']([a-z_]+)["']""")
SENTINEL_ROOT = "/carlegid_census_sentinel"

# tool:argument -> why it is not a file the tool reads or writes (or why it is covered another way)
NOT_PATHS = {
    "artifact_read:path": "a file INSIDE an artifact, looked up in its version's manifest, never on the disk",
    "artifact_publish:folder": "the artifact's FOLDER LABEL in the gallery (a name, ART-N), never a path on the disk",
    "anonymize_dicom:name": "the NAME of the new output folder, made inside the chat's outputs folder",
    "bio_read:kind": "what the file is (an enum-like word), the file itself is `path`",
    "code_graph:file": "a file INSIDE the folder `path` (covered), matched against the repository index; code group",
    "git_diff:path": "a pathspec inside the repository `repo` (covered), relative to it; code group",
    "lang_check:files": "files relative to the checked project `path` (covered), passed to the linter; code group",
    "ml_hub:files": "file names inside a Hugging Face repository, not local paths (download writes to outputs)",
    "ml_profile:argv": "command-line arguments of the script (covered: `script`)",
    "ml_train:argv": "command-line arguments of the script (covered: `script`)",
    "music_audio:format": "an audio format name",
    "music_create:key": "a musical key",
    "news_share:path": "confined by run() to a file of the chat's own outputs folder (resolved from it)",
    "python_dev:target": "a script, -m module or pytest id relative to the project `path` (covered), like run_tests",
    "recall_context:query": "a search text over the chat's memory",
    "run_tests:target": "a file, folder or test id relative to the project `path` (covered); code group",
    "search_documents:name": "a text filter on the indexed paths, nothing opened",
    "social_spss:formats": "output formats written in the chat's outputs folder",
    "trace_execution:focus": "function names or project files matched against the traced frames, nothing opened",
}


def _context(services) -> ToolContext:
    async def emit(event):
        return None
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)


def _is_text(schema) -> bool:
    if not isinstance(schema, dict):
        return False
    kinds = schema.get("type") if isinstance(schema.get("type"), list) else [schema.get("type")]
    items = schema.get("items")
    return "string" in kinds or ("array" in kinds and isinstance(items, dict) and items.get("type") == "string")


def _path_like(name: str, schema: dict) -> bool:
    return (name != "filename" and _is_text(schema)
            and bool(NAME_TOKENS & set(name.lower().split("_"))
                     or DESCRIPTION_START.search(str(schema.get("description") or ""))))


def _properties(schema) -> dict:
    return dict((schema or {}).get("properties") or {}) if isinstance(schema, dict) else {}


def _sites(tool):
    """(operation or None, argument, its schema, where: 'top' | the args object's name | an object argument's name)."""
    op_key, args_key = operation_keys(tool)
    nested = is_nested(tool.input_schema, args_key)
    top = {k: v for k, v in _properties(tool.input_schema).items() if k not in (op_key, args_key)}
    sites = [(None, name, schema, "top") for name, schema in top.items() if _path_like(name, schema)]
    for operation, spec in operation_specs(tool).items():
        sites += [(operation, name, schema, args_key if nested else "top")     # schedule_task: "schedule"
                  for name, schema in _properties(spec.args).items() if _path_like(name, schema)]
    for name, schema in top.items():                              # object arguments besides args (schedule)
        if isinstance(schema, dict) and schema.get("type") == "object":
            described = f"{schema.get('description') or ''} {tool.description}"
            for key in set(QUOTED_KEY.findall(described)) & NAME_TOKENS:
                sites.append((None, key, {"type": "string"}, name))
    return sites


def _discriminators(tool) -> list[dict]:
    """The calls to try: each operation of a tool without a catalogue that branches on an enum (speakers' action)."""
    if operation_specs(tool):
        return [{}]
    for key in ("action", "operation", "mode"):
        enum = _properties(tool.input_schema).get(key, {}).get("enum")
        if enum:
            return [{key: value} for value in enum]
    return [{}]


def _covered(tool, operation, name, schema, where, context) -> tuple[bool, bool]:
    """(the path rules see it, the network-user guard checks it) for a call naming a sentinel path there."""
    op_key, args_key = operation_keys(tool)
    sentinel = f"{SENTINEL_ROOT}/{tool.name}/{name}"
    value = [sentinel] if schema.get("type") == "array" else sentinel
    seen = guarded = False
    for base in _discriminators(tool):
        call = dict(base)
        if operation:
            call[op_key] = operation
        if where == "top":
            call[name] = value
        else:
            call[where] = {name: value}
        try:
            targets = [str(path) for path in call_target_paths(tool, call, context)]
        except (TypeError, ValueError, KeyError, AttributeError, OSError):
            targets = []
        seen = seen or (sentinel in targets and call_path_scope(tool, call) is not None)
        keys = path_argument_names(tool) | flat_path_arguments(tool, call) if where == "top" \
            else nested_path_keys(tool, call)
        guarded = guarded or name in keys
    return seen, guarded


def _never_restricted(tool, services) -> bool:
    context = ToolContext(conversation_id="x", model_name="m", services=services, emit=None, restricted=True)
    return restricted_refusal(tool, context) is not None


def test_every_path_argument_reaches_the_permission_checks(services):
    context = _context(services)
    missing = []
    for tool_name, tool in sorted(unique_tools().items()):
        never_restricted = _never_restricted(tool, services)
        for operation, name, schema, where in _sites(tool):
            if f"{tool_name}:{name}" in NOT_PATHS:
                continue
            seen, guarded = _covered(tool, operation, name, schema, where, context)
            if not seen or not (guarded or never_restricted):
                missing.append(f"{tool_name} {operation or ''} {where}.{name}: "
                               f"{'' if seen else 'not in target_paths; '}{'' if guarded else 'not guarded'}")
    assert not missing, ("path arguments the permission checks do not see: declare them (Tool.path_arguments, "
                         "OperationSpec.path_arguments, Tool.path_objects) or list them in NOT_PATHS with the reason:"
                         "\n" + "\n".join(missing))


def test_every_path_key_the_code_reads_is_declared():
    """Static: a path-like key the tool's code reads from its arguments is in its schema or a declared path argument."""
    undeclared = []
    for tool_name, tool in sorted(unique_tools().items()):
        try:
            source = inspect.getsource(type(tool))
        except (OSError, TypeError):
            continue
        declared = set(_properties(tool.input_schema)) | set(tool.path_arguments) | set(tool.path_objects)
        if is_nested(tool.input_schema, operation_keys(tool)[1]):
            declared |= set(NESTED_PATH_KEYS)                    # always paths inside args (call_paths.py)
        for spec in operation_specs(tool).values():
            declared |= set(_properties(spec.args)) | set(spec.path_arguments)
        for key in sorted(set(ARGUMENT_READ.findall(source)) - declared):
            if NAME_TOKENS & set(key.split("_")) and f"{tool_name}:{key}" not in NOT_PATHS:
                undeclared.append(f"{tool_name}: {key}")
    assert not undeclared, "path-like arguments read by the code but declared nowhere:\n" + "\n".join(undeclared)


def test_the_default_nested_keys_are_paths_wherever_a_catalogue_declares_them():
    """
    TM-1: path / file / paths / files inside args are ALWAYS treated as paths (call_paths.NESTED_PATH_KEYS). Every
    catalogue argument with such a name must therefore be a file or folder, never a name or a format.
    """
    is_path = re.compile(r"file|folder|director|table|\.\w+", re.I)
    wrong = []
    for tool_name, tool in sorted(unique_tools().items()):
        if not is_nested(tool.input_schema, operation_keys(tool)[1]):
            continue
        for operation, spec in operation_specs(tool).items():
            for name, schema in _properties(spec.args).items():
                if name in NESTED_PATH_KEYS and not is_path.search(str(schema.get("description") or "")):
                    wrong.append(f"{tool_name} {operation} args.{name}: {schema.get('description')!r}")
    assert not wrong, "args keys treated as paths that are not paths: rename them\n" + "\n".join(wrong)


def test_not_paths_lists_only_real_arguments():
    tools = unique_tools()
    stale = []
    for entry in NOT_PATHS:
        tool_name, name = entry.split(":")
        tool = tools.get(tool_name)
        if tool is None or not any(site[1] == name for site in _sites(tool)):
            stale.append(entry)
    assert not stale, f"NOT_PATHS entries that match no path-like argument any more: {stale}"


# --------------------------------------------------------------------------- #
# The declarations added by TM-2, end to end
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("tool_name, call", [
    ("ml_log", {"operation": "log", "args": {"script": "train.py", "data": ["d.csv"], "artifacts": ["m.pt"]}}),
    ("ml_runs", {"operation": "repro", "args": {"script": "train.py"}}),
    ("finetune_read", {"operation": "plan", "args": {"base_model": "model", "data": "set"}}),
    ("finetune_run", {"operation": "start", "args": {"base_model": "model", "data": "set"}}),
    ("bio_sequence", {"operation": "cai", "args": {"reference_path": "host.fasta"}}),
    ("schedule_task", {"kind": "reminder", "schedule_type": "event", "schedule": {"event": "folder", "path": "inbox"}}),
])
def test_tm2_declared_paths_are_seen_and_guarded(services, tmp_path, tool_name, call):
    from engine.tools.framework.access_guard import check_restricted_call

    tool = unique_tools()[tool_name]
    context = _context(services)
    targets = call_target_paths(tool, call, context)
    assert call_path_scope(tool, call) is not None
    values = [v for obj in call.values() if isinstance(obj, dict) for v in obj.values()]
    names = {str(item) for value in values for item in (value if isinstance(value, list) else [value])}
    for raw in names - {"reminder", "event", "folder", "plan", "start", "log", "repro", "cai"}:
        assert any(target.name == raw for target in targets), (raw, targets)
    restricted = ToolContext(conversation_id=context.conversation_id, model_name="m", services=services,
                             emit=context.emit, restricted=True)
    outside = {key: ({k: str(tmp_path / "outside") if k in nested_path_keys(tool, call) else v for k, v in value.items()}
                     if isinstance(value, dict) else value) for key, value in call.items()}
    refusal = asyncio.run(check_restricted_call(tool, outside, restricted))
    assert refusal and "not allowed" in refusal


def test_math_lab_sparse_solve_reads_the_file_the_checks_saw(services, tmp_path, monkeypatch):
    from engine.domains.science.mathematics import tools as math_tools

    matrix = tmp_path / "a.mtx"
    matrix.write_text("%%MatrixMarket matrix coordinate real general\n1 1 1\n1 1 2.0\n", encoding="utf-8")
    seen = {}

    async def compute(context, operation, args, readable=None):
        seen.update(operation=operation, args=args, readable=readable)
        return math_tools.ToolResult("ok")

    monkeypatch.setattr(math_tools, "_compute", compute)
    tool = unique_tools()["math_lab"]
    context = _context(services)
    call = {"operation": "sparse_solve", "args": {"file": str(matrix)}}
    assert matrix.resolve() in call_target_paths(tool, call, context)
    assert asyncio.run(tool.run(call, context)).ok
    assert seen["args"]["file"] == str(matrix.resolve()) and seen["readable"] == [matrix.resolve()]
    missing = asyncio.run(tool.run({"operation": "sparse_solve", "args": {"file": str(tmp_path / "no.mtx")}}, context))
    assert not missing.ok and "is not a file" in missing.output
