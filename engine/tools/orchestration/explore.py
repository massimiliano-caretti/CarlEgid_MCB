"""
explore tool: a context-isolated, read-only explorer answers a question about the codebase.

The explorer (engine/agents/specialists/specialist_runner.py, run_explorer) works with its own fresh context and step
budget, using only read-only code tools (read_file, search_code, find_files, file_outline, code_navigation,
list_directory, git log/diff/status, lookup_api) on the resident model. The main agent receives ONLY its
compact conclusion (answer, file:line references, short snippets, open questions; at most ~1200 tokens), not
the file dumps: broad questions ("where is X handled", "how does Y work across the codebase", "find all
usages") cost the main context a few hundred tokens instead of thousands.

The explorer's reads do NOT count as "read before edit" for the main agent (separate read tracker): before
editing, the main agent reads the exact region itself with read_file.
Several explorers can run in parallel with delegate_parallel(agent='explorer').

When the repository index of the open project is ready (engine/coding/repo_index) the question reaches the explorer
with a short digest of it (definitions, callers, related tests): a starting point that saves search steps.

A project under SMALL_PROJECT_FILES source files needs no search agent: the answer is its files and definitions, at
once and with no model (v2: 6 calls of 46-65 s on 5-file projects). thoroughness "thorough" still runs the explorer.
"""

from __future__ import annotations

import asyncio
import logging

from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)

THOROUGHNESS = ("quick", "medium", "thorough")
SMALL_PROJECT_FILES = 30
SMALL_PROJECT_CHARS = 3600                 # about the size of an explorer's conclusion


class ExploreTool(Tool):
    name = "explore"
    group = "files"
    read_only = True                       # the explorer has only read-only tools (and runs in plan mode)
    path_scope = PATH_SCOPE_READ
    path_arguments = ("scope",)
    default_path = "."
    description = (
        "Asks a read-only EXPLORER agent (own context) a broad question about the code ('where is X handled'); it "
        "returns a compact conclusion with file:line references. A known file: read_file; one symbol: search_code. "
        "Its reads do not count as read-before-edit."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "Precise question"},
            "scope": {"type": "string", "description": "Folder or file to start from"},
            "thoroughness": {"type": "string", "default": "medium",
                             "description": "quick, medium, thorough; others: medium"},
        },
        "required": ["question"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return f"explore: {str(arguments.get('question') or '')[:300]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.specialists.specialist_runner import run_explorer

        question = str(arguments.get("question") or "").strip()
        if not question:
            return ToolResult.failure("empty question")
        if context.agent_label == "explorer":
            return ToolResult.failure("an explorer cannot start another explorer")
        thoroughness = str(arguments.get("thoroughness") or "medium").strip().lower()
        if thoroughness not in THOROUGHNESS:
            thoroughness = "medium"
        overview = "" if thoroughness == "thorough" else await _small_project_overview(context)
        if overview:
            return ToolResult(overview)
        hints = await _index_hints(context, question)
        result = await run_explorer(f"{question}\n\n{hints}" if hints else question, context,
                                    scope=str(arguments.get("scope") or ""),
                                    thoroughness=thoroughness)
        header = f"Explorer conclusion ({thoroughness}, {result.steps} steps; its reads do not count as read-before-edit):"
        return ToolResult(f"{header}\n{result.conclusion}", ok=not result.error)


async def _small_project_overview(context: ToolContext) -> str:
    """Files and top-level definitions of a small open project ("" for a larger one, or with no project)."""
    if context.project_root is None:
        return ""
    from engine.coding.analysis.code_map import file_symbols, format_symbols, source_files

    def outline() -> str:
        files = source_files(root)
        if not files or len(files) >= SMALL_PROJECT_FILES:
            return ""
        blocks = []
        for path in sorted(files):
            symbols = [symbol for symbol in file_symbols(path) if symbol.depth == 0]
            blocks.append("\n".join([str(path.relative_to(root)), *([format_symbols(symbols)] if symbols else [])]))
        return (f"Small project ({len(files)} source files): no explorer needed. Read what you need from these files "
                f"and definitions (read_file, search_code):\n" + "\n".join(blocks))[:SMALL_PROJECT_CHARS]

    root = context.project_root
    return await asyncio.to_thread(outline)


async def _index_hints(context: ToolContext, question: str) -> str:
    """Digest of the repository index for the question ("" when no ready index: never waits for a build)."""
    if context.project_root is None:
        return ""
    try:
        from engine.coding.repo_index import explorer_hints
        return await asyncio.to_thread(explorer_hints, context.project_root, question)
    except Exception as exc:                  # the hints are optional: the explorer searches by itself
        logger.debug("Repository index hints not available: %s", exc)
        return ""
