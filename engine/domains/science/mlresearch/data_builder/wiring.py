"""
What a recipe needs from CarlEgid's services: the ports of a run (the local models, the code sandbox, the MCP tools,
the block cache) and the checks only the services can make (the model a block names, the path rules on a seed, Node.js
for check_js, the MCP tool a block calls). The sandbox and the tools run under the owner's page chat
(training/page_bridge.py), as the Training page's calls do.

MCP blocks call a tool of a connected MCP server through the one path of calls from outside a model's turn
(engine/agents/loop/invoke.py, origin "scheduler": nobody is there to answer, so a path rule that asks refuses); a tool
that asks for a confirmation at each call (a destructive one) is refused in a recipe.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine.core.service_views import ToolTurn
from engine.domains.science.mlresearch.data_builder import cache as block_cache
from engine.domains.science.mlresearch.data_builder import seeds, validate
from engine.domains.science.mlresearch.data_builder.executor import Ports, RunStopped

_caches: dict[Path, block_cache.BlockCache] = {}


def cache_for(folder: Path) -> block_cache.BlockCache:
    """One cache connection per folder for the whole process (previews and runs share it)."""
    if folder not in _caches:
        _caches[folder] = block_cache.BlockCache(folder)
    return _caches[folder]


def page_context(services: ToolTurn, user_id: str | None):
    """A coroutine function giving the owner's page-chat tool context (made at its first use, then kept)."""
    made: list = []

    async def context():
        if not made:
            from engine.domains.science.mlresearch.training import page_bridge

            conversation = await asyncio.to_thread(page_bridge.page_conversation, services, user_id)
            made.append(page_bridge.page_context(services, conversation, user_id))
        return made[0]

    return context


class McpTools:
    def __init__(self, services: ToolTurn, context) -> None:
        self.services, self._context = services, context

    async def call(self, name: str, arguments: dict) -> tuple[bool, str]:
        from engine.agents.loop.invoke import ORIGIN_SCHEDULER, invoke_tool

        problem = tool_problem(self.services, name, arguments)
        if problem:
            raise RunStopped(problem)
        result = await invoke_tool(self.services, await self._context(), name, arguments, ORIGIN_SCHEDULER)
        return bool(result.ok), str(result.output or "")


def tool_problem(services: ToolTurn, name: str, arguments: dict | None = None) -> str:
    registry = getattr(services, "tools", None)
    tool = registry.get(name) if registry is not None else None
    if tool is None:
        return f"no tool named {name!r} (an MCP server's tool, as its name appears in CarlEgid)"
    if getattr(tool, "group", "") != "mcp":
        return f"{name} is not an MCP server's tool: an mcp block calls only those"
    asks = getattr(tool, "requires_confirmation", None)
    if arguments is not None and callable(asks) and asks(arguments, None):
        return f"{name} asks for a confirmation at each call: not usable in a recipe"
    return ""


def ports_for(services: ToolTurn, user_id: str | None, checked: validate.Checked, cache_folder: Path,
              scratch: Path) -> Ports:
    from engine.domains.science.mlresearch.data_builder.model_port import LocalModels

    kinds = {block["kind"] for block in checked.recipe["blocks"]}
    context = page_context(services, user_id)
    checks = None
    if kinds & {"check_python", "check_js"}:
        from engine.domains.science.mlresearch.data_builder.sandbox_checks import CheckBatcher, SandboxRunner

        checks = CheckBatcher(SandboxRunner(context, scratch))
    tools = McpTools(services, context) if "mcp" in kinds else None
    return Ports(models=LocalModels(services), checks=checks, tools=tools, cache=cache_for(cache_folder))


# --------------------------------------------------------------------------- #
# The checks that need the services
# --------------------------------------------------------------------------- #

def check(services: ToolTurn, user_id: str | None, data: Any, base: Path | None) -> validate.Checked:
    """validate.check, then what only the services can tell."""
    checked = validate.check(data, base)
    if not isinstance(checked.recipe.get("blocks"), list):
        return checked
    from engine.domains.science.mlresearch.data_builder.model_port import LocalModels, ModelRefused
    from engine.domains.science.mlresearch.data_builder.sandbox_checks import unavailable

    models = LocalModels(services)
    for block in checked.recipe["blocks"]:
        if not isinstance(block, dict) or block.get("id") not in checked.types:
            continue
        kind = block["kind"]
        if kind.startswith("llm_"):
            try:
                models.resolve(block.get("model") or checked.recipe.get("model") or "",
                               bool(checked.recipe.get("allow_remote")))
            except ModelRefused as exc:
                checked.add(block["id"], "model", "bad_value", str(exc))
        elif kind == "check_js" and unavailable("javascript"):
            checked.add(block["id"], "kind", "unavailable", unavailable("javascript"))
        elif kind == "mcp" and isinstance(block.get("tool"), str):
            problem = tool_problem(services, block["tool"])
            if problem:
                checked.add(block["id"], "tool", "unavailable", problem)
        elif kind == "seed" and isinstance(block.get("path"), str) and _denied(services, user_id, block["path"], base):
            checked.add(block["id"], "path", "seed", "a path rule denies reading this file or folder")
    return checked


def _denied(services: ToolTurn, user_id: str | None, path: str, base: Path | None) -> bool:
    from engine.security.permissions.path_rules import ACTION_DENY, decide
    from engine.tools.framework.base import PATH_SCOPE_READ

    store = getattr(services, "path_rules", None)
    if store is None:
        return False
    decision = decide(store.list(user_id), PATH_SCOPE_READ, [seeds.resolve(path, base).expanduser()], None)
    return bool(decision and decision.action == ACTION_DENY)


def absolute_seeds(recipe: dict, base: Path | None) -> dict:
    """The recipe with every seed path absolute (a run's snapshot does not depend on where it was opened from)."""
    copy = {**recipe, "blocks": [dict(b) for b in recipe["blocks"]]}
    for block in copy["blocks"]:
        if block.get("kind") == "seed":
            block["path"] = str(seeds.resolve(block["path"], base).expanduser().resolve())
    return copy


def seed_tables(checked: validate.Checked) -> dict[str, seeds.SeedTable]:
    """Every seed block's rows (read in the caller's thread: call it with asyncio.to_thread)."""
    seed = int(checked.recipe["seed"])
    return {block["id"]: seeds.load(seeds.resolve(block["path"], checked.base), block["order"], seed, block["limit"])
            for block in checked.recipe["blocks"] if block.get("kind") == "seed"}
