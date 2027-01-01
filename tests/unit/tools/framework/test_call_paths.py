"""
Paths inside the operation's args object (engine/tools/framework/call_paths.py) meet the same permission checks as
top-level ones: the user's deny rules (path_rules) and a network user's limits (access_guard.check_restricted_call),
for every tool, with no per-tool special case.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.security.permissions.path_rules import ACTION_DENY, SCOPE_ALL
from engine.tools.framework.access_guard import check_restricted_call
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from engine.tools.framework.call_paths import call_path_scope, call_target_paths, nested_path_values
from engine.tools.framework.operations import OperationSpec


class Plain(Tool):
    """No path_scope, no catalogue: a nested args.file is still a read the rules see."""
    name, description, read_only = "plain_nested", "Reads args.file.", True
    input_schema = {"type": "object", "properties": {"operation": {"type": "string"}, "args": {"type": "object"}}}

    async def run(self, arguments, context):
        return ToolResult("ok")


class Declared(Plain):
    name = "declared_nested"
    operations = {"match": OperationSpec("Match against a library", path_arguments=("library",)),
                  "plain": OperationSpec("Nothing")}


def _context(services, restricted=False):
    async def emit(event):
        return None
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       restricted=restricted)


def _tools():
    from engine.domains.humanities.geography.tools import GeoComputeTool
    from engine.domains.science.physics.tools import PhysAnalyzeTool

    return [(GeoComputeTool(), {"operation": "area"}), (PhysAnalyzeTool(), {"operation": "fit_file"}),
            (Plain(), {"operation": "x"})]


def test_nested_keys_default_tool_and_operation_declarations():
    assert nested_path_values(Plain(), {"args": {"file": "a.csv", "paths": ["b", " "], "note": "c"}}) == [
        ("file", "a.csv"), ("paths", "b")]
    assert nested_path_values(Declared(), {"operation": "match", "args": {"library": "lib.jdx"}}) == [
        ("library", "lib.jdx")]
    assert nested_path_values(Declared(), {"operation": "plain", "args": {"library": "lib.jdx"}}) == []
    assert call_path_scope(Plain(), {"args": {"file": "a"}}) == PATH_SCOPE_READ
    assert call_path_scope(Plain(), {"args": {}}) is None


@pytest.mark.parametrize("index", [0, 1, 2])
def test_a_deny_rule_refuses_a_path_inside_args(services, tmp_path, index):
    tool, call = _tools()[index]
    secret = tmp_path / "private" / "data.csv"
    secret.parent.mkdir()
    secret.write_text("x,y\n1,2\n", encoding="utf-8")
    context = _context(services)
    services.path_rules.add(None, ACTION_DENY, str(secret.parent), SCOPE_ALL)
    call = {**call, "args": {"path": str(secret)}}
    assert secret.resolve() in call_target_paths(tool, call, context)
    check = services.path_rules.check(tool, call, context)
    assert check.refusal and "DENIES" in check.refusal and tool.name in check.refusal


@pytest.mark.parametrize("index", [0, 1, 2])
def test_a_network_user_cannot_reach_outside_files_through_args(services, tmp_path, index):
    tool, call = _tools()[index]
    context = _context(services, restricted=True)
    outside = {**call, "args": {"path": str(tmp_path / "other.csv")}}
    refusal = asyncio.run(check_restricted_call(tool, outside, context))
    assert refusal and "path not allowed" in refusal
    nested = {"path": "data.csv"}
    inside = {**call, "args": nested}
    assert asyncio.run(check_restricted_call(tool, inside, context)) is None
    assert inside["args"]["path"] == str((context.workspace / "data.csv").resolve())    # made absolute
    assert nested == {"path": "data.csv"}                  # the model's own call (the history) is not modified


def test_sys_fix_edit_config_path_meets_the_rules(services, tmp_path):
    from engine.domains.computing.sysadmin.tools import SysFixTool

    tool, context = SysFixTool(), _context(services)
    config = tmp_path / "etc" / "app.conf"
    config.parent.mkdir()
    config.write_text("a = 1\n", encoding="utf-8")
    services.path_rules.add(None, ACTION_DENY, str(config.parent), SCOPE_ALL)
    call = {"action": "edit_config", "path": str(config), "find": "1", "replace": "2"}
    check = services.path_rules.check(tool, call, context)
    assert check.refusal and "DENIES sys_fix" in check.refusal
    refusal = asyncio.run(check_restricted_call(tool, call, _context(services, restricted=True)))
    assert refusal and "reserved to the owner" in refusal                        # owner_only, before any path


class Flat(Plain):
    """A FLAT catalogue (no args object): an operation's path_arguments sit at the top level."""
    name = "flat_declared"
    input_schema = {"type": "object", "properties": {"operation": {"type": "string"}, "library": {"type": "string"}}}
    path_scope = PATH_SCOPE_READ
    operations = {"match": OperationSpec("Match against a library", path_arguments=("library",)),
                  "plain": OperationSpec("Nothing")}


class WithObject(Plain):
    """Tool.path_objects: the path keys of another object argument (schedule_task's schedule) are paths too."""
    name = "object_paths"
    input_schema = {"type": "object", "properties": {"schedule": {"type": "object"}}}
    path_objects = ("schedule",)


def test_flat_operation_path_arguments_and_path_objects(services, tmp_path):
    context = _context(services)
    library = tmp_path / "lib.jdx"
    assert library.resolve() in call_target_paths(Flat(), {"operation": "match", "library": str(library)}, context)
    assert call_target_paths(Flat(), {"operation": "plain", "library": str(library)}, context) == []
    watched = {"schedule": {"event": "folder", "path": str(tmp_path / "inbox")}}
    assert nested_path_values(WithObject(), watched) == [("path", str(tmp_path / "inbox"))]
    assert call_path_scope(WithObject(), watched) == PATH_SCOPE_READ
    restricted = _context(services, restricted=True)
    for tool, call in ((Flat(), {"operation": "match", "library": str(library)}), (WithObject(), watched)):
        refusal = asyncio.run(check_restricted_call(tool, dict(call), restricted))
        assert refusal and "path not allowed" in refusal


def test_paths_inside_a_list_of_objects_meet_the_network_user_limits(services, tmp_path):
    """bio_cloning's fragments[].path (a list of objects inside args): the path rules saw it, a network user's limits
    did not. Now the same check: outside the user's chats refused, inside made absolute (on a copy), a fragment given
    as a sequence untouched."""
    from engine.domains.science.bioinformatics.tools import BioCloningTool

    tool = BioCloningTool()
    private = str(tmp_path / "private.fa")
    outside = {"operation": "gibson", "args": {"fragments": [{"name": "a", "sequence": "ATGC"}, {"path": private}]}}
    assert ("fragments[].path", private) in nested_path_values(tool, outside)
    restricted = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, outside, restricted))
    assert refusal and "path not allowed" in refusal and "private.fa" in refusal
    own = [{"name": "a", "sequence": "ATGC"}, {"path": "part.fa"}]
    inside = {"operation": "gibson", "args": {"fragments": own}}
    assert asyncio.run(check_restricted_call(tool, inside, restricted)) is None
    assert inside["args"]["fragments"] == [{"name": "a", "sequence": "ATGC"},
                                           {"path": str((restricted.workspace / "part.fa").resolve())}]
    assert own == [{"name": "a", "sequence": "ATGC"}, {"path": "part.fa"}]      # the model's call is not modified
    assert (tmp_path / "private.fa").resolve() in call_target_paths(tool, outside, _context(services))
