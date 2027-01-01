"""Every tool CarlEgid registers, for the guards over all tool definitions (test_tool_definitions, the description lint)."""

from __future__ import annotations

from engine.tools.framework.base import Tool
from engine.tools.framework.registry import default_tools


def setting_tools() -> list[Tool]:
    """Tools registered only while their setting is on that carry a schema-token baseline of their own (the owner's
    OK): measured and linted like the registry's (mod_create: interface.mods, RG-9; create_3d_scene: scene3d;
    find_3d_asset / fetch_3d_asset: scene3d and assets3d; game_playtest: games.godot_bridge)."""
    from engine.tools.code.game_playtest import GamePlaytestTool
    from engine.tools.media.assets3d import FetchAssetTool, FindAssetTool
    from engine.tools.media.scene3d import Create3DSceneTool
    from engine.tools.personal.mod_create import ModCreateTool

    return [ModCreateTool(), Create3DSceneTool(), FindAssetTool(), FetchAssetTool(), GamePlaytestTool()]


def registered_tools() -> list[Tool]:
    """The default registry, the measured setting tools, every domain agent's main-loop and own tools (a name may
    appear more than once)."""
    from engine.domains.framework.registry import all_agents

    tools = [*default_tools(), *setting_tools()]
    for agent in all_agents():
        for factory in (*agent.main_tools, *agent.agent_tools):
            tools.append(factory())
    return tools


def unique_tools() -> dict[str, Tool]:
    """registered_tools() by name, the first instance of each name (the same definition: see the census)."""
    unique: dict[str, Tool] = {}
    for tool in registered_tools():
        unique.setdefault(tool.name, tool)
    return unique
