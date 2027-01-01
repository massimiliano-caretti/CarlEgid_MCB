"""
delegate_to_harness: CarlEgid hands ONE coding task to an external coding agent (pi, OpenCode, Hermes Agent,
engine/coding/harnesses) that edits files and runs commands in the chat's project by itself, on the model adapter
trained inside that harness, and shows its final message, the files it changed and their diff.

Bounded like run_shell: off by default (coding_harnesses.enabled; off it is not even registered, so no schema
tokens), keyword-only, owner only, its dialog every time, only inside the
open project or the chat's working folder (never the home, never CarlEgid's own tree unless it is the open project),
inside the same sandbox as run_shell. The sandbox gets the network because the harness must reach the model's
endpoint; the endpoint key is a fresh "chat"-scoped key (local models only, never the CarlEgid agent) revoked at the end.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Callable

from engine.coding.harnesses import confinement, endpoint
from engine.coding.harnesses.base import KEY_ENV, Endpoint
from engine.coding.harnesses.hermes import runtime_dir
from engine.coding.harnesses.progress import ProgressTicker
from engine.coding.harnesses.runner import HarnessResult, run_harness
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, ToolCatalogue
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

DUMMY_KEY = "dummy"
MODEL_DIFF_CHARS = 3000                  # the model sees the start of the diff; the chat shows all of it


# --------------------------------------------------------------------------- #
# The endpoint key and the sandboxed executor
# --------------------------------------------------------------------------- #

@asynccontextmanager
async def harness_key(services: ConversationStorage, user_id: str | None) -> AsyncIterator[str]:
    """A one-day "chat"-scoped key of CarlEgid's /v1 for this run, revoked after it; "dummy" for another endpoint."""
    store = getattr(services, "api_keys", None)
    if store is None or not endpoint.uses_own_api(services.settings):
        yield DUMMY_KEY
        return
    from engine.security.auth.api_keys import SCOPE_CHAT

    record, key = store.create(user_id, "coding harness (temporary)", SCOPE_CHAT, expires_in_days=1)
    try:
        yield key
    finally:
        store.revoke(record["id"], user_id)


def sandboxed_executor(context: ToolContext, workspace: Path, state: Path, readable: list[Path],
                       on_output: Callable[[bytes], None] | None = None):
    """
    run_shell's sandbox for the harness: writes only in the workspace and its state folder, network on (the model);
    on_output sees the output as it comes (the live progress).
    """
    from engine.sandbox.core import PURPOSE_SHELL, plan_for, run_sandboxed
    from engine.sandbox.core.exits import EXIT_TIMEOUT

    plan = plan_for(context, purpose=PURPOSE_SHELL, writable=[workspace, state], readable=readable, cwd=workspace,
                    network=True, network_reason="coding harness: reaches the model endpoint")

    async def execute(argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float) -> tuple[int, str, bool]:
        run = await run_sandboxed(plan, argv, cwd, timeout_s, extra_env=env, workspace=context.workspace,
                                  label=f"harness {Path(argv[0]).name}", on_output=on_output)
        return run.code, run.output, run.exit_reason == EXIT_TIMEOUT
    return execute


# --------------------------------------------------------------------------- #
# What the model and the chat see
# --------------------------------------------------------------------------- #

def render(result: HarnessResult, diff_chars: int) -> str:
    """The summary, the harness's final message, the changed files and the diff cut at diff_chars (0 = none)."""
    lines = [result.summary()]
    if result.final:
        lines += ["--- harness's final message ---", result.final[:4000]]
    if result.files_changed:
        lines += ["--- files changed ---", *result.files_changed[:50]]
    if not result.ok and result.output_tail:
        lines += ["--- output tail ---", result.output_tail[-1500:]]
    if diff_chars and result.diff:
        diff = result.diff if len(result.diff) <= diff_chars else result.diff[:diff_chars] + "\n… (cut)"
        lines += ["--- diff ---", diff]           # plain unified diff: the chat draws it as a diff view
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

class DelegateToHarnessTool(Tool):
    name = "delegate_to_harness"
    group = "code"
    description = (
        "Hands ONE coding task to an external coding agent (pi, OpenCode or Hermes Agent) that edits and runs "
        "commands in the open project by itself, sandboxed, on its own tuned local model; returns its summary and "
        "diff. Use when the user names one (\"do it with OpenCode\"); harness auto = the configured default."
    )
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "The whole task, self-contained"},
            "harness": {"type": "string", "enum": ["auto", "pi", "opencode", "hermes"]},
            "workspace": {"type": "string", "description": "Folder (default: the open project)"},
        },
        "required": ["task"],
    }
    path_scope = "shell"
    path_arguments = ("workspace",)
    default_path = "."
    keyword_only = True
    owner_only = True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                                    # an agent that runs commands by itself: asked every time

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        folder, _ = self._folder(arguments, context)
        return [folder] if folder is not None else super().target_paths(arguments, context)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Hand this coding task to the {harness} harness (it edits files and runs commands by itself, "
                   "sandboxed, with network to reach its model):\n\n{task}\n\n(folder: {folder})",
                   harness=str(arguments.get("harness") or "auto"), task=str(arguments.get("task", ""))[:1500],
                   folder=str(arguments.get("workspace") or msg("the open project")))

    @staticmethod
    def _folder(arguments: dict, context: ToolContext) -> tuple[Path | None, str]:
        return confinement.confine(str(arguments.get("workspace") or ""), project_root=context.project_root,
                                   extra_roots=tuple(context.extra_roots), chat_workspace=context.workspace)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ConversationStorage = context.services
        settings = services.settings
        if not endpoint.enabled(settings):
            return ToolResult.failure("coding harnesses are switched off (coding_harnesses.enabled: false)")
        if not context.computer_access or context.restricted or context.remote is not None:
            return ToolResult.failure("a coding harness runs only on this computer, in the owner's own chats")
        task = str(arguments.get("task") or "").strip()
        if not task:
            return ToolResult.failure("empty task")
        harness = endpoint.pick(settings, arguments.get("harness"))
        if harness is None:
            return ToolResult.failure(f"unknown harness {arguments.get('harness')!r}: auto, pi, opencode or hermes")
        binary = endpoint.binary_for(settings, harness)
        if binary is None:
            return ToolResult.failure(f"{harness.name} is not installed (or coding_harnesses.binaries.{harness.name} "
                                      "is wrong): see docs/OPTIONAL_COMPONENTS.md for how to install it")
        workspace, refusal = self._folder(arguments, context)
        if workspace is None:
            return ToolResult.failure(refusal)
        options = endpoint.section(settings)
        state = Path(settings.paths.data_dir) / "coding_harnesses" / harness.name
        readable = endpoint.read_roots(binary) + ([Path(runtime_dir())] if harness.name == "hermes" else [])
        target = Endpoint(endpoint.base_url(settings), endpoint.model_for(settings, harness))
        await context.status(f"{harness.name} ({target.model}) working in {workspace}")
        ticker = ProgressTicker(harness.name, context.status)
        try:
            async with harness_key(services, context.user_id) as key:
                result = await run_harness(harness, binary, task, target, workspace, state,
                                           executor=sandboxed_executor(context, workspace, state, readable, ticker.feed),
                                           timeout_s=float(options.timeout_s), max_steps=int(options.max_steps),
                                           diff_chars=int(options.diff_chars), extra_env={KEY_ENV: key})
        finally:
            await ticker.close()
        return ToolResult(render(result, MODEL_DIFF_CHARS), ok=result.ok,
                          display_output=render(result, int(options.diff_chars)))


# --------------------------------------------------------------------------- #
# Registration: only with coding_harnesses.enabled on
# --------------------------------------------------------------------------- #

# The words that offer the tool (lower-cased request): a harness by name ("fallo con OpenCode", "with pi"; never pi
# the number: "pi greco", "pi = 3.14")
KEYWORDS = (r"\bopen ?code\b|\bhermes( agent)?\b|\bpi (coding )?agent\b|"
            r"\b(con|with|avec|mit|com|usando|using) pi\b(?! ?(greco|=|\d))|\bharness")


def register_harness_tool(services: ToolCatalogue) -> bool:
    """
    Adds delegate_to_harness when coding_harnesses.enabled is on (once, when the chat runner starts), offered only
    when a request names a harness (KEYWORDS). Off: not registered, so no turn ever carries its schema.
    """
    if not endpoint.enabled(services.settings):
        return False
    if services.tools.get(DelegateToHarnessTool.name) is None:
        services.tools.register(DelegateToHarnessTool())
    selector = getattr(services, "tool_selector", None)
    if selector is not None and hasattr(selector, "add_keyword_tools"):
        selector.add_keyword_tools(KEYWORDS, (DelegateToHarnessTool.name,))
    return True
