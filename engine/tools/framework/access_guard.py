"""
Limits on the tools for users connected from the network (ToolContext.restricted), and for every account the tool
groups its groups allow (FEAT-19, group_refusal: engine/security/auth/user_groups.py).

Central check, run by the agent loop before every tool (including those of
the specialists), so that no tool can forget it:
  - no tools that access the computer (code, shell, desktop, email, MCP)
  - file paths must be inside the folders of the user's chats
    (attachments in data/files/<chat>, results in data/workspace/<chat>);
    relative paths become absolute inside the working folder. The paths inside the operation's
    args object count too (call_paths.py: args.path, args.file... of every tool, and those of the objects of a list
    in it, args.fragments[].path)
  - web addresses must be public sites (no internal services)

unavailable_reason() is the availability policy of a tool in a turn, whatever its arguments: find_tools lists and the
loop enables only the tools it allows, with the same checks the call meets at run time (restricted_refusal here,
plan_mode_allows, the project's toolbox), so discovery never promises a tool the run would refuse.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.platform.network import check_public_url
from engine.tools.framework.base import Tool, ToolContext, plan_mode_allows
from engine.tools.framework.temporary_refusal import refusal as temporary_refusal
from engine.tools.framework.call_paths import flat_path_arguments, listed_objects, nested_objects, nested_path_keys
from engine.core.service_views import ConversationStorage

# Arguments that contain file paths in every tool; each tool adds its own Tool.path_arguments (e.g. wait_for
# "target", explore "scope", edit_image "mask_path"). "target" is not global: find_related's target is a symbol.
PATH_ARGUMENTS = {"path", "destination", "sample_path", "start_image_path", "mask_path", "input_path", "new_path"}
LIST_PATH_ARGUMENTS = {"attachments"}
NAME_ARGUMENTS = {"filename"}           # only a name: the file ends up in the working folder
URL_ARGUMENTS = {"url"}


def _resolve(raw: str, context: ToolContext) -> Path:
    text = raw.strip()
    if text.startswith(("/", "~")):
        return Path(os.path.expanduser(text)).resolve()
    return (context.workspace / text).resolve()


def path_argument_names(tool: Tool) -> set[str]:
    """Arguments of this tool that hold paths: the common names plus the ones the tool declares."""
    declared = getattr(tool, "path_arguments", ()) or ()
    return PATH_ARGUMENTS | {name for name in declared if isinstance(name, str)}


def path_allowed(path: Path, context: ToolContext) -> bool:
    """Is the path inside the folder (attachments or working folder) of a chat that belongs to the user?"""
    services: ConversationStorage = context.services
    paths = services.settings.paths
    from engine.storage import media_home
    from engine.storage.temporary_chat import container
    homes = [base.resolve() for part in media_home.PARTS for base in media_home.chat_bases(paths.data_dir, part)] \
        if media_home.governs(paths.data_dir) else []   # every home's media/files and media/workspace
    for base in (paths.files_dir.resolve(), paths.workspace_dir.resolve(), container(paths.data_dir).resolve(), *homes):
        if path.is_relative_to(base) and path != base:
            conversation_id = path.relative_to(base).parts[0]
            conversation = services.conversations.get_conversation(conversation_id)
            return bool(conversation) and services.conversations.belongs_to(conversation, context.user_id)
    return False


def restricted_refusal(tool: Tool, context: ToolContext) -> str | None:
    """Why a network user's turn can never run this tool, whatever the arguments (None = it can / not such a turn)."""
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS     # local import: avoids a circular import

    if not context.restricted:
        return None
    if tool.group in COMPUTER_ACCESS_GROUPS:
        return f"the tool {tool.name} requires access to the computer, which is not available to users connected from the network"
    if getattr(tool, "owner_only", False):
        return f"the tool {tool.name} is reserved to the owner of this computer"
    return None


def group_refusal(tool: Tool, context: ToolContext) -> str | None:
    """FEAT-19: why the groups of the turn's account refuse this tool (None = allowed, or no group limits tools)."""
    services = getattr(context, "services", None)
    if services is None or getattr(services, "database", None) is None:
        return None
    from engine.security.auth.user_groups import tool_refusal

    return tool_refusal(tool, services, context.user_id)


def remote_refusal(tool: Tool, context: ToolContext, running: bool = False) -> str | None:
    """A chat bound to a remote workspace: the tools of this computer's files are not available (engine/coding/remote)."""
    if getattr(context, "remote", None) is None:
        return None
    from engine.coding.remote.tools import remote_refusal as refusal_of

    return refusal_of(tool, context, running)


def side_refusal(tool: Tool, context: ToolContext) -> str | None:
    """DESK-16 (engine/tools/desktop/sides.py): the coding agent never gets desktop input, the desktop agent never
    gets commands or file writes. Looked up only when loaded: nothing is imported for it."""
    import sys

    sides = sys.modules.get("engine.tools.desktop.sides")
    return sides.tool_refusal(tool, context) if sides is not None else None


def unavailable_reason(tool: Tool, context: ToolContext, policy=None) -> str | None:
    """
    Why this tool cannot run in this turn whatever its arguments (None = available): the chat's computer access, a
    network user's limits, plan mode / a read-only turn, the project's toolbox (`policy`, engine/agents/tool_choice/
    toolbox.py). Used by find_tools and by the loop's enabling; the run-time path applies the same checks.
    """
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS

    gone = tool.unavailable()
    if gone:
        return gone
    if not context.computer_access and tool.group in COMPUTER_ACCESS_GROUPS:
        return f"the tool {tool.name} requires access to the computer, which is off in this chat"
    refusal = (restricted_refusal(tool, context) or temporary_refusal(tool)   # a temporary chat saves nothing
               or group_refusal(tool, context))                               # FEAT-19: the account's groups
    if refusal:
        return refusal
    if context.plan_mode and not plan_mode_allows(tool):
        return f"the tool {tool.name} changes things: not available in a plan-mode / read-only turn"
    if (refusal := remote_refusal(tool, context)):            # a chat bound to a remote workspace
        return refusal
    return policy.refusal(tool) if policy is not None else None


def _check_paths(arguments: dict, path_keys: set[str], list_keys: set[str], context: ToolContext) -> str | None:
    """The path arguments of one level checked for a network user and made absolute in place; the refusal or None."""
    for key, value in list(arguments.items()):
        if key in path_keys and isinstance(value, str) and value.strip():
            resolved = _resolve(value, context)
            if not path_allowed(resolved, context):
                return f"path not allowed ({value}): you can only use the files of this user's chats"
            arguments[key] = str(resolved)
        elif (key in list_keys or key in path_keys) and isinstance(value, list):
            resolved_items = []
            for item in value:
                resolved = _resolve(str(item), context)
                if not path_allowed(resolved, context):
                    return f"path not allowed ({item}): you can only use the files of this user's chats"
                resolved_items.append(str(resolved))
            arguments[key] = resolved_items
    return None


async def check_restricted_call(tool: Tool, arguments: dict, context: ToolContext) -> str | None:
    """
    None when the call is allowed (arguments with paths are made absolute),
    otherwise the reason for the refusal to return to the model.
    """
    refusal = (restricted_refusal(tool, context) or temporary_refusal(tool) or group_refusal(tool, context)
               or remote_refusal(tool, context, running=True) or side_refusal(tool, context))
    if refusal or not context.restricted:
        return refusal
    path_keys = path_argument_names(tool) | flat_path_arguments(tool, arguments)
    refusal = _check_paths(arguments, path_keys, LIST_PATH_ARGUMENTS, context)
    if refusal:
        return refusal
    # The paths inside the operation's args object and the tool's path_objects (call_paths.py): the same check. A new
    # dictionary: the model's call, kept as written in the history, is never modified
    nested_keys = nested_path_keys(tool, arguments)
    for name, nested in nested_objects(tool, arguments):
        checked = dict(nested)
        refusal = _check_paths(checked, nested_keys, set(), context)
        if refusal:
            return refusal
        for key, index, item in listed_objects(checked):       # fragments: [{"path": ...}]: the same check
            listed = dict(item)
            refusal = _check_paths(listed, nested_keys, set(), context)
            if refusal:
                return refusal
            if listed != item:
                checked[key] = [*checked[key][:index], listed, *checked[key][index + 1:]]
        if checked != nested:
            arguments[name] = checked
    for key, value in list(arguments.items()):
        if key in path_keys or key in LIST_PATH_ARGUMENTS:
            continue                                  # checked above as a path
        if key in NAME_ARGUMENTS and isinstance(value, str) and (any(sep in value for sep in "/\\:")
                                                                   or value.strip().startswith(("~", ".."))):
            return f"{key} must be only a file name, without folders"
        elif key in URL_ARGUMENTS and isinstance(value, str) and value.strip():
            problem = await check_public_url(value.strip())
            if problem:
                return problem
    return None
