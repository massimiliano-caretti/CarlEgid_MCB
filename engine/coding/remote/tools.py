"""
The tools of a turn in a chat bound to a remote workspace (ToolContext.remote, engine/coding/remote/binding.py).

offered() swaps read_file, write_file, edit_file, multi_edit, list_directory, find_files, search_code, run_shell,
shell_session, run_tests and undo_changes for a RemoteTool: the SAME definition (name, description, schemas,
annotations: the model sees exactly the tools of before, so the prompt and the schema tokens do not change), with
run() acting on the remote folder (file_tools.py, command_tools.py). Nothing changes in a chat without a binding.

The permission path of the loop is unchanged; a RemoteTool declares what it needs:
  - always_confirm: the remote undo always; a remote command (run_shell, run_tests, shell_session run / start) only with
    remote_workspace.command_approval "always" (then no allow rule, "always allow", full access, preset or guardian
    approves it: engine/agents/loop/rule_check.py). With "rules" (the default, owner 2026-12-10, PC-3.3) it goes
    through the chat's permission rules like the same local command;
  - permission_plan: a command line that deletes or overwrites files, and an undo, ask the explicit destructive
    confirmation instead (refused where nobody can confirm it, never approved by anything else);
  - requires_confirmation: a secret-looking remote path (the rules of the local tools) asks first;
  - remote_destination: every call that changes or runs something sends data off this computer (a confidential
    chat asks, a network user's turn refuses it);
  - path_scope None: the local path rules and the write scope never judge a remote path as a local one.
remote_refusal() is the availability policy (engine/tools/framework/access_guard.py): a tool that works on THIS
computer's files or code is refused in a remote chat, and so is a remote tool for a network user or with the
computer access off. The local remote-capable tools are refused at run time if they ever arrive unswapped.
"""

from __future__ import annotations

from typing import Any

from engine.coding.remote import command_tools, file_tools
from engine.coding.remote.address import is_sensitive, resolve
from engine.coding.remote.transport import RemoteTransportError
from engine.coding.remote.workspace import RemoteOpError
from engine.core.i18n import msg
from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult, path_list, project_writes_of

REMOTE_TOOLS = frozenset(file_tools.HANDLERS) | frozenset(command_tools.HANDLERS)
LOCAL_GROUPS = frozenset({"files", "code"})          # tools on this computer's files, code and git
KEPT_LOCAL = frozenset({"lookup_api"})                # reads documentation, not files
NOT_REMOTE = frozenset({"delegate_task", "delegate_parallel", "code_mode", "run_helper"})   # would work locally
COPIED = ("name", "title", "description", "input_schema", "output_schema", "annotations", "group", "read_only",
          "plan_safe", "operations", "operation_key", "operation_args", "keyword_only", "owner_only",
          "harness_arguments", "multi_path")


def always_asks(workspace: Any) -> bool:
    """remote_workspace.command_approval "always": every remote command asks (an unknown value asks too)."""
    return str(getattr(getattr(workspace, "settings", None), "command_approval", "rules") or "rules") != "rules"


def _runs_command(name: str, arguments: dict) -> bool:
    return name in ("run_shell", "run_tests") or (name == "shell_session"
                                                   and arguments.get("action") in ("run", "start"))


class RemoteTool(Tool):
    """A local tool's definition with run() on the chat's remote workspace."""

    def __init__(self, local: Tool, workspace: Any):
        for attribute in COPIED:
            if hasattr(local, attribute):
                setattr(self, attribute, getattr(local, attribute))
        self.local = local
        self.workspace = workspace
        self.project_writes = project_writes_of(local)
        self.path_scope = None
        self.path_arguments = ()
        self.default_path = None
        self.repairs_read_paths = False
        self.reads_external_files = False

    def workspace_url(self, context: ToolContext | None = None) -> str:
        return self.workspace.address.url

    # ------------------------------------------------------------------ permissions

    def _paths(self, arguments: dict) -> list[str | None]:
        """The remote paths of the call (None for one outside the root: refused by run())."""
        raws = [arguments.get(key) for key in ("path", "cwd") if isinstance(arguments.get(key), str)]
        raws += path_list(arguments.get("paths"))
        return [resolve(raw, self.workspace.root) for raw in raws]

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        if self.name in ("search_code", "find_files") and ("hidden" in str(arguments.get("options") or "")
                                                          or arguments.get("hidden")):
            return True
        return any(path is not None and is_sensitive(path, self.workspace.root) for path in self._paths(arguments))

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        if self.name == "undo_changes" and arguments.get("action") == "undo":
            return True
        return _runs_command(self.name, arguments) and always_asks(self.workspace)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        if self.name == "undo_changes" and arguments.get("action") == "undo":
            return PermissionPlan(confirms_itself=True)
        if _runs_command(self.name, arguments) and command_tools.destructive_lines(str(arguments.get("command") or "")):
            return PermissionPlan(confirms_itself=True)
        return None

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return "" if self.read_only else self.workspace.address.url

    def permission_summary(self, arguments: dict) -> str:
        return msg("On the remote workspace {url}: {action}", url=self.workspace.address.url,
                   action=self.local.permission_summary(arguments))

    # ------------------------------------------------------------------ running

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            if self.name in file_tools.HANDLERS:
                return await file_tools.HANDLERS[self.name](self.workspace, arguments, context)
            return await command_tools.HANDLERS[self.name](self.workspace, arguments, context, self)
        except RemoteOpError as exc:
            return ToolResult.failure(str(exc))
        except RemoteTransportError as exc:
            return ToolResult.failure(f"remote workspace {self.workspace.address.url}: {exc}")
        except UnicodeEncodeError as exc:
            return ToolResult.failure(f"the text does not fit the remote file's encoding: {exc.reason}")


# --------------------------------------------------------------------------- #
# The turn's tools and the availability policy
# --------------------------------------------------------------------------- #

def swap(tool: Tool, context: Any) -> Tool:
    """The remote version of a remote-capable tool in a remote chat; the tool itself otherwise."""
    workspace = getattr(context, "remote", None)
    if workspace is None or tool.name not in REMOTE_TOOLS or isinstance(tool, RemoteTool):
        return tool
    return RemoteTool(tool, workspace)


def swapped(tools: list, context: Any) -> list:
    """The tools offered in this turn: remote versions swapped in, the local-only tools left out (remote chat)."""
    if getattr(context, "remote", None) is None:
        return list(tools)
    return [swap(tool, context) for tool in tools if remote_refusal(tool, context) is None]


def remote_refusal(tool: Any, context: Any, running: bool = False) -> str | None:
    """Why this tool cannot run in this turn of a remote chat (None = it can / not a remote chat)."""
    workspace = getattr(context, "remote", None)
    if workspace is None:
        return None
    url = workspace.address.url
    if isinstance(tool, RemoteTool) or tool.name in REMOTE_TOOLS:
        if getattr(context, "restricted", False):
            return f"the tool {tool.name} works on a remote host: not available to users connected from the network"
        if not getattr(context, "computer_access", True):
            return f"the tool {tool.name} works on a remote host, and the computer access is off in this chat"
        if running and not isinstance(tool, RemoteTool):
            return f"the tool {tool.name} would act on this computer, but this chat works on {url}"
        return None
    if tool.name in NOT_REMOTE or (tool.group in LOCAL_GROUPS and tool.name not in KEPT_LOCAL):
        return (f"the tool {tool.name} works on this computer's files, and this chat works on the remote folder "
                f"{url}: use {', '.join(sorted(REMOTE_TOOLS))}")
    return None
