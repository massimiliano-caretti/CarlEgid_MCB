"""
Contract shared by all the agent's tools.

A tool declares:
  - name / title / description / input_schema / output_schema / annotations
                                     -> its canonical definition (definition(): a ToolDefinition shaped like the MCP
                                        tool descriptor, engine/tools/framework/definition.py; schema() is the
                                        function-calling format sent to the model, made by the one adapter there)
  - group                            -> category (web, code, files, computer, media, models)
  - run(arguments, context)          -> executes and returns a ToolResult
  - permission_summary(arguments)    -> text shown to the user when permission is needed
  - read_only                        -> True only if it never changes anything (allowed in plan mode)
  - plan_safe                        -> not read-only, but it enforces the plan mode itself (allowed there too)
  - path_scope / target_paths()      -> which paths the call acts on, and how (path permission rules)
The operational declarations (group, read_only, path_scope, keyword_only, owner_only...) are CarlEgid's own metadata,
read together through ops() (a ToolOps); they never enter the MCP descriptor. The ToolContext gives the tool everything it
needs (engine services, working folder of the chat, event emission).
"""

from __future__ import annotations

import json
import os
import re
from abc import ABC, abstractmethod
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Iterator

from engine.core import stream_events
from engine.tools.framework.definition import (EMPTY_INPUT_SCHEMA, ToolAnnotations, ToolDefinition, ToolOps,
                                               derived_annotations, function_tool)

if TYPE_CHECKING:
    from engine.core.service_views import TurnServices

# ToolResult.error_kind of a failed call, the three kinds an MCP client tells apart. Protocol: the call itself is wrong
# (unknown tool, arguments not a JSON object); invalid input: arguments not readable; execution: anything else
ERROR_PROTOCOL = "protocol"
ERROR_INVALID_INPUT = "invalid_input"
ERROR_EXECUTION = "execution"


@dataclass
class ToolResult:
    output: str
    ok: bool = True
    files: list[Path] = field(default_factory=list)     # produced files to show in the chat
    preview: dict | None = None                         # content to show in the preview panel
    enable_tools: list[str] | None = None               # tools to enable for the next steps (find_tools)
    choices: list[str] | None = None                    # clickable options to show to the user (ask_user)
    choice_previews: list[str] | None = None            # one short preview per choice (agent.ask_user_previews)
    choice_questions: list[dict] | None = None          # ask_user's full questions (recommended, details, multi)
    end_turn: bool = False                              # the turn ends here: waiting for the user's answer
    end_text: str | None = None                         # text shown when the turn ends here (default: output)
    cards: list[dict] | None = None                     # special chat attachments with a "kind" (e.g. the Arena card)
    error_kind: str = ""                                # failed call: ERROR_PROTOCOL / _INVALID_INPUT / _EXECUTION
    # Structured payload of the result (MCP structuredContent): a JSON object matching the tool's output_schema (or
    # its operation's), checked by validation.check_structured; None = text only. The text output stays as it is
    structured: dict | None = None
    display_output: str | None = None    # what the chat shows instead of `output` (the diff of an edit)
    receipts: list | None = None         # effects to verify after the call (engine/tools/framework/receipts.py)
    # Pictures the turn's model sees with this result ("model_image" attachments: read_file of an image / PDF pages,
    # engine/tools/files/visual_read.py); saved with the tool message, sent as its images by the context builder
    images: list[dict] | None = None
    # MCP resource links of the result ({"uri", "name", "title", "mimeType", "size"[, "text" embedded]}; chat: ignored)
    resources: list[dict] | None = None

    def __post_init__(self) -> None:
        if not self.ok and not self.error_kind:
            self.error_kind = ERROR_EXECUTION

    @classmethod
    def failure(cls, message: str, kind: str = ERROR_EXECUTION) -> "ToolResult":
        return cls(output=f"ERROR: {message}", ok=False, error_kind=kind)

    def partial(self, failed: dict[str, str]) -> "ToolResult":
        """
        A successful result some of whose checks failed (AR-21): never hidden inside the payload. The first output line
        says "PARTIAL: <check> failed (<reason>); ..." (each reason on one line, cut at PARTIAL_REASON_CHARS: the
        payload keeps it whole) and structured["partial"] lists the failed checks (a tool with an output schema
        declares "partial" in it). Nothing failed: the result unchanged.
        """
        if not failed:
            return self
        line = PARTIAL_PREFIX + "; ".join(f"{name} failed ({_one_line(reason, PARTIAL_REASON_CHARS)})"
                                          for name, reason in failed.items())
        self.output = f"{line}\n{self.output}"
        names = list(dict.fromkeys([*((self.structured or {}).get("partial") or []), *failed]))
        self.structured = {**(self.structured or {}), "partial": names}
        return self


PARTIAL_PREFIX = "PARTIAL: "
PARTIAL_REASON_CHARS = 200


def _one_line(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class CheckFailed(Exception):
    """One check of a tool failed while the rest of its result stands: the tool reports it with ToolResult.partial."""

    def __init__(self, check: str, reason: str):
        super().__init__(f"{check}: {reason}")
        self.check, self.reason = check, str(reason)

    def entry(self) -> dict[str, str]:
        """The failed check's place in the tool's payload, as the payload showed it before (AR-21)."""
        return {"error": self.reason}


@dataclass
class ToolContext:
    conversation_id: str
    model_name: str
    services: "TurnServices"              # what a turn reaches (engine/core/service_views/turns.py, AR-11)
    emit: Callable[[stream_events.StreamEvent], Awaitable[None]]
    computer_access: bool = True          # if False no code/shell/desktop/email
    agent_label: str | None = None        # name of the specialist at work (None = main agent)
    # Messages written by the user during the current turn (read by the specialists at their safe points)
    user_updates: Callable[[], list[str]] | None = None
    user_id: str | None = None            # signed-in user (None = guest)
    active_tools: list[str] | None = None  # names of the tools currently offered to the model
    allowed_tools: tuple[str, ...] | None = None   # allowed-tools globs of a /skill or file command (None = no limit)
    tool_budget: Any = None               # tools fitted to a small context (tool_fit.py ToolBudget); None = no limit
    open_artifact_id: str = ""            # the user's artifact open beside the chat (artifacts/chat_turn.py), "" none
    open_artifact_message: str = ""       # the turn's message about it (artifacts/scope_guard.py keeps what it never asked)
    restricted: bool = False              # user connected from the network: only the files of their chats, only public sites
    # A person at the CarlEgid window can answer a question of a tool (set by the chat runner for normal turns; False
    # for automations, scheduled tasks, remote channels, sub-agents and direct tool calls)
    interactive: bool = False
    typed_by_user: bool = False           # a command the person typed in the shared terminal panel (shell_session run)
    project_root: Path | None = None      # project opened by the user ("open project"): root for the code
    # Extra working folders added to the chat with /add-dir (engine/coding/workspace/added_folders.py): the permission checks
    # treat them exactly like project_root (freely writable, sandbox binds, impact zone); () = none
    extra_roots: tuple[Path, ...] = ()
    plan_mode: bool = False               # "Plan first" turn: only read-only tools may run
    effort: str = "normal"                # effort of the turn: fast | normal | deep | heavy
    fast_mode: bool = False               # the chat's fast mode on the same model: never thinks (strategy/fast_mode.py)
    language: str = ""                    # language of the interface / of the answers ("" = unknown)
    freeze_memory: bool = False           # evaluation turn: no lessons from past errors are added to tool results
    seed: int | None = None               # repeatable turn: the sampling seed of its model calls (None = the backend's)
    learn: bool = True                    # False in temporary chats and frozen turns: nothing is saved to memory
    media_state: dict | None = None       # media player of the interface (engine/assistant/media_player.py), None = closed
    client: str = ""                      # interface of the turn: "vscode" (its panel has no camera) | "" (web)
    strategy_budget: Any = None           # engine/agents/strategy_budget.TurnBudget of the turn (None = no gate)
    # Runs one tool call of the turn through the loop's full permission path (engine/agents/loop/turn_tools.py):
    # set only when code mode is on (agent.code_mode); async (name, arguments) -> ToolResult
    call_tool: Callable[[str, dict], Awaitable["ToolResult"]] | None = None
    # Delegation state of the turn (engine/agents/delegation/turn.py DelegationTurn: the user's request, attachments,
    # Intent Contract, offers, outcomes; None = no delegation context) and the depth of this agent: 0 the main agent,
    # 1 a delegated agent, 2 a helper it called (never delegates further)
    delegation: Any = None
    delegation_depth: int = 0
    delegation_helpers: tuple[str, ...] = ()   # agents this delegated agent may call (nested delegation, depth 1)
    delegation_loop: Any = None           # the AgentLoop running with this context (sub-agents): helpers charge it
    remote: Any = None                    # the chat's remote SSH workspace (engine/coding/remote): None = this computer

    @property
    def workspace(self) -> Path:
        """Working folder of the chat: scripts in scripts/, results in outputs/."""
        from engine.storage.temporary_chat import chat_folder        # a temporary chat's: inside TEMPORARY_CHAT
        directory = chat_folder(self.services.settings.paths.workspace_dir, self.conversation_id, "workspace")
        (directory / "scripts").mkdir(parents=True, exist_ok=True)
        (directory / "outputs").mkdir(parents=True, exist_ok=True)
        (directory / "downloads").mkdir(parents=True, exist_ok=True)
        return directory

    @property
    def code_root(self) -> Path:
        """Root for relative paths and code searches: the open project or the working folder."""
        return self.project_root or self.workspace

    async def status(self, text: str) -> None:
        await self.emit(stream_events.status(text))


@dataclass
class PermissionPlan:
    """
    How the permission step treats ONE call of a tool that refines its policy per call (Tool.permission_plan).
    skip:            no dialog at all (e.g. reading the page already open, closing the tool's own session)
    scope / label:   a narrower "always allow" offered in the dialog (decision allow_scope), e.g. "site:example.com"
    confirms_itself: the tool asks its own explicit confirmation right before acting (the dialog is the tool's)
    summary:         replaces permission_summary() in the dialog (e.g. the element of the page and its text)
    always_ask / warning: the dialog every time (full access too), with this caution (a changed MCP tool)
    """
    skip: bool = False
    scope: str = ""
    scope_label: str = ""
    scope_kind: str = ""                 # "" = a web site (the browser), "chat" = one chat of an external agent
    confirms_itself: bool = False
    summary: str = ""
    always_ask: bool = False
    warning: str = ""


class Tool(ABC):
    # The canonical definition (definition()): the fields of an MCP tool descriptor
    name: str = ""
    title: str | None = None                      # human-readable name for clients (None = the name)
    description: str = ""
    input_schema: dict[str, Any] = EMPTY_INPUT_SCHEMA   # JSON Schema of the arguments, always {"type": "object", ...}
    output_schema: dict[str, Any] | None = None   # JSON Schema of a structured result (None = text only)
    annotations: ToolAnnotations | None = None    # MCP hints; None = derived from the operational metadata below
    # Operation catalogue (engine/tools/framework/operations.py) of a tool that does several things through one
    # discriminator argument: {name: OperationSpec(summary, args schema, output_schema)} or a lazy source with specs().
    # Never part of the descriptor: the arguments of a call are validated against its operation's schema, and
    # find_tools "<tool> <operation>" shows them on demand. operation_args: the object argument holding them ("args";
    # a tool without that property is flat: the operation's arguments are first-level properties)
    operations: Any = None
    operation_key: str = "operation"
    operation_args: str = "args"
    # Operational metadata of CarlEgid (ops()): never part of the MCP descriptor
    group: str = "general"
    # True only for tools that never write files, run commands or act outside (default False); plan mode: only these
    read_only: bool = False
    # Not read-only, but safe in a read-only / plan-mode turn because the tool carries the plan mode into everything it
    # starts (delegate_task: the sub-agent's context inherits plan_mode and refuses any write). Kept by the read-only
    # turns and allowed by the loop's plan-mode check; nothing else treats it as read-only (parallel runs, MCP hints)
    plan_safe: bool = False
    # Path permission rules: what the paths of target_paths() are used for
    # (PATH_SCOPE_READ, PATH_SCOPE_WRITE, PATH_SCOPE_SHELL) or None when the tool acts on no path
    path_scope: str | None = None
    path_arguments: tuple[str, ...] = ("path",)   # arguments holding paths (strings or lists of strings)
    # Path arguments a tool with a READ scope writes into (academic_paper's destination `folder`): the path rules also
    # judge them as a write (call_paths.call_write_targets), so a file_write rule catches them
    write_path_arguments: tuple[str, ...] = ()
    # Object arguments besides the operation's args whose path keys hold paths (engine/tools/framework/call_paths.py)
    path_objects: tuple[str, ...] = ()
    default_path: str | None = None               # path used when no argument gives one ("." = open project or working folder)
    paths_from_process_cwd: bool = False          # run() resolves relative paths from the engine's folder (os.path.expanduser)
    repairs_read_paths: bool = False              # read/list tool: a mistyped path is repaired (engine/tools/framework/path_repair.py)
    # The result holds the text of the files in its path arguments: when one of them came from outside (downloaded
    # or attached) the injection guard fences the result as untrusted data (engine/security/guards/injection_guard.py)
    reads_external_files: bool = False
    # Offered to the main loop only through a keyword match, never as a semantic extra (tool_selector.py; the main-loop
    # tools of the domain agents, engine/domains/framework/registry.py install)
    keyword_only: bool = False
    # Refused in a network user's turn (engine/tools/framework/access_guard.py), e.g. the tools of an owner-only domain agent
    owner_only: bool = False
    # How the tool can change the files of the folder it works in (the open project, else the chat's working folder):
    # PROJECT_EDITS / PROJECT_FILES / "" (never). None = from path_scope: a write or shell scope may write files.
    # The ONE source of the parallel-writer rules (engine/agents/delegation/writers.py): read it with project_writes_of()
    project_writes: str | None = None
    # The arguments CarlEgid calls the tool with by itself when an answer announced the step and never made it
    # (engine/agents/loop/harness_announced.py); None = never: only where no argument needs the model's choice
    harness_arguments: dict | None = None
    # What a call makes for the eye, seen by vision before the answer tells it (loop/visual_kinds.py): image, video, page,
    # document, any (by extension: a script), "" nothing; visual_repair: a low score asks the one repair round
    visual_output: str = ""
    visual_repair: bool = False
    diagnostic_files: tuple[str, ...] = ()   # work files a call leaves, globs in the chat's folder (SG-3 diagnose_turn)

    def unavailable(self) -> str | None:
        """Why the tool cannot run now whatever the turn (an MCP server whose circuit is open); None = it can."""
        return None

    def target_paths(self, arguments: dict, context: "ToolContext") -> list[Path]:
        """
        Paths this call acts on (files read or written, folder where a command runs), absolute
        and with the symbolic links resolved. Relative paths start from the open project (or the working folder).
        The path arguments inside the operation's args object count too (engine/tools/framework/call_paths.py).
        """
        if not self.path_scope:
            return []
        from engine.tools.framework.call_paths import flat_path_arguments, nested_path_values

        raw: list[str] = []
        for key in (*self.path_arguments, *sorted(flat_path_arguments(self, arguments) - set(self.path_arguments))):
            value = arguments.get(key)
            values = value if isinstance(value, list) else [value]
            raw += [str(item) for item in values if isinstance(item, str) and item.strip()]
        raw += [value for _, value in nested_path_values(self, arguments) if value not in raw]
        if not raw and self.default_path:
            raw = [self.default_path]
        base = self.path_base(context)
        targets = [resolve_target(text, base) for text in raw]
        if self.repairs_read_paths:
            # the permission checks see the same repaired path that run() uses (engine/tools/framework/path_repair.py)
            from engine.tools.framework.path_repair import repair_read_path
            targets = [repair_read_path(text, target, base, context)[0] for text, target in zip(raw, targets)]
        return targets

    def path_base(self, context: "ToolContext") -> Path:
        """Folder the relative paths start from: it must be the same one run() uses."""
        return Path.cwd() if self.paths_from_process_cwd else context.code_root

    def definition(self) -> ToolDefinition:
        """
        The canonical definition of the tool (engine/tools/framework/definition.py), built from its declaration at
        this moment: a tool that changes a field for a turn (a settings variant, the enum of the agents) shows it.
        output_schema: the tool's own, else the one schema every operation of its catalogue declares (operations.py
        common_output_schema; none when they differ). annotations: the declared hints over the derived ones
        (derived_annotations); this is also exactly what the MCP server exports.
        """
        output_schema = self.output_schema
        if output_schema is None and self.operations is not None:
            from engine.tools.framework.operations import common_output_schema, operation_specs

            output_schema = common_output_schema(operation_specs(self))
        return ToolDefinition(name=self.name, title=self.title or None, description=self.description,
                              input_schema=self.input_schema, output_schema=output_schema,
                              annotations=(self.annotations or ToolAnnotations()).over(derived_annotations(self.ops())))

    def ops(self) -> ToolOps:
        """CarlEgid's operational metadata of the tool in one snapshot (never part of the MCP descriptor)."""
        return ToolOps(
            group=self.group, read_only=bool(self.read_only), plan_safe=bool(self.plan_safe),
            path_scope=self.path_scope, path_arguments=tuple(self.path_arguments), default_path=self.default_path,
            paths_from_process_cwd=bool(self.paths_from_process_cwd), repairs_read_paths=bool(self.repairs_read_paths),
            reads_external_files=bool(self.reads_external_files), keyword_only=bool(self.keyword_only),
            owner_only=bool(self.owner_only), project_writes=project_writes_of(self),
            outward=bool(getattr(self, "outward", False)), offline_only=bool(getattr(self, "offline_only", False)))

    def schema(self) -> dict[str, Any]:
        """The definition in the function-calling format of Ollama / llama.cpp / OpenAI (the one adapter)."""
        return function_tool(self.definition())

    def requires_confirmation(self, arguments: dict, context: "ToolContext") -> bool:
        """True if THIS call must be confirmed even when the tool is "auto" (sensitive cases)."""
        return False

    def always_confirm(self, arguments: dict, context: "ToolContext") -> bool:
        """
        True if THIS call shows its dialog every time: full access, "always allow" and an "auto" policy never approve
        it (permission_manager always_ask). Default: the outward tools (git_push, forge_pr, elx_upload...); the
        hardware actions (serial send, PTZ, Blink arming, the computer's audio output, Home Assistant control) by
        their action (D64). Where nobody can answer (automations, channels) the call follows their own rules.
        """
        return bool(getattr(self, "outward", False))

    def permission_plan(self, arguments: dict, context: "ToolContext") -> PermissionPlan | None:
        """None = the normal permission flow of the tool's policy (see PermissionPlan)."""
        return None

    def remote_destination(self, arguments: dict, context: "ToolContext") -> str:
        """
        Where THIS call sends data outside this computer ("" = nowhere): in a chat holding confidential data
        (engine/security/privacy/sensitive.py) such a call always asks, with a warning naming the category, and a network
        user's turn refuses it. Default: the outward tools (git_push, forge_pr) by their name.
        """
        return self.name if getattr(self, "outward", False) else ""

    def redact_arguments(self, arguments: dict, context: "ToolContext") -> dict | None:
        """
        Copy of the arguments safe to show, log and store (a password or card number typed for the user replaced by
        a mask), or None when nothing is secret. The model keeps the real arguments within the turn.
        """
        return None

    def audit_summary(self, result: "ToolResult") -> str:
        """What CarlEgid's audit log keeps of the result (default: the output, cut by the log)."""
        return result.output

    def permission_summary(self, arguments: dict) -> str:
        """Readable description of the action, shown in the permission dialog."""
        return f"{self.name}: {json.dumps(arguments, ensure_ascii=False)[:2000]}"

    @abstractmethod
    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        ...


# ---------------------------------------------------------------------------
# Utilities shared by the tools
# ---------------------------------------------------------------------------

# Scopes of Tool.path_scope (the path permission rules can target one of them, or all)
PATH_SCOPE_READ = "file_read"
PATH_SCOPE_WRITE = "file_write"
PATH_SCOPE_SHELL = "shell"

# Tool.project_writes. EDITS: the tool exists to change the project's existing files in place (edit, patch, symbol
# replacement, refactor, notebook cells, undo, applying candidates or an isolated diff): a run with it is a code edit
# whose result can come back as a diff from a worktree. FILES: it may write files at the paths it is given or anywhere
# in the folder it runs in (write_file, shell, Python, tests, git, archives, in-place format edits, every MCP tool: a
# remote readOnlyHint is unverified): two such runs in the same folder must take turns.
PROJECT_EDITS = "edits"
PROJECT_FILES = "files"


def project_writes_of(tool: Any) -> str:
    """PROJECT_EDITS, PROJECT_FILES or "" for a tool object or class: its declaration, else derived from path_scope."""
    declared = getattr(tool, "project_writes", None)
    if declared is not None:
        return declared
    return PROJECT_FILES if getattr(tool, "path_scope", None) in (PATH_SCOPE_WRITE, PATH_SCOPE_SHELL) else ""


def path_list(value) -> list[str]:
    """
    A list-of-strings argument (paths, names, queries) as a list: a list, or ONE value given as a string (never split
    into its characters, as iterating the string would).
    """
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(item) for item in value or [] if str(item).strip()] if isinstance(value, (list, tuple)) else []


def resolve_target(raw: str, base: Path) -> Path:
    """
    Absolute real path ("~" expanded, relative paths from `base`, symbolic links resolved). A path wrapped in quotes
    (copied from a shell command: "/home/me/My Project/a.txt") is accepted as the path inside them.
    """
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    text = os.path.expanduser(text)
    path = Path(text) if os.path.isabs(text) else base / text
    return Path(os.path.realpath(path))


# --------------------------------------------------------------------------- #
# Paths with spaces in shell commands ("/home/me/PYTHON CODE/..." breaks an unquoted command in two)
# --------------------------------------------------------------------------- #

def shell_path(path: Path | str) -> str:
    """The path as a shell word: quoted when it has spaces or other shell characters."""
    import shlex

    return shlex.quote(str(path))


def compact_results(context: "ToolContext") -> bool:
    """agent.coding_compact_results: tool results without what the model already has."""
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "coding_compact_results", False))


def path_note(path: Path | str) -> str:
    """For tool outputs that report a file: how to write it in a shell command when it has spaces ("" otherwise)."""
    text = str(path)
    if not any(char.isspace() for char in text):
        return ""
    return f" (path with spaces: in a shell command write it quoted, {shell_path(text)})"


def _quoted_at(command: str, index: int) -> bool:
    """Is position `index` of a bash command inside quotes (or escaped)?"""
    quote = None
    escaped = False
    for char in command[:index]:
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote != "'":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
    return quote is not None


def unquoted_paths_with_spaces(command: str, folders: list[Path | str | None]) -> list[str]:
    """
    The known folders with spaces (workspace, project, data folder...) that a shell command writes WITHOUT quotes:
    bash splits them into two words. Escaped spaces ("PYTHON\\ CODE") and quoted paths are fine.
    """
    found: list[str] = []
    for folder in folders:
        text = str(folder or "")
        if not text or " " not in text:
            continue
        head = text[: text.index(" ") + 1]                # up to the first space: "/home/me/PYTHON "
        start = command.find(head)
        while start >= 0:
            if not _quoted_at(command, start + len(head) - 1):
                if text not in found:
                    found.append(text)
                break
            start = command.find(head, start + 1)
    return found


def space_path_hint(command: str, output: str, folders: list[Path | str | None]) -> str:
    """A failed shell command that split a path with spaces: the note that tells the model how to fix it."""
    if not re.search(r"No such file or directory|cannot access|not found|cannot stat|does not exist", output or "", re.IGNORECASE):
        return ""
    paths = unquoted_paths_with_spaces(command, folders)
    if not paths:
        return ""
    return ("\nNote: the command contains a path with spaces without quotes, so bash split it in two "
            f"({paths[0]!r}). Put every such path in double quotes, e.g. \"{paths[0]}/file.txt\", or use read_file / "
            "list_directory, which take the path as it is.")


# Long outputs saved, not lost (agent.save_long_outputs): while the agent loop runs a tool it sets this variable to
# (folder provider, tool name); truncate() then writes the FULL text into that folder (the chat's scratch/outputs,
# never the user's project) and names the file under the shortened output, as output_digest does for shell output.
# Unset (setting off, direct tool calls, tests) = truncate() exactly as before.
_LONG_OUTPUTS: ContextVar[tuple[Callable[[], Path], str] | None] = ContextVar("carlegid_long_outputs", default=None)


@contextmanager
def saving_long_outputs(folder: Callable[[], Path], tool_name: str) -> Iterator[None]:
    """Within this block truncate() saves the full text of a shortened output into folder() (see _LONG_OUTPUTS)."""
    token = _LONG_OUTPUTS.set((folder, tool_name))
    try:
        yield
    finally:
        _LONG_OUTPUTS.reset(token)


def _save_long_output(text: str) -> Path | None:
    """The full text written to a new file of the current saving folder (None = not saving, or the write failed)."""
    current = _LONG_OUTPUTS.get()
    if current is None:
        return None
    folder, tool_name = current
    from datetime import datetime

    stem = re.sub(r"[^\w-]+", "_", tool_name or "tool").strip("_")[:40] or "tool"
    try:
        directory = Path(folder())
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{datetime.now():%Y%m%d_%H%M%S_%f}_{stem}.txt"
        with path.open("x", encoding="utf-8") as handle:     # a new file, never an existing one
            handle.write(text)
        return path
    except OSError:
        return None


def truncate(text: str, limit: int) -> str:
    """
    Shortens outputs that are too long, keeping the start and the end. While a tool runs with saving_long_outputs()
    active the full text is saved first and the shortened output ends with the path of the file.
    """
    if len(text) <= limit:
        return text
    half = max(limit, 0) // 2
    # text[len(text) - half:], not text[-half:]: with half == 0 the latter is the WHOLE text
    shortened = f"{text[:half]}\n\n... [{len(text) - 2 * half} characters omitted] ...\n\n{text[len(text) - half:]}"
    saved = _save_long_output(text)
    if saved is None:
        return shortened
    return f"{shortened}\n[full output: {saved} ({len(text)} characters): read it with read_file to see the omitted part]"


def delivery_stem(context: ToolContext, folder: Path, stem: str, suffixes: list[str]) -> str:
    """
    The stem of a file a tool delivers into the chat's outputs: the requested one, unless a file with that name (in
    any of the suffixes) was delivered earlier and is therefore the user's (engine/security/guards/user_files.py): then
    <stem>_2, <stem>_3... A file CarlEgid wrote in this same turn (a regeneration after a fix) is replaced.
    """
    from engine.security.guards.user_files import free_stem, carlegid_owned, guard_enabled

    existing = [folder / f"{stem}{suffix}" for suffix in suffixes if (folder / f"{stem}{suffix}").exists()]
    if not existing or not guard_enabled(context.services) or all(
            carlegid_owned(path, services=context.services, workspace=context.workspace,
                           conversation_id=context.conversation_id) for path in existing):
        return stem
    return free_stem(folder, stem, suffixes)


def snapshot_files(directory: Path) -> dict[Path, float]:
    """
    Map file -> modification time, to discover what a command produced. The scripts/ folders below `directory` are
    left out (only the parts BELOW it count: a working folder inside a ".../scripts/..." tree is still scanned), and so
    is the chat's own /tmp folder (engine/sandbox/core/chat_tmp.py, ".tmp": an unpacked archive there is never walked).
    """
    snapshot: dict[Path, float] = {}
    for root, dirs, files in os.walk(directory):
        dirs[:] = [name for name in dirs if name != "scripts" and not (name == ".tmp" and root == str(directory))]
        for path in (Path(root) / name for name in files if name != "scripts"):
            try:
                if path.is_file():
                    snapshot[path] = path.stat().st_mtime
            except OSError:             # removed (or unreadable) while the command was still running
                continue
    return snapshot


def changed_files(before: dict[Path, float], after: dict[Path, float], limit: int = 20,
                  root: Path | None = None) -> list[Path]:
    """
    New or modified files between two snapshots (hidden files and caches excluded). With `root` (the snapshotted
    folder) only the parts below it count: CarlEgid's data folder may itself live in a hidden folder (~/.carlegid/...).
    """
    def hidden(path: Path) -> bool:
        parts = path.relative_to(root).parts if root is not None and path.is_relative_to(root) else path.parts
        return any(part.startswith(".") or part == "__pycache__" for part in parts)

    changed = [p for p, mtime in after.items() if before.get(p) != mtime and not hidden(p)]
    return sorted(changed)[:limit]


def plan_mode_allows(tool: Any) -> bool:
    """The tool may run in a plan-mode / read-only turn: read-only, or it carries the plan mode itself (plan_safe)."""
    return bool(getattr(tool, "read_only", False) or getattr(tool, "plan_safe", False))
