"""
code_graph: multi-hop navigation of the code graph in ONE call (callers / callees / implementations / imports /
importers over up to 4 hops), instead of one code_navigation call per hop. [LocAgent: graph-guided localisation, +12%
at 10 attempts, mainly for small models.]

Sources, in order:
  1. the repository index (engine/coding/repo_index, walked by engine/coding/analysis/code_graph.py): every relation, fast,
     calls the index could not resolve listed as "by name" candidates;
  2. the language server (engine/coding/lsp), when the index is disabled, still building or knows nothing of the
     symbol: call hierarchy hop by hop for callers / callees, textDocument/implementation for implementations.
Every answer says its source. Read-only; selected by keywords ("who calls", "call graph", "callers", "subclasses"...)
or semantic similarity like any tool, never part of the base tool sets (prompts of unrelated turns do not change).
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from engine.coding.analysis import code_graph
from engine.coding.workspace.paths import display_path, resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

BUILD_WAIT_S = 20.0
LSP_TARGETS = 3                   # definitions of the symbol followed through the language server


class CodeGraphTool(Tool):
    name = "code_graph"
    group = "files"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    default_path = "."
    description = (
        "Walks the code graph up to 4 hops: callers, callees, implementations of a symbol, imports / importers of a "
        "file; for the impact of a change or a bug path (one hop or a definition: code_navigation). From the "
        "repository index (unresolved calls as by-name candidates) or a language server."
    )
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "relation": {"type": "string", "enum": list(code_graph.RELATIONS), "description": "Relation"},
            "symbol": {"type": "string", "description": "e.g. 'Cart.total'"},
            "file": {"type": "string", "description": "File (or its symbols)"},
            "hops": {"type": "integer", "default": code_graph.DEFAULT_HOPS,
                     "description": f"Depth, clamped 1-{code_graph.MAX_HOPS}"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
        "required": ["relation"],
    }

    def permission_summary(self, arguments: dict) -> str:
        return f"code_graph: {arguments.get('relation')} of {str(arguments.get('symbol') or arguments.get('file') or '')[:200]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        relation = str(arguments.get("relation") or "").strip()
        if relation not in code_graph.RELATIONS:
            return ToolResult.failure(f"unknown relation {relation!r}: use one of {', '.join(code_graph.RELATIONS)}")
        symbol = str(arguments.get("symbol") or "").strip().strip("`'\"")
        if symbol and not re.fullmatch(r"[A-Za-z_$][\w$]*(?:(?:\.|::)[A-Za-z_$][\w$]*)*", symbol):
            return ToolResult.failure("invalid symbol: give a name like 'load_data' or 'Class.method'")
        file = str(arguments.get("file") or "").strip().strip("`'\"")
        if not symbol and not file:
            return ToolResult.failure("give a symbol and/or a file")
        try:
            hops = max(1, min(int(arguments.get("hops") or code_graph.DEFAULT_HOPS), code_graph.MAX_HOPS))
        except (TypeError, ValueError):
            hops = code_graph.DEFAULT_HOPS
        root = resolve_code_path(str(arguments.get("path") or "."), context)
        if not root.is_dir():
            return ToolResult.failure(f"folder not found: {root}")
        relative = _relative_file(file, root) if file else ""
        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        found = await _index_walk(root, relation, symbol, relative, hops)
        if found is not None and found.edges:
            return ToolResult(truncate(_render(found, symbol or relative, hops, root, context), limit))
        if relation not in ("imports", "importers") and symbol:
            lsp = await _lsp_walk(root, relation, symbol, hops, context)
            if lsp is not None and lsp.edges:
                return ToolResult(truncate(_render(lsp, symbol, hops, root, context), limit))
        target = symbol or relative
        if found is None:
            return ToolResult(f"No {relation} found for {target!r}: the repository index of {display_path(root, context)} "
                              "is not available (disabled or still building) and no language server answered. Use "
                              "code_navigation / search_code meanwhile.")
        if not found.seeds:
            return ToolResult(f"{target!r} is not in the repository index of {display_path(root, context)} (check the "
                              "name with code_navigation action=symbols, or search_code).")
        return ToolResult(f"No {relation} of {target} within {hops} hops [source: {found.source}]. Seeds: "
                          + "; ".join(found.seeds[:6]))


def _relative_file(file: str, root: Path) -> str:
    path = Path(file)
    full = path if path.is_absolute() else root / path
    try:
        return full.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return file


async def _index_walk(root: Path, relation: str, symbol: str, file: str, hops: int) -> code_graph.GraphWalk | None:
    """The walk over the repository index; None when the index is disabled or not ready in time."""
    from engine.coding import repo_index

    if not repo_index.enabled():
        return None
    index = await asyncio.to_thread(repo_index.ready_index, root, BUILD_WAIT_S)
    if index is None:
        return None
    if file and index.root != root.resolve():
        try:                                       # file given from a subfolder: relative to the index root
            file = (root.resolve() / file).relative_to(index.root).as_posix()
        except ValueError:
            pass
    try:
        return await asyncio.to_thread(code_graph.walk, index, relation, symbol, file, hops)
    except Exception as exc:                       # a broken index must not break the turn: the LSP fallback
        logger.info("code_graph over the repository index failed: %s", exc)
        return None


async def _lsp_walk(root: Path, relation: str, symbol: str, hops: int, context: ToolContext) -> code_graph.GraphWalk | None:
    """Callers / callees hop by hop through the call hierarchy, implementations through textDocument/implementation."""
    from engine.coding.lsp import LspError
    from engine.coding.lsp.navigation import lsp_definitions
    from engine.tools.code.intel import client_for

    client, _ = await client_for(root, context)
    if client is None:
        return None
    feature = "implementation" if relation == "implementations" else "callHierarchy"
    if not client.supports(feature):
        return None
    walk = code_graph.GraphWalk(relation, source=f"lsp ({client.name})")
    try:
        targets = (await lsp_definitions(client, root, symbol))[:LSP_TARGETS]
        walk.seeds = [f"{t.where(root)} {t.name}" for t in targets]
        if relation == "implementations":
            for target in targets:
                for location in await client.implementation(target.path, target.line, target.column):
                    walk.edges.append(code_graph.GraphEdge(1, _rel(location.path, root), location.line,
                                                           _line_text(location.path, location.line), target.name))
            return walk
        direction = "incoming" if relation == "callers" else "outgoing"
        frontier = [(t.path, t.line, t.column, t.name) for t in targets]
        visited = {(str(t.path), t.line) for t in targets}
        for hop in range(1, hops + 1):
            following = []
            for path, line, column, name in frontier:
                for call in await client.call_hierarchy(path, line, column, direction):
                    if not Path(call.path).resolve().is_relative_to(root.resolve()):
                        continue                    # library code: outside the project
                    walk.edges.append(code_graph.GraphEdge(hop, _rel(call.path, root), call.line, call.name, name))
                    key = (str(call.path), call.line)
                    if key not in visited and len(following) < code_graph.MAX_NODES_PER_HOP:
                        visited.add(key)
                        following.append((call.path, call.line, call.column, call.name))
            frontier = following
            if not frontier:
                break
    except LspError as exc:
        logger.info("code_graph through the language server failed: %s", exc)
        return walk if walk.edges else None
    return walk


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _line_text(path: Path, line: int) -> str:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[line - 1].strip()[:120] if 0 < line <= len(lines) else ""


def _render(walk: code_graph.GraphWalk, target: str, hops: int, root: Path, context: ToolContext) -> str:
    title = {"callers": "Callers", "callees": "Functions called by", "implementations": "Implementations / subclasses of",
             "imports": "Files imported by", "importers": "Files importing"}[walk.relation]
    seeds = f"\nseeds: {'; '.join(walk.seeds[:6])}" if walk.seeds else ""
    return (f"{title} {target} ({hops} hops, {display_path(root, context)}) [source: {walk.source}]{seeds}\n"
            f"{walk.format()}")
