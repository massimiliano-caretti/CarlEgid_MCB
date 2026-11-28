"""
find_related: ranked context around a symbol, a file or a question, from the repository index
(engine/coding/repo_index): definitions, callers / callees (k hops), related tests, files importing / imported,
and files changed together in the git history. For a question, code similar in meaning (semantic index of
engine/coding/repo_index/semantic.py, when built) is fused with these results by Reciprocal Rank Fusion.

Read-only. The first call in a project not indexed yet waits for the build (bounded; progress in the activity line).
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.coding.workspace.paths import display_path, resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

BUILD_WAIT_S = 30.0
MAX_CHARS = 5000


class FindRelatedTool(Tool):
    name = "find_related"
    group = "files"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    default_path = "."
    description = (
        "Repository index lookup for a symbol, file or short question: definitions, callers/callees, related tests "
        "and files changed together. Before changing a function, and before writing a helper (does one exist?)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "Symbol name, file path or short question"},
            "hops": {"type": "integer", "default": 2, "description": "Caller depth, clamped 1-3"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
        "required": ["target"],
    }
    annotations = ToolAnnotations(idempotent_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        return f"find_related: {str(arguments.get('target') or '')[:200]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding import repo_index

        target = str(arguments.get("target") or "").strip()
        if not target:
            return ToolResult.failure("empty target: give a symbol, a file or a question")
        root = resolve_code_path(str(arguments.get("path") or "."), context)
        if not root.is_dir():
            return ToolResult.failure(f"folder not found: {root}")
        try:
            hops = max(1, min(int(arguments.get("hops") or 2), 3))
        except (TypeError, ValueError):
            hops = 2
        if not repo_index.enabled():
            return ToolResult.failure("the repository index is disabled (agent.repo_index: false): use search_code")
        index = await asyncio.to_thread(repo_index.ready_index, root, BUILD_WAIT_S)
        if index is None:
            status = repo_index.build_status(root)
            return ToolResult(f"The repository index of {display_path(root, context)} is still being built "
                              f"({status.get('done', 0)}/{status.get('total', 0)} files): use search_code / "
                              "code_navigation meanwhile.")
        symbols, files, query = _classify(target, root)
        context_result = await asyncio.to_thread(repo_index.related, index, query, symbols, files, hops, 40)
        from engine.coding.repo_index import semantic
        semantic.schedule(context.services, index.root)            # embeddings built in the background (residency)
        if query:
            # A question: code similar in meaning fused (RRF) with the graph results; none when not built yet
            try:
                under = root.resolve().relative_to(index.root).as_posix()
            except ValueError:
                under = ""
            hits = await semantic.query(context.services, index.root, query, limit=12, under=under)
            if hits:
                context_result = semantic.fuse_related(context_result, hits, limit=40)
        body = context_result.format(max_per_kind=8, max_chars=MAX_CHARS)
        if not body:
            return ToolResult(f"Nothing related to {target!r} in the repository index of {display_path(root, context)} "
                              "(try search_code for a text search).")
        return ToolResult(f"Related to {target} (repository index):\n{body}")


def _classify(target: str, root: Path) -> tuple[list[str], list[str], str]:
    """(symbols, files, query text) of the target."""
    candidate = target.strip().strip("`'\"")
    path = Path(candidate)
    if "/" in candidate or "\\" in candidate or re.search(r"\.\w{1,5}$", candidate) and (root / candidate).exists():
        full = path if path.is_absolute() else root / path
        try:
            relative = full.resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            relative = candidate
        if (root / relative).exists():
            return [], [relative], ""
    if re.fullmatch(r"[A-Za-z_$][\w$]*(?:(?:\.|::)[A-Za-z_$][\w$]*)*", candidate):
        return [candidate], [], ""
    return [], [], target
